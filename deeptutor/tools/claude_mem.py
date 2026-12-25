"""Opt-in Claude-Mem persistent memory client and DeepTutor tool.

Integrates DeepTutor with a local Claude-Mem worker (default
``http://127.0.0.1:37777``) using the 3-step progressive disclosure workflow
(search/semantic index -> timeline context -> observation batch hydration) plus
explicit opt-in saving.
"""

from __future__ import annotations

from dataclasses import dataclass
import ipaddress
import json
import os
import re
from typing import Any
from urllib.parse import urlsplit

import httpx

from deeptutor.core.tool_protocol import (
    BaseTool,
    ToolDefinition,
    ToolParameter,
    ToolResult,
)
from deeptutor.tools.prompting import load_prompt_hints

DEFAULT_WORKER_URL = "http://127.0.0.1:37777"
USER_AGENT = "claude-mem-deeptutor/0.1.0"
DEFAULT_TIMEOUT_S = 5.0
MAX_RESPONSE_BYTES = 1_048_576
DEFAULT_LIMIT = 10
MAX_LIMIT = 50

_FORBIDDEN_HEADER_NAMES = frozenset({"origin", "referer"})
_FORBIDDEN_HEADER_PREFIX = "sec-fetch-"

_CLOSED_PRIVATE_RE = re.compile(
    r"<private(?:\s[^>]*)?>(?:(?!</?private\b).)*?</private\s*>",
    re.IGNORECASE | re.DOTALL,
)
_UNCLOSED_PRIVATE_RE = re.compile(r"<private(?:\s[^>]*)?>.*$", re.IGNORECASE | re.DOTALL)
_STRAY_CLOSE_PRIVATE_RE = re.compile(r"</private\s*>", re.IGNORECASE)

