"""Opt-in Claude-Mem persistent memory client and DeepTutor tool.

Integrates DeepTutor with a local Claude-Mem worker (default
``http://127.0.0.1:37777``) using the 3-step progressive disclosure workflow
(search/semantic index -> timeline context -> observation batch hydration) plus
explicit opt-in saving.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import ipaddress
import json
import os
import re
from typing import Any
from urllib.parse import urlsplit
import zlib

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
SEMANTIC_MIN_QUERY_CHARS = 20
MAX_JSON_DEPTH = 64
MAX_JSON_INT_DIGITS = 4300
MAX_OBS_ID_DIGITS = 20
MAX_PRIVATE_PASSES = 64
MAX_PRIVATE_ATTR_SCAN = 4096
_POSITIVE_HEALTH_STATUSES = frozenset({"ok", "healthy", "ready"})
_SECURITY_REFUSAL_ERRORS = frozenset(
    {
        "redirect_refused",
        "response_too_large",
        "invalid_content_length",
        "truncated_response",
        "invalid_compression",
        "invalid_json",
        "http_401",
        "http_403",
    }
)

_FORBIDDEN_HEADER_NAMES = frozenset({"origin", "referer"})
_FORBIDDEN_HEADER_PREFIX = "sec-fetch-"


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
_TABLE_OBS_ID_RE = re.compile(r"^\s*\|\s*(?:\*\*|\[)?#(\d{1,20})(?:\*\*|\])?\s*\|")
_TABLE_CELL_ID_RE = re.compile(r"^(?:\*\*|\[)?#(\d{1,20})(?:\*\*|\])?$")
_TABLE_SEP_RE = re.compile(r"^\|\s*:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)+\|?$")
_WORKER_TABLE_META_COLS = frozenset(
    {
        "title",
        "time",
        "date",
        "type",
        "summary",
        "read",
        "work",
        "t",
        "tokens",
        "created",
        "observation",
    }
)
_WORKER_OBS_TABLE_HEADERS = frozenset(
    {
        ("id", "time", "t", "title", "tokens"),
        ("id", "time", "t", "title", "read"),
        ("id", "time", "t", "title", "read", "work"),
    }
)
_STRUCTURAL_OBS_ID_RE = re.compile(
    r"^\s*(?:[-*•]|\d+\.)?\s*(?:\*\*|\[)?(?:Observation\s+)?#(\d{1,20})(?:\*\*|\])?(?=\s|$|[:\-–—.,;)\]])",
    re.IGNORECASE,
)
_SEMANTIC_LIST_ID_RE = re.compile(r"^\s*(?:[-*•]|\d+\.)\s*(?:\*\*|\[)?#(\d{1,20})\b")
_USER_PROMPT_RE = re.compile(
    r"^\s*(?:#{1,6}\s*|\*{1,2}|💬\s*)?User\s+Prompt\s+#\d+\b",
    re.IGNORECASE,
)
_KEYWORD_FALLBACK_NOTICE_RE = re.compile(
    r"^(?:[ \t]*This search used keyword matching\.[^\n]*\n+)",
    re.IGNORECASE,
)
_QUERY_ECHO_OPEN_RE = re.compile(
    r"^(?:\s*#{1,6}\s+)?(?:Timeline\s+for\s+query:\s*|No\s+observations\s+found\s+matching\s+|Found\s+observation\s+matching\s+)(.*)$",
    re.IGNORECASE,
)
_QUERY_ECHO_NO_MATCH_END_RE = re.compile(
    r'"\.\s*Try\s+a\s+different\s+search\s+query\.?$', re.IGNORECASE
)
_QUERY_ECHO_NO_CTX_END_RE = re.compile(
    r'",\s*but\s+no\s+timeline\s+context\s+available\b', re.IGNORECASE
)
_QUERY_ECHO_PREFIXES = (
    "Timeline for query: ",
    "No observations found matching ",
    "Found observation matching ",
)


def is_claude_mem_enabled() -> bool:
    """Return True when the user explicitly opted into Claude-Mem auto-mounting."""
    for env_name in ("DEEPTUTOR_CLAUDE_MEM_ENABLED", "CLAUDE_MEM_ENABLED"):
        raw = os.environ.get(env_name, "").strip().lower()
        if raw in {"1", "true", "yes", "on"}:
            return True
        if raw in {"0", "false", "no", "off"}:
            return False
    return False


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def _validate_token(token: str | None) -> str:
    if token is None:
        return ""
    if not isinstance(token, str):
        raise ValueError("Claude-Mem token must be a string.")
    if _has_control_chars(token):
        raise ValueError("Claude-Mem token must not contain control characters.")
    cleaned = token.strip()
    if not cleaned:
        return ""
    if not cleaned.isascii() or any(ord(ch) <= 32 or ord(ch) == 127 for ch in cleaned):
        raise ValueError(
            "Claude-Mem token must be printable ASCII without whitespace or control chars."
        )
    return cleaned


def validate_project(project: str | None) -> str:
    """Validate required project identifier, failing closed on empty or control chars."""
    if not isinstance(project, str) or _has_control_chars(project):
        raise ValueError("Claude-Mem project is required and must be a clean non-empty string.")
    cleaned = project.strip()
    if not cleaned:
        raise ValueError("Claude-Mem project is required and cannot be empty or whitespace.")
    return cleaned


def validate_worker_url(url: str, *, allow_remote: bool = False) -> str:
    """Validate worker base URL and enforce loopback-only access by default (HTTPS for remote)."""
    if (
        not isinstance(url, str)
        or _has_control_chars(url)
        or any(ch.isspace() for ch in url.strip())
    ):
        raise ValueError("Claude-Mem worker URL cannot be empty or contain whitespace.")
    raw = url.strip().rstrip("/")
    if not raw:
        raise ValueError("Claude-Mem worker URL cannot be empty.")
    parsed = urlsplit(raw)
    if "%" in (parsed.netloc or "") or "%" in (parsed.hostname or ""):
        raise ValueError("Claude-Mem worker URL must not contain percent-encoded hostnames.")
    if parsed.scheme not in {"http", "https"}:
        raise ValueError(f"Unsupported Claude-Mem worker scheme: {parsed.scheme!r}")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("Claude-Mem worker URL must not contain embedded credentials.")
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        raise ValueError(
            "Claude-Mem worker URL must not contain path, query parameters, or fragments."
        )
    host = (parsed.hostname or "").strip().lower()
    if not host:
        raise ValueError("Claude-Mem worker URL must specify a hostname.")
    if not _is_loopback_host(host):
        if not allow_remote:
            raise ValueError(
                f"Refusing non-loopback Claude-Mem worker host {host!r}; "
                "set allow_remote=True only for explicitly trusted remote workers."
            )
        if parsed.scheme != "https":
            raise ValueError(
                "Remote Claude-Mem worker URL must use https:// when allow_remote=True."
            )
    return raw


def _is_loopback_host(host: str) -> bool:
    clean = host.strip("[]").lower()
    if clean in {"localhost", "127.0.0.1", "::1"}:
        return True
    try:
        addr = ipaddress.ip_address(clean)
        if addr.is_loopback:
            return True
        if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
            return addr.ipv4_mapped.is_loopback
        return False
    except ValueError:
        return False


def _find_private_opener_end(text: str, pos: int) -> tuple[int, bool]:
    n = len(text)
    if pos + 8 > n or text[pos : pos + 8].lower() != "<private":
        return -1, False
    if pos + 8 == n:
        return -1, True
    nxt = text[pos + 8]
    if nxt == ">":
        return pos + 9, False
    if not nxt.isspace():
        return -1, False
    quote: str | None = None
    saw_gt_in_quote = False
    limit = min(n, pos + MAX_PRIVATE_ATTR_SCAN)
    j = pos + 9
    while j < limit:
        ch = text[j]
        if quote is not None:
            if ch == quote:
                quote = None
            elif ch == ">":
                saw_gt_in_quote = True
        else:
            if ch in ('"', "'"):
                quote = ch
            elif ch == ">":
                return j + 1, False
        j += 1
    return -1, (j >= pos + MAX_PRIVATE_ATTR_SCAN or (quote is not None and saw_gt_in_quote))


def _strip_private_tags_once(text: str) -> str:
    n = len(text)
    lower = text.lower()
    out: list[str] = []
    i = 0
    depth = 0
    while i < n:
        if lower.startswith("<private", i):
            end_pos, unclosed_tail = _find_private_opener_end(text, i)
            if end_pos != -1:
                depth += 1
                i = end_pos
                continue
            if unclosed_tail:
                break
        if lower.startswith("</private", i):
            j = i + 9
            while j < n and text[j].isspace():
                j += 1
            if j < n and text[j] == ">":
                if depth > 0:
                    depth -= 1
                    i = j + 1
                    continue
        if depth == 0:
            out.append(text[i])
        i += 1
    return "".join(out)


_STRAY_CLOSE_PRIVATE_RE = re.compile(r"</private\s*>", re.IGNORECASE)


def strip_private_tags(text: str) -> str:
    """Iteratively strip nested and unclosed ``<private>`` tags in linear time."""
    current = text
    for _ in range(MAX_PRIVATE_PASSES):
        updated = _strip_private_tags_once(current)
        if updated == current:
            break
        current = updated
    return _STRAY_CLOSE_PRIVATE_RE.sub("", current)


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


def _quote_delta(line: str) -> int:
    count = 0
    escaped = False
    for ch in line:
        if escaped:
            escaped = False
            continue
        if ch == "\\":
            escaped = True
            continue
        if ch == '"':
            count += 1
    return count % 2


def _is_worker_timeline_table_header(stripped_line: str) -> int | None:
    if not stripped_line.startswith("|") or _TABLE_SEP_RE.match(stripped_line):
        return None
    cells = [c.strip() for c in stripped_line.strip("|").split("|")]
    header_idx = next(
        (idx for idx, cell in enumerate(cells) if cell.lower() in {"id", "#"}),
        None,
    )
    if header_idx is not None and any(c.lower() in _WORKER_TABLE_META_COLS for c in cells):
        return header_idx
    return None


def _is_full_worker_obs_table_header(stripped_line: str) -> tuple[int, int] | None:
    if not stripped_line.startswith("|") or _TABLE_SEP_RE.match(stripped_line):
        return None
    cells = [c.strip().lower() for c in stripped_line.strip("|").split("|")]
    if tuple(cells) in _WORKER_OBS_TABLE_HEADERS:
        return 0, len(cells)
    return None


def _is_matching_table_separator(stripped_line: str, expected_cols: int) -> bool:
    if not _TABLE_SEP_RE.match(stripped_line):
        return False
    cells = [c.strip() for c in stripped_line.strip("|").split("|")]
    return len(cells) == expected_cols


def _is_prompt_section_break_heading(stripped: str) -> bool:
    return stripped.startswith("### ") or stripped.startswith("**🎯 #S")


def _is_worker_file_heading(stripped: str) -> bool:
    if not (stripped.startswith("**") and stripped.endswith("**") and len(stripped) > 4):
        return False
    if (
        stripped.startswith("**Anchor:")
        or stripped.startswith("**Window:")
        or stripped.startswith("**🎯 #S")
    ):
        return False
    return True


def _mask_timeline_query_echo(text: str, query: str | None) -> str:
    """Mask an exact echoed timeline query only in the response preamble."""
    if not text or not isinstance(query, str) or not query:
        return text
    stripped_lead = text.lstrip()
    lead_ws = text[: len(text) - len(stripped_lead)]
    notice = ""
    notice_match = _KEYWORD_FALLBACK_NOTICE_RE.match(stripped_lead)
    if notice_match is not None:
        notice = notice_match.group(0)
        stripped_lead = stripped_lead[len(notice) :]
    for heading_prefix in ("", "# ", "## ", "### "):
        for prefix in _QUERY_ECHO_PREFIXES:
            quoted = f'{heading_prefix}{prefix}"{query}"'
            if stripped_lead.startswith(quoted):
                return f'{lead_ws}{notice}{heading_prefix}{prefix}""{stripped_lead[len(quoted) :]}'
            plain = f"{heading_prefix}{prefix}{query}"
            if stripped_lead.startswith(plain):
                return f"{lead_ws}{notice}{heading_prefix}{prefix.rstrip()}{stripped_lead[len(plain) :]}"
    return text


def parse_observation_ids(text: str, *, query: str | None = None) -> list[int]:
    """Extract structural ``<=20``-digit ``#<id>`` IDs while isolating User Prompt & echoes."""
    if not isinstance(text, str) or not text:
        return []
    scan_text = _mask_timeline_query_echo(text, query)
    seen: set[int] = set()
    ids: list[int] = []
    in_fence = False
    in_preamble = True
    in_user_prompt = False
    saw_prompt_break = False
    saw_file_heading = False
    in_query_echo = False
    query_echo_quotes = 0
    pending_obs_header: tuple[int, int] | None = None
    table_id_col: int | None = None
    for line in scan_text.splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if in_query_echo:
            if pending_obs_header is not None:
                id_col, expected_cols = pending_obs_header
                if _is_matching_table_separator(stripped, expected_cols):
                    in_query_echo = False
                    in_preamble = False
                    table_id_col = id_col
                    pending_obs_header = None
                    continue
                pending_obs_header = None
            full_header = _is_full_worker_obs_table_header(stripped)
            if full_header is not None:
                pending_obs_header = full_header
                continue
            query_echo_quotes += stripped.count('"')
            if _QUERY_ECHO_NO_MATCH_END_RE.search(stripped) or _QUERY_ECHO_NO_CTX_END_RE.search(
                stripped
            ):
                in_query_echo = False
                continue
            if stripped.endswith('"') and query_echo_quotes % 2 == 0:
                in_query_echo = False
                continue
            if stripped.startswith("**Anchor:** Observation #") or stripped.startswith(
                "**Window:** "
            ):
                in_query_echo = False
            continue
        if _USER_PROMPT_RE.match(line):
            in_preamble = False
            in_user_prompt = True
            saw_prompt_break = False
            saw_file_heading = False
            pending_obs_header = None
            table_id_col = None
            continue
        if in_user_prompt:
            if not stripped:
                saw_prompt_break = True
                saw_file_heading = False
                pending_obs_header = None
                continue
            if pending_obs_header is not None:
                id_col, expected_cols = pending_obs_header
                if _is_matching_table_separator(stripped, expected_cols):
                    in_user_prompt = False
                    saw_prompt_break = False
                    saw_file_heading = False
                    table_id_col = id_col
                    pending_obs_header = None
                    continue
                pending_obs_header = None
                saw_prompt_break = False
                saw_file_heading = False
                continue
            if saw_file_heading:
                full_header = _is_full_worker_obs_table_header(stripped)
                if full_header is not None:
                    pending_obs_header = full_header
                    continue
                saw_file_heading = False
                saw_prompt_break = False
                continue
            if saw_prompt_break:
                if _is_worker_file_heading(stripped):
                    saw_file_heading = True
                    continue
                if _is_prompt_section_break_heading(stripped):
                    continue
                saw_prompt_break = False
            continue
        if in_preamble:
            echo_match = _QUERY_ECHO_OPEN_RE.match(line)
            if echo_match is not None:
                rest = echo_match.group(1)
                rest_lstrip = rest.lstrip()
                rest_rstrip = rest.rstrip()
                if rest_lstrip.startswith('"'):
                    quote_count = rest_rstrip.count('"')
                    if (
                        _QUERY_ECHO_NO_MATCH_END_RE.search(rest_rstrip)
                        or _QUERY_ECHO_NO_CTX_END_RE.search(rest_rstrip)
                        or (rest_rstrip.endswith('"') and quote_count >= 2 and quote_count % 2 == 0)
                    ):
                        continue
                    in_query_echo = True
                    query_echo_quotes = quote_count
                    pending_obs_header = None
                    table_id_col = None
                    continue
                continue
        if not stripped:
            table_id_col = None
            continue
        if stripped.startswith("|"):
            in_preamble = False
            if _TABLE_SEP_RE.match(stripped):
                continue
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            header_idx = _is_worker_timeline_table_header(stripped)
            if header_idx is not None:
                table_id_col = header_idx
                continue
            if table_id_col is not None and table_id_col < len(cells):
                cell_match = _TABLE_CELL_ID_RE.match(cells[table_id_col])
                if cell_match is not None:
                    raw_digits = cell_match.group(1)
                    if len(raw_digits) <= MAX_OBS_ID_DIGITS:
                        obs_id = int(raw_digits)
                        if obs_id > 0 and obs_id not in seen:
                            seen.add(obs_id)
                            ids.append(obs_id)
                continue
            for idx in range(min(2, len(cells))):
                cell_match = _TABLE_CELL_ID_RE.match(cells[idx])
                if cell_match is not None:
                    raw_digits = cell_match.group(1)
                    if len(raw_digits) <= MAX_OBS_ID_DIGITS:
                        obs_id = int(raw_digits)
                        if obs_id > 0 and obs_id not in seen:
                            seen.add(obs_id)
                            ids.append(obs_id)
                    break
            continue
        table_id_col = None
        if _is_prompt_section_break_heading(stripped) or _is_worker_file_heading(stripped):
            in_preamble = False
            continue
        if stripped.startswith(">"):
            continue
        m = _STRUCTURAL_OBS_ID_RE.match(line) or _SEMANTIC_LIST_ID_RE.match(line)
        if not m:
            continue
        in_preamble = False
        raw_digits = m.group(1)
        if not raw_digits or len(raw_digits) > MAX_OBS_ID_DIGITS:
            continue
        obs_id = int(raw_digits)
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
    token: str = field(default="", repr=False)
    default_project: str = ""
    timeout_s: float = DEFAULT_TIMEOUT_S
    max_response_bytes: int = MAX_RESPONSE_BYTES
    allow_remote: bool = False

    def __post_init__(self) -> None:
        normalized = validate_worker_url(self.base_url, allow_remote=self.allow_remote)
        object.__setattr__(self, "base_url", normalized)
        object.__setattr__(self, "token", _validate_token(self.token))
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

    def __repr__(self) -> str:
        tok = "***" if self.config.token else "None"
        return f"ClaudeMemClient(base_url={self.config.base_url!r}, token={tok})"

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
        include_auth: bool = True,
    ) -> tuple[bool, Any, str]:
        url = f"{self.config.base_url}{path}"
        headers = (
            self._build_headers()
            if include_auth
            else {
                "User-Agent": USER_AGENT,
                "Accept": "application/json",
            }
        )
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
                        return False, None, "redirect_refused"
                    raw_cl_vals = response.headers.get_list("content-length", split_commas=False)
                    if len(raw_cl_vals) > 1:
                        return False, None, "invalid_content_length"
                    expected_len: int | None = None
                    if raw_cl_vals:
                        cl_str = raw_cl_vals[0].strip()
                        if not cl_str or not (cl_str.isascii() and cl_str.isdigit()):
                            return False, None, "invalid_content_length"
                        cl_norm = cl_str.lstrip("0") or "0"
                        if len(cl_norm) > MAX_OBS_ID_DIGITS:
                            return False, None, "invalid_content_length"
                        expected_len = int(cl_norm)
                        if expected_len > self.config.max_response_bytes:
                            return False, None, "response_too_large"
                    raw_enc = (response.headers.get("content-encoding") or "").strip().lower()
                    if raw_enc in {"", "identity"}:
                        encoding = None
                    elif raw_enc in {"gzip", "x-gzip"}:
                        encoding = "gzip"
                    elif raw_enc == "deflate":
                        encoding = "deflate"
                    else:
                        return False, None, "invalid_compression"

                    max_bytes = self.config.max_response_bytes
                    wire_total = 0
                    decoded = bytearray()
                    decompressor = (
                        zlib.decompressobj(16 + zlib.MAX_WBITS) if encoding == "gzip" else None
                    )
                    deflate_eof = False
                    gzip_eof = False
                    deflate_buffered = bytearray()

                    async for chunk in response.aiter_raw():
                        if not chunk:
                            continue
                        wire_total += len(chunk)
                        if wire_total > max_bytes:
                            return False, None, "response_too_large"
                        if encoding is None:
                            decoded.extend(chunk)
                            if len(decoded) > max_bytes:
                                return False, None, "response_too_large"
                        elif encoding == "deflate":
                            if deflate_eof:
                                return False, None, "invalid_compression"
                            if decompressor is None:
                                deflate_buffered.extend(chunk)
                                if len(deflate_buffered) < 2:
                                    continue
                                pending = bytes(deflate_buffered)
                                deflate_buffered.clear()
                                try:
                                    decompressor = zlib.decompressobj(zlib.MAX_WBITS)
                                    out = decompressor.decompress(
                                        pending, max_bytes - len(decoded) + 1
                                    )
                                except zlib.error:
                                    decompressor = zlib.decompressobj(-zlib.MAX_WBITS)
                                    out = decompressor.decompress(
                                        pending, max_bytes - len(decoded) + 1
                                    )
                            else:
                                out = decompressor.decompress(chunk, max_bytes - len(decoded) + 1)
                            decoded.extend(out)
                            if len(decoded) > max_bytes or decompressor.unconsumed_tail:
                                return False, None, "response_too_large"
                            if decompressor.eof:
                                decoded.extend(decompressor.flush(max_bytes - len(decoded) + 1))
                                if len(decoded) > max_bytes:
                                    return False, None, "response_too_large"
                                if decompressor.unused_data:
                                    return False, None, "invalid_compression"
                                deflate_eof = True
                        else:
                            pending = chunk
                            while pending:
                                if decompressor is None:
                                    decompressor = zlib.decompressobj(16 + zlib.MAX_WBITS)
                                    gzip_eof = False
                                out = decompressor.decompress(pending, max_bytes - len(decoded) + 1)
                                decoded.extend(out)
                                if len(decoded) > max_bytes or decompressor.unconsumed_tail:
                                    return False, None, "response_too_large"
                                if decompressor.eof:
                                    decoded.extend(decompressor.flush(max_bytes - len(decoded) + 1))
                                    if len(decoded) > max_bytes:
                                        return False, None, "response_too_large"
                                    gzip_eof = True
                                    pending = decompressor.unused_data
                                    decompressor = None
                                else:
                                    gzip_eof = False
                                    pending = b""

                    if expected_len is not None and wire_total != expected_len:
                        return False, None, "truncated_response"
                    if encoding == "deflate":
                        if deflate_buffered:
                            pending = bytes(deflate_buffered)
                            try:
                                decompressor = zlib.decompressobj(zlib.MAX_WBITS)
                                out = decompressor.decompress(pending, max_bytes - len(decoded) + 1)
                            except zlib.error:
                                decompressor = zlib.decompressobj(-zlib.MAX_WBITS)
                                out = decompressor.decompress(pending, max_bytes - len(decoded) + 1)
                            decoded.extend(out)
                            if len(decoded) > max_bytes or decompressor.unconsumed_tail:
                                return False, None, "response_too_large"
                            if decompressor.eof:
                                deflate_eof = True
                                if decompressor.unused_data:
                                    return False, None, "invalid_compression"
                        if decompressor is None or not deflate_eof:
                            return False, None, "invalid_compression"
                    elif encoding == "gzip":
                        if decompressor is not None and not gzip_eof:
                            return False, None, "invalid_compression"
                    raw = bytes(decoded)
                    if response.status_code in (401, 403):
                        return False, None, f"http_{response.status_code}"
                    if response.status_code < 200 or response.status_code >= 300:
                        return False, None, f"HTTP {response.status_code}"
                    if not raw.strip():
                        return True, {}, ""
                    text = raw.decode("utf-8")
                    depth = 0
                    in_str = False
                    esc = False
                    n = len(text)
                    i = 0
                    while i < n:
                        ch = text[i]
                        if in_str:
                            if esc:
                                esc = False
                            elif ch == "\\":
                                esc = True
                            elif ch == '"':
                                in_str = False
                            i += 1
                            continue
                        if ch == '"':
                            in_str = True
                        elif ch in "{[":
                            depth += 1
                            if depth > MAX_JSON_DEPTH:
                                return False, None, "invalid_json"
                        elif ch in "}]" and depth > 0:
                            depth -= 1
                        elif ch == "-" or ch.isdigit():
                            start = i + 1 if ch == "-" else i
                            if start < n and text[start].isdigit():
                                end = start
                                while end < n and text[end].isdigit():
                                    end += 1
                                if end - start > MAX_JSON_INT_DIGITS:
                                    return False, None, "invalid_json"
                                i = end
                                continue
                        i += 1

                    def _reject_non_finite(val: str) -> Any:
                        raise ValueError(f"Non-finite JSON constant: {val}")

                    def _bounded_int(val: str) -> int:
                        d = val[1:] if val.startswith("-") else val
                        if len(d) > MAX_JSON_INT_DIGITS:
                            raise ValueError("JSON integer exceeds 4300 digits")
                        return int(val)

                    parsed = json.loads(
                        text, parse_constant=_reject_non_finite, parse_int=_bounded_int
                    )
                    return True, parsed, ""
        except httpx.RemoteProtocolError:
            return False, None, "truncated_response"
        except (httpx.HTTPError, OSError):
            return False, None, "offline"
        except zlib.error:
            return False, None, "invalid_compression"
        except (UnicodeDecodeError, ValueError, RecursionError):
            return False, None, "invalid_json"

    async def health(self) -> dict[str, Any]:
        """Probe ``GET /api/health`` with zero auth headers and positive confirmation."""
        ok, payload, error = await self._request("GET", "/api/health", include_auth=False)
        if not ok:
            return {
                "ok": False,
                "status": "offline" if error == "offline" else "error",
                "worker_url": self.config.base_url,
                "error": error,
            }
        if not isinstance(payload, dict):
            return {
                "ok": False,
                "status": "error",
                "worker_url": self.config.base_url,
                "error": "invalid_health_payload",
            }
        if (
            payload.get("isError") is True
            or payload.get("ok") is False
            or payload.get("success") is False
            or payload.get("healthy") is False
        ):
            return {
                "ok": False,
                "status": "error",
                "worker_url": self.config.base_url,
                "error": "health_refused",
            }
        raw_status = payload.get("status")
        status_str = str(raw_status).strip().lower() if isinstance(raw_status, str) else ""
        if not (
            payload.get("ok") is True
            or payload.get("healthy") is True
            or status_str in _POSITIVE_HEALTH_STATUSES
        ):
            return {
                "ok": False,
                "status": "error",
                "worker_url": self.config.base_url,
                "error": "unconfirmed_health_payload",
            }
        return {
            "ok": True,
            "status": str(raw_status or "ok"),
            "worker_url": self.config.base_url,
            **payload,
        }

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
            params["obs_type"] = obs_type.strip()
        ok, payload, error = await self._request("GET", "/api/search", params=params)
        if (
            not ok
            or not isinstance(payload, dict)
            or payload.get("isError") is True
            or payload.get("ok") is False
            or payload.get("success") is False
        ):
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
        if len(cleaned_query) < SEMANTIC_MIN_QUERY_CHARS:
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
        if (
            not ok
            or not isinstance(payload, dict)
            or payload.get("isError") is True
            or payload.get("ok") is False
            or payload.get("success") is False
        ):
            return {
                "context": "",
                "ids": [],
                "count": 0,
                "skipped": False,
                "offline": True,
                "error": error or "invalid_response",
            }
        context_text = str(payload.get("context") or "")
        ids = parse_observation_ids(context_text, query=cleaned_query)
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
        if (
            not ok
            or not isinstance(payload, dict)
            or payload.get("isError") is True
            or payload.get("ok") is False
            or payload.get("success") is False
        ):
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
            "ids": parse_observation_ids(text, query=cleaned_query if has_query else None),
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
        has_obs_type = isinstance(obs_type, str) and bool(obs_type.strip())
        if (
            not candidate_ids
            and not has_obs_type
            and search_res.get("error") not in _SECURITY_REFUSAL_ERRORS
            and len(cleaned_query) >= SEMANTIC_MIN_QUERY_CHARS
        ):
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