_PRIVATE_KEY_BLOCK_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|$)",
    re.IGNORECASE,
)
_BEARER_TOKEN_RE = re.compile(r"\bbearer\s+[A-Za-z0-9._~+/=-]+", re.IGNORECASE)
_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    _PRIVATE_KEY_BLOCK_RE,
    _BEARER_TOKEN_RE,
    re.compile(r"\bsk-(?:proj-|svcacct-|ant-[a-z0-9-]+-|live-|test-)?[A-Za-z0-9_-]{12,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9_]{12,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{16,}"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{16,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bxox[bpas]-[0-9A-Za-z-]{8,}"),
)
_OBS_ID_RE = re.compile(r"#(\d+)\b")


def is_claude_mem_enabled() -> bool:
    """Return True when the user explicitly opted into Claude-Mem auto-mounting."""
    for env_name in ("DEEPTUTOR_CLAUDE_MEM_ENABLED", "CLAUDE_MEM_ENABLED"):
        raw = os.environ.get(env_name, "").strip().lower()
        if raw in {"1", "true", "yes", "on"}:
            return True
        if raw in {"0", "false", "no", "off"}:
            return False
    return False


def validate_project(project: str | None) -> str:
    """Validate required project identifier, failing closed on empty input."""
    if not isinstance(project, str):
        raise ValueError("Claude-Mem project is required and must be a non-empty string.")
    cleaned = project.strip()
    if not cleaned:
        raise ValueError("Claude-Mem project is required and cannot be empty or whitespace.")
    return cleaned


def validate_worker_url(url: str, *, allow_remote: bool = False) -> str:
    """Validate worker base URL and enforce loopback-only access by default."""
    raw = (url or "").strip().rstrip("/")
    if not raw:
        raise ValueError("Claude-Mem worker URL cannot be empty.")
    parsed = urlsplit(raw)
    if parsed.scheme not in {"http", "https"}:
        raise ValueError(f"Unsupported Claude-Mem worker scheme: {parsed.scheme!r}")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("Claude-Mem worker URL must not contain embedded credentials.")
    if parsed.query or parsed.fragment:
        raise ValueError("Claude-Mem worker URL must not contain query parameters or fragments.")
    host = (parsed.hostname or "").strip().lower()
    if not host:
        raise ValueError("Claude-Mem worker URL must specify a hostname.")
    if not allow_remote and not _is_loopback_host(host):
        raise ValueError(
            f"Refusing non-loopback Claude-Mem worker host {host!r}; "
            "set allow_remote=True only for explicitly trusted remote workers."
        )
    return raw


def _is_loopback_host(host: str) -> bool:
    if host in {"localhost", "127.0.0.1", "::1"}:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def strip_private_tags(text: str) -> str:
    """Iteratively strip nested and unclosed ``<private>`` tags to fixed point."""
    current = text
    while True:
        previous = current
        while True:
            updated = _CLOSED_PRIVATE_RE.sub("", current)
            if updated == current:
                break
            current = updated
        current = _UNCLOSED_PRIVATE_RE.sub("", current)
        current = _STRAY_CLOSE_PRIVATE_RE.sub("", current)
        if current == previous:
            return current


def redact_sensitive_text(text: str) -> str:
    """Strip ``<private>`` blocks and scrub Bearer/API-key secrets."""
    cleaned = strip_private_tags(text)
    for pattern in _SECRET_PATTERNS:
        cleaned = pattern.sub("[REDACTED]", cleaned)
    return cleaned


def redact_sensitive_value(value: Any) -> Any:
    """Recursively redact strings, lists, tuples, and dict keys/values."""
    if isinstance(value, str):
        return redact_sensitive_text(value)
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for raw_key, raw_val in value.items():
            key = redact_sensitive_text(raw_key).strip() if isinstance(raw_key, str) else raw_key
            if isinstance(key, str) and not key:
                continue
            out[str(key)] = redact_sensitive_value(raw_val)
        return out
    if isinstance(value, (list, tuple)):
        return [redact_sensitive_value(item) for item in value]
    return value


def parse_observation_ids(text: str) -> list[int]:
    """Extract unique ``#<id>`` integer observation IDs in appearance order."""
    seen: set[int] = set()
    ids: list[int] = []
    for match in _OBS_ID_RE.findall(text or ""):
        obs_id = int(match)
        if obs_id > 0 and obs_id not in seen:
            seen.add(obs_id)
            ids.append(obs_id)
    return ids


def _filter_by_project(items: Any, project: str) -> list[dict[str, Any]]:
    if not isinstance(items, list):
        return []
    return [item for item in items if isinstance(item, dict) and item.get("project") == project]


def _clamp_limit(limit: Any, default: int = DEFAULT_LIMIT) -> int:
    try:
        parsed = int(limit)
    except (TypeError, ValueError):
        return default
    return max(1, min(parsed, MAX_LIMIT))


def _clamp_depth(depth: Any, default: int = 5) -> int:
    try:
        parsed = int(depth)
    except (TypeError, ValueError):
        return default
    return max(0, min(parsed, 50))


@dataclass(frozen=True, slots=True)
class ClaudeMemConfig:
    """Connection and safety settings for the Claude-Mem worker."""

    base_url: str = DEFAULT_WORKER_URL
    token: str = ""
    default_project: str = ""
    timeout_s: float = DEFAULT_TIMEOUT_S
    max_response_bytes: int = MAX_RESPONSE_BYTES
    allow_remote: bool = False

    def __post_init__(self) -> None:
        normalized = validate_worker_url(self.base_url, allow_remote=self.allow_remote)
        object.__setattr__(self, "base_url", normalized)
        object.__setattr__(self, "token", (self.token or "").strip())
        object.__setattr__(self, "default_project", (self.default_project or "").strip())

    @classmethod
    def from_env(cls) -> "ClaudeMemConfig":
        base_url = os.environ.get("CLAUDE_MEM_URL", "").strip() or DEFAULT_WORKER_URL
        token = (
            os.environ.get("CLAUDE_MEM_TOKEN", "").strip()
            or os.environ.get("CLAUDE_MEM_API_TOKEN", "").strip()
        )
        default_project = os.environ.get("CLAUDE_MEM_PROJECT", "").strip()
        allow_remote = os.environ.get("CLAUDE_MEM_ALLOW_REMOTE", "").strip().lower() in {
            "1",
            "true",
            "yes",
        }
        try:
            timeout_s = float(os.environ.get("CLAUDE_MEM_TIMEOUT_S", DEFAULT_TIMEOUT_S))
        except ValueError:
            timeout_s = DEFAULT_TIMEOUT_S
        return cls(
            base_url=base_url,
            token=token,
            default_project=default_project,
            timeout_s=max(0.2, min(timeout_s, 60.0)),
            allow_remote=allow_remote,
        )


class ClaudeMemClient:
    """Async HTTP client for the verified ``127.0.0.1:37777`` Claude-Mem routes."""

    def __init__(
        self,
        config: ClaudeMemConfig | None = None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.config = config or ClaudeMemConfig.from_env()
        self._transport = transport

    def _build_headers(self) -> dict[str, str]:
        headers = {
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
        }
        if self.config.token:
            headers["X-Claude-Mem-Token"] = self.config.token
            headers["Authorization"] = f"Bearer {self.config.token}"
        return {
            k: v
            for k, v in headers.items()
            if k.lower() not in _FORBIDDEN_HEADER_NAMES
            and not k.lower().startswith(_FORBIDDEN_HEADER_PREFIX)
        }

    def _resolve_project(self, project: str | None) -> str:
        candidate = project if project is not None else self.config.default_project
        return validate_project(candidate)

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> tuple[bool, Any, str]:
        url = f"{self.config.base_url}{path}"
        headers = self._build_headers()
        client_kwargs: dict[str, Any] = {
            "timeout": self.config.timeout_s,
            "follow_redirects": False,
            "trust_env": False,
        }
        if self._transport is not None:
            client_kwargs["transport"] = self._transport
        try:
            async with httpx.AsyncClient(**client_kwargs) as client:
                async with client.stream(
                    method,
                    url,
                    params=params,
                    json=json_body,
                    headers=headers,
                ) as response:
                    if 300 <= response.status_code < 400:
                        return False, None, f"Unexpected redirect status {response.status_code}"
                    content_len = response.headers.get("Content-Length")
                    if content_len and int(content_len) > self.config.max_response_bytes:
                        return False, None, "Response exceeds maximum allowed size"
                    chunks: list[bytes] = []
                    total = 0
                    async for chunk in response.aiter_bytes():
                        total += len(chunk)
                        if total > self.config.max_response_bytes:
                            return False, None, "Response exceeds maximum allowed size"
                        chunks.append(chunk)
                    raw = b"".join(chunks)
                    if response.status_code < 200 or response.status_code >= 300:
                        return False, None, f"HTTP {response.status_code}"
                    if not raw:
                        return True, {}, ""
                    return True, json.loads(raw.decode("utf-8")), ""
        except (httpx.HTTPError, OSError, UnicodeDecodeError, ValueError) as exc:
            return False, None, str(exc) or type(exc).__name__

    async def health(self) -> dict[str, Any]:
        """Probe ``GET /api/health`` with graceful offline handling."""
        ok, payload, error = await self._request("GET", "/api/health")
        if not ok:
            return {
                "ok": False,
                "status": "offline",
                "worker_url": self.config.base_url,
                "error": error,
            }
        if isinstance(payload, dict):
            return {
                "ok": True,
                "status": str(payload.get("status") or "ok"),
                "worker_url": self.config.base_url,
                **payload,
            }
        return {"ok": True, "status": "ok", "worker_url": self.config.base_url}

    async def search(
        self,
        query: str,
        *,
        project: str | None = None,
        obs_type: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> dict[str, Any]:
        """Step 1 index search via ``GET /api/search?format=json``."""
        resolved_project = self._resolve_project(project)
        cleaned_query = (query or "").strip()
        if not cleaned_query:
            return {
                "observations": [],
                "sessions": [],
                "prompts": [],
                "totalResults": 0,
                "query": "",
                "project": resolved_project,
                "offline": False,
            }
        params: dict[str, Any] = {
            "query": cleaned_query,
            "project": resolved_project,
            "limit": _clamp_limit(limit),
            "format": "json",
        }
        if obs_type and obs_type.strip():
            params["type"] = obs_type.strip()
        ok, payload, error = await self._request("GET", "/api/search", params=params)
        if not ok or not isinstance(payload, dict):
            return {
                "observations": [],
                "sessions": [],
                "prompts": [],
                "totalResults": 0,
                "query": cleaned_query,
                "project": resolved_project,
                "offline": True,
                "error": error or "invalid_response",
            }
        observations = _filter_by_project(payload.get("observations"), resolved_project)
        sessions = _filter_by_project(payload.get("sessions"), resolved_project)
        prompts = _filter_by_project(payload.get("prompts"), resolved_project)
        return {
            "observations": observations,
            "sessions": sessions,
            "prompts": prompts,
            "totalResults": len(observations) + len(sessions) + len(prompts),
            "query": str(payload.get("query") or cleaned_query),
            "project": resolved_project,
            "offline": False,
        }

    async def semantic_context(
        self,
        query: str,
        *,
        project: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> dict[str, Any]:
        """Step 1b semantic fallback via ``POST /api/context/semantic`` when ``len >= 3``."""
        resolved_project = self._resolve_project(project)
        cleaned_query = (query or "").strip()
        if len(cleaned_query) < 3:
            return {
                "context": "",
                "ids": [],
                "count": 0,
                "skipped": True,
                "offline": False,
            }
        ok, payload, error = await self._request(
            "POST",
            "/api/context/semantic",
            json_body={
                "q": cleaned_query,
                "project": resolved_project,
                "limit": _clamp_limit(limit),
                "format": "index",
            },
        )
        if not ok or not isinstance(payload, dict):
            return {
                "context": "",
                "ids": [],
                "count": 0,
                "skipped": False,
                "offline": True,
                "error": error or "invalid_response",
            }
        context_text = str(payload.get("context") or "")
        ids = parse_observation_ids(context_text)
        return {
            "context": context_text,
            "ids": ids,
            "count": int(payload.get("count") or len(ids)),
            "skipped": False,
            "offline": False,
        }

    async def timeline(
        self,
        *,
        project: str | None = None,
        anchor: int | None = None,
        query: str | None = None,
        depth_before: int = 5,
        depth_after: int = 5,
    ) -> dict[str, Any]:
        """Step 2 chronological context via ``GET /api/timeline`` (anchor XOR query)."""
        resolved_project = self._resolve_project(project)
        has_anchor = anchor is not None
        cleaned_query = (query or "").strip() if query is not None else ""
        has_query = bool(cleaned_query)
        if has_anchor == has_query:
            raise ValueError(
                "Claude-Mem timeline requires exactly one of 'anchor' or 'query' (mutually exclusive)."
            )
        params: dict[str, Any] = {
            "project": resolved_project,
            "depth_before": _clamp_depth(depth_before, 5),
            "depth_after": _clamp_depth(depth_after, 5),
        }
        if has_anchor:
            if isinstance(anchor, bool) or not isinstance(anchor, int) or anchor <= 0:
                raise ValueError("Claude-Mem timeline 'anchor' must be a positive integer ID.")
            params["anchor"] = anchor
        else:
            params["query"] = cleaned_query
        ok, payload, error = await self._request("GET", "/api/timeline", params=params)
        if not ok or not isinstance(payload, dict):
            return {
                "text": "",
                "ids": [],
                "project": resolved_project,
                "offline": True,
                "error": error or "invalid_response",
            }
        blocks = payload.get("content")
        texts: list[str] = []
        if isinstance(blocks, list):
            for block in blocks:
                if isinstance(block, dict) and isinstance(block.get("text"), str):
                    texts.append(block["text"])
        text = "\n".join(texts).strip()
        return {
            "text": text,
            "ids": parse_observation_ids(text),
            "project": resolved_project,
            "offline": False,
        }

    async def observations_batch(
        self,
        ids: list[int],
        *,
        project: str | None = None,
        limit: int | None = None,
    ) -> dict[str, Any]:
        """Step 3 full hydration via ``POST /api/observations/batch`` (``countAccess: false``)."""
        resolved_project = self._resolve_project(project)
        clean_ids = [
            int(item)
            for item in ids
            if not isinstance(item, bool) and isinstance(item, int) and item > 0
        ]
        if not clean_ids:
            return {"observations": [], "project": resolved_project, "offline": False}
        effective_limit = _clamp_limit(limit if limit is not None else len(clean_ids))
        ok, payload, error = await self._request(
            "POST",
            "/api/observations/batch",
            json_body={
                "ids": clean_ids,
                "project": resolved_project,
                "countAccess": False,
                "limit": effective_limit,
            },
        )
        if not ok:
            return {
                "observations": [],
                "project": resolved_project,
                "offline": True,
                "error": error or "invalid_response",
            }
        raw_items = payload.get("observations") if isinstance(payload, dict) else payload
        if not isinstance(raw_items, list):
            return {
                "observations": [],
                "project": resolved_project,
                "offline": True,
                "error": "invalid_response_shape",
            }
        observations = _filter_by_project(raw_items, resolved_project)
        return {
            "observations": observations,
            "project": resolved_project,
            "offline": False,
        }

    async def recall(
        self,
        query: str,
        *,
        project: str | None = None,
        obs_type: str | None = None,
        limit: int = DEFAULT_LIMIT,
        depth_before: int = 5,
        depth_after: int = 5,
        include_timeline: bool = True,
    ) -> dict[str, Any]:
        """Run 3-step progressive disclosure recall safely for a project."""
        resolved_project = self._resolve_project(project)
        cleaned_query = (query or "").strip()
        if not cleaned_query:
            return {
                "observations": [],
                "sessions": [],
                "prompts": [],
                "timeline_text": "",
                "project": resolved_project,
                "offline": False,
            }
        effective_limit = _clamp_limit(limit)
        search_res = await self.search(
            cleaned_query,
            project=resolved_project,
            obs_type=obs_type,
            limit=effective_limit,
        )
        if search_res.get("offline"):
            return {
                "observations": [],
                "sessions": [],
                "prompts": [],
                "timeline_text": "",
                "project": resolved_project,
                "offline": True,
                "error": search_res.get("error", ""),
            }
        candidate_ids = [
            int(obs["id"])
            for obs in search_res["observations"]
            if not isinstance(obs.get("id"), bool)
            and isinstance(obs.get("id"), int)
            and obs["id"] > 0
        ]
        semantic_context = ""
        if not candidate_ids and len(cleaned_query) >= 3:
            sem_res = await self.semantic_context(
                cleaned_query,
                project=resolved_project,
                limit=effective_limit,
            )
            if not sem_res.get("offline"):
                candidate_ids = sem_res["ids"]
                semantic_context = sem_res["context"]

        timeline_text = ""
        if include_timeline and candidate_ids:
            tl_res = await self.timeline(
                project=resolved_project,
                anchor=candidate_ids[0],
                depth_before=depth_before,
                depth_after=depth_after,
            )
            if not tl_res.get("offline"):
                timeline_text = tl_res["text"]

        hydrated: list[dict[str, Any]] = []
        if candidate_ids:
            batch_res = await self.observations_batch(
                candidate_ids[:effective_limit],
                project=resolved_project,
                limit=effective_limit,
            )
            hydrated = batch_res["observations"]

        return {
            "observations": hydrated,
            "sessions": search_res["sessions"],
            "prompts": search_res["prompts"],
            "semantic_context": semantic_context,
            "timeline_text": timeline_text,
            "project": resolved_project,
            "offline": False,
        }

    async def save(
        self,
        text: str,
        *,
        project: str | None = None,
        title: str | None = None,
        metadata: dict[str, Any] | None = None,
        cwd: str | None = None,
    ) -> dict[str, Any]:
        """Explicit opt-in save to ``POST /api/memory/save`` after redaction."""
        resolved_project = self._resolve_project(project)
        redacted_text = redact_sensitive_text(text or "").strip()
        if not redacted_text:
            return {
                "ok": True,
                "saved": False,
                "skipped": True,
                "reason": "empty_after_redaction",
                "project": resolved_project,
                "offline": False,
            }
        body: dict[str, Any] = {
            "text": redacted_text,
            "project": resolved_project,
        }
        if title is not None:
            redacted_title = redact_sensitive_text(title).strip()
            if redacted_title:
                body["title"] = redacted_title
        if metadata is not None:
            if not isinstance(metadata, dict):
                raise ValueError("Claude-Mem save 'metadata' must be a JSON object.")
            body["metadata"] = redact_sensitive_value(metadata)
        if cwd is not None and str(cwd).strip():
            body["cwd"] = str(cwd).strip()
        ok, payload, error = await self._request("POST", "/api/memory/save", json_body=body)
        if not ok:
            return {
                "ok": False,
                "saved": False,
                "skipped": False,
                "project": resolved_project,
                "offline": True,
                "error": error or "save_failed",
            }
        return {
            "ok": True,
            "saved": True,
            "skipped": False,
            "project": resolved_project,
            "offline": False,
            "response": payload if isinstance(payload, dict) else {"result": payload},
        }


def _format_recall_output(result: dict[str, Any]) -> str:
    if result.get("offline"):
        return (
            "Claude-Mem worker is offline or unreachable "
            f"({result.get('error') or 'unavailable'}); returning empty results."
        )
    observations = result.get("observations") or []
    sessions = result.get("sessions") or []
    prompts = result.get("prompts") or []
    timeline_text = str(result.get("timeline_text") or "").strip()
    semantic_context = str(result.get("semantic_context") or "").strip()

    if (
        not observations
        and not sessions
        and not prompts
        and not timeline_text
        and not semantic_context
    ):
        return f"No Claude-Mem records found for project '{result.get('project', '')}'."

    sections: list[str] = []
    if observations:
        lines = [f"### Observations ({len(observations)})"]
        for obs in observations:
            obs_id = obs.get("id", "?")
            title = str(obs.get("title") or "").strip() or "(untitled)"
            body = str(obs.get("text") or obs.get("narrative") or obs.get("subtitle") or "").strip()
            lines.append(f"- #{obs_id}: **{title}** — {body}")
        sections.append("\n".join(lines))
    if timeline_text:
        sections.append(f"### Timeline Context\n{timeline_text}")
    if semantic_context and not observations:
        sections.append(f"### Semantic Index\n{semantic_context}")
    if sessions:
        lines = [f"### Sessions ({len(sessions)})"]
        for sess in sessions:
            lines.append(
                f"- {sess.get('id', '?')}: {sess.get('title') or sess.get('summary') or ''}"
            )
        sections.append("\n".join(lines))
    return "\n\n".join(sections)


class ClaudeMemTool(BaseTool):
    """DeepTutor tool interface for opt-in Claude-Mem recall and durable save."""

    _ACTIONS = ("health", "recall", "search", "timeline", "get_observations", "save")

    def __init__(self, client: ClaudeMemClient | None = None) -> None:
        self._client = client

    def _get_client(self) -> ClaudeMemClient:
        return self._client or ClaudeMemClient()

    def get_prompt_hints(self, language: str = "en"):
        return load_prompt_hints(self.name, language=language)

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="claude_mem",
            description=(
                "Opt-in persistent cross-session memory via the local Claude-Mem "
                "worker (http://127.0.0.1:37777). Supports progressive disclosure "
                "recall ('recall', 'search', 'timeline', 'get_observations'), "
                "explicit opt-in durable saving ('save', with automatic <private> "
                "and secret redaction), and worker health checks ('health'). "
                "Never call 'save' silently on every turn; only save when the "
                "user explicitly asks or confirms a durable note."
            ),
            parameters=[
                ToolParameter(
                    name="action",
                    type="string",
                    description="Operation to perform.",
                    enum=list(self._ACTIONS),
                    required=True,
                ),
                ToolParameter(
                    name="project",
                    type="string",
                    description=(
                        "Project namespace (required for all project-scoped "
                        "operations; enforces strict workspace isolation)."
                    ),
                    required=False,
                ),
                ToolParameter(
                    name="query",
                    type="string",
                    description="Search query for 'recall'/'search', or topic query for 'timeline' (mutually exclusive with 'anchor').",
                    required=False,
                ),
                ToolParameter(
                    name="anchor",
                    type="integer",
                    description="Observation ID anchor for 'timeline' (mutually exclusive with 'query').",
                    required=False,
                ),
                ToolParameter(
                    name="ids",
                    type="array",
                    description="Integer observation IDs for 'get_observations'.",
                    items={"type": "integer"},
                    required=False,
                ),
                ToolParameter(
                    name="type",
                    type="string",
                    description="Optional observation type filter for 'search'/'recall'.",
                    required=False,
                ),
                ToolParameter(
                    name="limit",
                    type="integer",
                    description="Maximum items to return (default 10, max 50).",
                    required=False,
                ),
                ToolParameter(
                    name="depth_before",
                    type="integer",
                    description="Timeline entries before anchor (default 5).",
                    required=False,
                ),
                ToolParameter(
                    name="depth_after",
                    type="integer",
                    description="Timeline entries after anchor (default 5).",
                    required=False,
                ),
                ToolParameter(
                    name="text",
                    type="string",
                    description="Durable memory content to save when action='save'.",
                    required=False,
                ),
                ToolParameter(
                    name="title",
                    type="string",
                    description="Optional short title when action='save'.",
                    required=False,
                ),
                ToolParameter(
                    name="metadata",
                    type="object",
                    description="Optional metadata object when action='save'.",
                    required=False,
                ),
                ToolParameter(
                    name="cwd",
                    type="string",
                    description="Optional working directory path when action='save'.",
                    required=False,
                ),
            ],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        action = str(kwargs.get("action") or "").strip().lower()
        if action not in self._ACTIONS:
            return ToolResult(
                content=f"Error: unsupported action {action!r}. Choose one of: {', '.join(self._ACTIONS)}.",
                success=False,
                metadata={"error_type": "invalid_action"},
            )
        try:
            client = self._get_client()
            if action == "health":
                res = await client.health()
                status = res.get("status", "unknown")
                return ToolResult(
                    content=(
                        f"Claude-Mem worker ({res['worker_url']}) status: {status}"
                        if res["ok"]
                        else f"Claude-Mem worker ({res['worker_url']}) is offline: {res.get('error', 'unreachable')}"
                    ),
                    metadata=res,
                )
            project = kwargs.get("project")
            if action == "recall":
                query = str(kwargs.get("query") or "")
                res = await client.recall(
                    query,
                    project=project,
                    obs_type=kwargs.get("type"),
                    limit=kwargs.get("limit", DEFAULT_LIMIT),
                    depth_before=kwargs.get("depth_before", 5),
                    depth_after=kwargs.get("depth_after", 5),
                )
                return ToolResult(content=_format_recall_output(res), metadata=res)
            if action == "search":
                res = await client.search(
                    str(kwargs.get("query") or ""),
                    project=project,
                    obs_type=kwargs.get("type"),
                    limit=kwargs.get("limit", DEFAULT_LIMIT),
                )
                return ToolResult(content=_format_recall_output(res), metadata=res)
            if action == "timeline":
                res = await client.timeline(
                    project=project,
                    anchor=kwargs.get("anchor"),
                    query=kwargs.get("query"),
                    depth_before=kwargs.get("depth_before", 5),
                    depth_after=kwargs.get("depth_after", 5),
                )
                if res.get("offline"):
                    return ToolResult(
                        content=f"Claude-Mem worker is offline ({res.get('error', 'unreachable')}).",
                        metadata=res,
                    )
                return ToolResult(content=res.get("text") or "(empty timeline)", metadata=res)
            if action == "get_observations":
                raw_ids = kwargs.get("ids") or []
                if not isinstance(raw_ids, list):
                    raise ValueError("Claude-Mem 'ids' must be a list of positive integers.")
                res = await client.observations_batch(
                    raw_ids,
                    project=project,
                    limit=kwargs.get("limit"),
                )
                return ToolResult(content=_format_recall_output(res), metadata=res)
            # action == "save"
            res = await client.save(
                str(kwargs.get("text") or ""),
                project=project,
                title=kwargs.get("title"),
                metadata=kwargs.get("metadata"),
                cwd=kwargs.get("cwd"),
            )
            if res.get("skipped"):
                return ToolResult(
                    content="Skipped saving to Claude-Mem because content was empty after redaction.",
                    metadata=res,
                )
            if res.get("offline"):
                return ToolResult(
                    content=f"Claude-Mem worker is offline ({res.get('error', 'save failed')}); note not saved.",
                    metadata=res,
                )
            return ToolResult(
                content=f"Saved note to Claude-Mem project '{res['project']}'.",
                metadata=res,
            )
        except ValueError as exc:
            return ToolResult(
                content=f"Validation error: {exc}",
                success=False,
                metadata={"error_type": "validation_error"},
            )


__all__ = [
    "ClaudeMemClient",
    "ClaudeMemConfig",
    "ClaudeMemTool",
    "DEFAULT_WORKER_URL",
    "MAX_RESPONSE_BYTES",
    "USER_AGENT",
    "is_claude_mem_enabled",
    "parse_observation_ids",
    "redact_sensitive_text",
    "redact_sensitive_value",
    "strip_private_tags",
    "validate_project",
    "validate_worker_url",
]
