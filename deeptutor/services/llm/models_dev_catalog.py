"""Offline-first models.dev catalog resolver, capability lookup, and model recommender.

Loads the deterministic gzipped snapshot bundled at
``deeptutor/services/llm/models_dev.json.gz`` lazily on first access, and
supports atomic in-memory online refreshes from ``https://models.dev/api.json``
without mutating packaged files on disk.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
import gzip
import json
import logging
import math
from pathlib import Path
import re
import threading
from typing import Any, Literal
from urllib.parse import urlsplit
import weakref

import httpx

from deeptutor.services.file_io import atomic_write_json
from deeptutor.services.llm.openai_http_client import disable_ssl_verify_enabled
from deeptutor.services.path_service import get_shared_cache_root

logger = logging.getLogger(__name__)

DEFAULT_MODELS_DEV_URL = "https://models.dev/api.json"
BUNDLED_SNAPSHOT_PATH = Path(__file__).resolve().parent / "models_dev.json.gz"

# Authoritative first-party model creators in priority order. Consulted ahead of
# third-party resellers when resolving bare or vendor-namespaced model IDs.
FIRST_PARTY_PUBLISHERS: tuple[str, ...] = (
    "openai",
    "anthropic",
    "google",
    "deepseek",
    "alibaba-cn",
    "alibaba",
    "zhipuai",
    "zai",
    "moonshotai-cn",
    "moonshotai",
    "kimi-code-plan-cn",
    "kimi-code-plan-global",
    "minimax",
    "minimax-cn",
    "xai",
    "mistral",
    "volcengine",
    "byteplus",
    "stepfun",
    "xiaomi",
    "nvidia",
    "cohere",
    "huggingface",
)

# DeepTutor binding name -> models.dev publisher keys (ordered by preference).
BINDING_TO_PUBLISHERS: dict[str, tuple[str, ...]] = {
    "openai": ("openai",),
    "openai_codex": ("openai",),
    "azure_openai": ("azure", "openai"),
    "anthropic": ("anthropic",),
    "claude": ("anthropic",),
    "claude_code": ("anthropic",),
    "deepseek": ("deepseek",),
    "gemini": ("google", "google-vertex"),
    "google": ("google", "google-vertex"),
    "zhipu": ("zhipuai", "zai", "zhipuai-coding-plan", "zai-coding-plan"),
    "dashscope": (
        "alibaba-cn",
        "alibaba",
        "alibaba-coding-plan-cn",
        "alibaba-coding-plan",
    ),
    "aliyun": ("alibaba-cn", "alibaba"),
    "moonshot": (
        "moonshotai-cn",
        "moonshotai",
        "kimi-code-plan-cn",
        "kimi-code-plan-global",
    ),
    "minimax": (
        "minimax",
        "minimax-cn",
        "minimax-coding-plan",
        "minimax-cn-coding-plan",
    ),
    "minimax_anthropic": ("minimax", "minimax-cn"),
    "mistral": ("mistral",),
    "xai": ("xai",),
    "stepfun": ("stepfun", "stepfun-ai"),
    "xiaomi_mimo": (
        "xiaomi",
        "xiaomi-token-plan-cn",
        "xiaomi-token-plan-sgp",
        "xiaomi-token-plan-ams",
    ),
    "volcengine": ("volcengine",),
    "volcengine_coding_plan": ("volcengine-coding-plan", "volcengine"),
    "byteplus": ("byteplus", "volcengine"),
    "byteplus_coding_plan": ("byteplus", "volcengine-coding-plan", "volcengine"),
    "siliconflow": ("siliconflow-cn", "siliconflow"),
    "openrouter": ("openrouter",),
    "aihubmix": ("aihubmix",),
    "novita": ("novita-ai",),
    "nvidia_nim": ("nvidia",),
    "groq": ("groq",),
    "together": ("togetherai",),
    "together_ai": ("togetherai",),
    "github_copilot": ("github-copilot",),
    "edenai": ("edenai",),
    "requesty": ("requesty",),
}

# Multi-vendor gateway / aggregator bindings that legitimately serve models from
# any first-party publisher even when the model ID has no ``vendor/`` prefix.
GATEWAY_BINDINGS: frozenset[str] = frozenset(
    {
        "deeptutor",
        "openrouter",
        "siliconflow",
        "aihubmix",
        "modelgo",
        "modelflare",
        "novita",
        "atlascloud",
        "unifically",
        "cheaperinference",
        "api_route",
        "requesty",
        "futureinfra",
        "opper",
        "y_api",
        "onomeo",
        "runcrate",
        "llmtr",
        "cloudgpu",
        "fluence",
        "sidehop",
        "standardcompute",
        "edenai",
        "nvidia_nim",
        "groq",
        "together",
        "together_ai",
        "github_copilot",
        "codebuddy",
    }
)

# Explicit ``vendor/model`` namespace prefixes -> authoritative models.dev publishers.
VENDOR_PREFIX_TO_PUBLISHERS: dict[str, tuple[str, ...]] = {
    "openai": ("openai",),
    "anthropic": ("anthropic",),
    "google": ("google",),
    "deepseek": ("deepseek",),
    "deepseek-ai": ("deepseek",),
    "qwen": ("alibaba-cn", "alibaba"),
    "alibaba": ("alibaba-cn", "alibaba"),
    "zhipuai": ("zhipuai", "zai"),
    "zai": ("zhipuai", "zai"),
    "z-ai": ("zhipuai", "zai"),
    "zai-org": ("zhipuai", "zai"),
    "thudm": ("zhipuai", "zai"),
    "moonshotai": ("moonshotai-cn", "moonshotai", "kimi-code-plan-global"),
    "moonshot": ("moonshotai-cn", "moonshotai", "kimi-code-plan-global"),
    "kimi": ("moonshotai-cn", "moonshotai", "kimi-code-plan-global"),
    "minimax": ("minimax", "minimax-cn"),
    "minimaxai": ("minimax", "minimax-cn"),
    "x-ai": ("xai",),
    "xai": ("xai",),
    "mistralai": ("mistral",),
    "mistral": ("mistral",),
    "bytedance": ("volcengine", "byteplus"),
    "bytedance-seed": ("volcengine", "byteplus"),
    "volcengine": ("volcengine", "byteplus"),
    "stepfun": ("stepfun", "stepfun-ai"),
    "stepfun-ai": ("stepfun", "stepfun-ai"),
    "xiaomi": ("xiaomi",),
    "nvidia": ("nvidia",),
}

_MAINSTREAM_VENDOR_PREFIXES: frozenset[str] = frozenset(VENDOR_PREFIX_TO_PUBLISHERS)

_DATED_SUFFIX_RE = re.compile(r"-\d{4}-?\d{2}-?\d{2}$")
_NON_CHAT_RE = re.compile(
    r"(?:^|[/._-])(?:"
    r"embed(?:ding)?s?|re-?rank(?:er|ing)?|moderations?|whisper|tts|asr|stt|"
    r"transcri(?:be|ption)|realtime|live|speech|dall-?e|imagen|seedream|seedance|"
    r"wanx|flux|sdxl|stable-diffusion|cogview|cogvideox?|kolors|veo|sora|kling|"
    r"hailuo|vidu|ocr|guard|safeguard|deep-research|computer-use|audio-preview|"
    r"lyria|music"
    r")(?:$|[/._-]|[0-9])",
    re.IGNORECASE,
)
_PREVIEW_RE = re.compile(
    r"(?:^|[/._:-])(?:preview|exp|experimental|alpha|beta|nightly|test)(?:$|[/._:-]|[0-9])",
    re.IGNORECASE,
)
_SPECIALIZED_VARIANT_RE = re.compile(
    r"(?:-healthcare|-legal|-medical|-finance|-doc|-customtools|-chat-latest|-highspeed|:tee|:free|:exacto|:nitro|:extended)\b",
    re.IGNORECASE,
)

# First-party bindings prefer their own native model families ahead of third-party
# models resold on the same cloud marketplace (e.g. Qwen ahead of hosted MiniMax on
# DashScope, Doubao ahead of hosted third-party models on VolcEngine, Mistral ahead
# of hosted GLM on Mistral La Plateforme).
_BINDING_NATIVE_TOKENS: dict[str, tuple[str, ...]] = {
    "openai": ("openai", "gpt", "o1", "o3", "o4"),
    "openai_codex": ("openai", "gpt"),
    "azure_openai": ("openai", "gpt", "o1", "o3", "o4"),
    "anthropic": ("anthropic", "claude"),
    "claude": ("anthropic", "claude"),
    "claude_code": ("anthropic", "claude"),
    "deepseek": ("deepseek",),
    "gemini": ("google", "gemini"),
    "google": ("google", "gemini"),
    "zhipu": ("zhipuai", "zai", "glm"),
    "dashscope": ("alibaba", "qwen", "qwq", "qvq"),
    "aliyun": ("alibaba", "qwen", "qwq", "qvq"),
    "moonshot": ("moonshotai", "moonshot", "kimi"),
    "minimax": ("minimax",),
    "minimax_anthropic": ("minimax",),
    "mistral": ("mistral", "codestral", "magistral", "ministral", "pixtral", "devstral"),
    "xai": ("xai", "grok"),
    "stepfun": ("stepfun", "step"),
    "xiaomi_mimo": ("xiaomi", "mimo"),
    "volcengine": ("volcengine", "bytedance", "doubao"),
    "volcengine_coding_plan": ("volcengine", "bytedance", "doubao"),
    "byteplus": ("byteplus", "volcengine", "bytedance", "doubao"),
    "byteplus_coding_plan": ("byteplus", "volcengine", "bytedance", "doubao"),
}


class ModelsDevRefreshError(RuntimeError):
    """Raised when an online refresh from models.dev fails."""


@dataclass(frozen=True)
class CatalogModelRecord:
    """Normalized metadata for one (publisher, model) entry in models.dev."""

    provider_key: str
    model_id: str
    name: str = ""
    family: str = ""
    tool_call: bool | None = None
    structured_output: bool | None = None
    reasoning: bool = False
    inputs: tuple[str, ...] = ("text",)
    outputs: tuple[str, ...] = ("text",)
    attachment: bool = False
    context_window: int | None = None
    max_output: int | None = None
    cost_output: float | None = None
    release_date: str = ""
    status: str = ""
    experimental: bool = False
    canonical_id: str = ""

    @property
    def supports_vision(self) -> bool:
        return "image" in self.inputs


@dataclass
class _CatalogIndex:
    source: Literal["bundled", "remote"]
    url: str
    snapshot_date: str
    fetched_at: str | None
    provider_count: int
    model_count: int
    providers: dict[str, dict[str, CatalogModelRecord]]
    provider_ordered_models: dict[str, tuple[CatalogModelRecord, ...]]
    provider_hosts: dict[str, tuple[str, ...]]
    by_lower_id: dict[str, tuple[CatalogModelRecord, ...]]
    by_bare_id: dict[str, tuple[CatalogModelRecord, ...]]


_catalog_lock = threading.RLock()
_refresh_locks: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = (
    weakref.WeakKeyDictionary()
)
_active_index: _CatalogIndex | None = None
_cache_version: tuple[int, int, int] | None = None
_last_refresh_error: str | None = None


def _get_refresh_async_lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    with _catalog_lock:
        lock = _refresh_locks.get(loop)
        if lock is None:
            lock = asyncio.Lock()
            _refresh_locks[loop] = lock
        return lock


def distill_models_dev_payload(
    raw_data: Mapping[str, Any],
    *,
    snapshot_date: str | None = None,
) -> dict[str, Any]:
    """Distill a raw models.dev JSON mapping into DeepTutor's compact catalog schema."""
    if not isinstance(raw_data, Mapping) or not raw_data:
        raise ValueError("models.dev payload must be a non-empty JSON object.")

    providers_out: dict[str, dict[str, Any]] = {}
    total_models = 0

    for provider_key, provider_val in sorted(raw_data.items()):
        if not isinstance(provider_key, str) or not isinstance(provider_val, Mapping):
            continue
        models_in = provider_val.get("models")
        if not isinstance(models_in, Mapping) or not models_in:
            continue

        models_out: dict[str, dict[str, Any]] = {}
        for model_key, model_val in sorted(models_in.items()):
            if not isinstance(model_val, Mapping):
                continue
            model_id = str(model_val.get("id") or model_key or "").strip()
            if not model_id:
                continue

            limit = model_val.get("limit") if isinstance(model_val.get("limit"), Mapping) else {}
            cost = model_val.get("cost") if isinstance(model_val.get("cost"), Mapping) else {}
            modalities = (
                model_val.get("modalities")
                if isinstance(model_val.get("modalities"), Mapping)
                else {}
            )

            entry: dict[str, Any] = {}
            name = str(model_val.get("name") or "").strip()
            if name and name != model_id:
                entry["n"] = name
            family = str(model_val.get("family") or "").strip()
            if family:
                entry["f"] = family
            if isinstance(model_val.get("tool_call"), bool):
                entry["tc"] = model_val["tool_call"]
            if isinstance(model_val.get("structured_output"), bool):
                entry["so"] = model_val["structured_output"]
            if model_val.get("reasoning") is True:
                entry["r"] = True

            inputs = [str(x) for x in (modalities.get("input") or []) if isinstance(x, str) and x]
            outputs = [str(x) for x in (modalities.get("output") or []) if isinstance(x, str) and x]
            if inputs and inputs != ["text"]:
                entry["in"] = inputs
            elif not inputs and model_val.get("attachment") is True:
                entry["att"] = True
            if outputs and outputs != ["text"]:
                entry["out"] = outputs

            ctx = limit.get("context")
            if (
                isinstance(ctx, (int, float))
                and not isinstance(ctx, bool)
                and math.isfinite(ctx)
                and ctx > 0
            ):
                entry["ctx"] = int(ctx)
            max_out = limit.get("output")
            if (
                isinstance(max_out, (int, float))
                and not isinstance(max_out, bool)
                and math.isfinite(max_out)
                and max_out > 0
            ):
                entry["out_max"] = int(max_out)

            cost_out = cost.get("output")
            if (
                isinstance(cost_out, (int, float))
                and not isinstance(cost_out, bool)
                and math.isfinite(cost_out)
                and cost_out >= 0
            ):
                entry["co"] = round(float(cost_out), 4)

            release_date = model_val.get("release_date") or model_val.get("last_updated")
            if isinstance(release_date, str) and release_date.strip():
                entry["dt"] = release_date.strip()[:10]

            status = model_val.get("status")
            if isinstance(status, str) and status.strip():
                entry["st"] = status.strip().lower()
            if model_val.get("experimental") is True:
                entry["exp"] = True

            canonical = model_val.get("canonical_model_id")
            if isinstance(canonical, str) and canonical.strip():
                entry["cid"] = canonical.strip()

            models_out[model_id] = entry
            total_models += 1

        if models_out:
            provider_entry: dict[str, Any] = {"m": models_out}
            provider_name = str(provider_val.get("name") or "").strip()
            if provider_name:
                provider_entry["n"] = provider_name
            api_url = str(provider_val.get("api") or "").strip()
            if api_url:
                provider_entry["api"] = api_url
            providers_out[provider_key] = provider_entry

    if not providers_out or total_models == 0:
        raise ValueError("models.dev payload contained zero usable models.")

    date_str = snapshot_date or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    return {
        "v": 1,
        "source": DEFAULT_MODELS_DEV_URL,
        "snapshot_date": date_str,
        "provider_count": len(providers_out),
        "model_count": total_models,
        "p": providers_out,
    }


def encode_snapshot_gzip(snapshot: Mapping[str, Any]) -> bytes:
    """Deterministic (mtime=0) gzipped JSON encoding for bundled snapshots."""
    raw = json.dumps(snapshot, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return gzip.compress(raw, compresslevel=9, mtime=0)


def _build_index(
    snapshot: Mapping[str, Any],
    *,
    source: Literal["bundled", "remote"],
    fetched_at: str | None = None,
) -> _CatalogIndex:
    raw_providers = snapshot.get("p")
    if not isinstance(raw_providers, Mapping):
        raise ValueError("Invalid models.dev snapshot: missing 'p' mapping.")

    providers: dict[str, dict[str, CatalogModelRecord]] = {}
    provider_ordered_models: dict[str, tuple[CatalogModelRecord, ...]] = {}
    hosts_acc: dict[str, list[str]] = {}
    lower_acc: dict[str, list[CatalogModelRecord]] = {}
    bare_acc: dict[str, list[CatalogModelRecord]] = {}
    total_models = 0

    for provider_key, provider_val in raw_providers.items():
        if not isinstance(provider_key, str) or not isinstance(provider_val, Mapping):
            continue
        models_map = provider_val.get("m")
        if not isinstance(models_map, Mapping) or not models_map:
            continue

        api_url = str(provider_val.get("api") or "").strip()
        if api_url:
            host = (urlsplit(api_url).hostname or "").lower()
            if host:
                hosts_acc.setdefault(host, []).append(provider_key)

        by_id: dict[str, CatalogModelRecord] = {}
        ordered: list[CatalogModelRecord] = []
        for model_id, entry in models_map.items():
            if not isinstance(model_id, str) or not isinstance(entry, Mapping):
                continue
            raw_in = entry.get("in")
            inputs = (
                tuple(str(x) for x in raw_in if isinstance(x, str) and x)
                if isinstance(raw_in, list) and raw_in
                else ("text",)
            )
            raw_out = entry.get("out")
            outputs = (
                tuple(str(x) for x in raw_out if isinstance(x, str) and x)
                if isinstance(raw_out, list) and raw_out
                else ("text",)
            )
            tc = entry.get("tc")
            so = entry.get("so")
            ctx = entry.get("ctx")
            out_max = entry.get("out_max")
            co = entry.get("co")
            rec = CatalogModelRecord(
                provider_key=provider_key,
                model_id=model_id,
                name=str(entry.get("n") or model_id),
                family=str(entry.get("f") or ""),
                tool_call=tc if isinstance(tc, bool) else None,
                structured_output=so if isinstance(so, bool) else None,
                reasoning=entry.get("r") is True,
                inputs=inputs,
                outputs=outputs,
                attachment=entry.get("att") is True,
                context_window=int(ctx) if isinstance(ctx, int) and ctx > 0 else None,
                max_output=int(out_max) if isinstance(out_max, int) and out_max > 0 else None,
                cost_output=float(co) if isinstance(co, (int, float)) else None,
                release_date=str(entry.get("dt") or ""),
                status=str(entry.get("st") or ""),
                experimental=entry.get("exp") is True,
                canonical_id=str(entry.get("cid") or ""),
            )
            lower_key = model_id.lower()
            by_id[lower_key] = rec
            ordered.append(rec)
            lower_acc.setdefault(lower_key, []).append(rec)
            bare_key = lower_key.rsplit("/", 1)[-1]
            bare_acc.setdefault(bare_key, []).append(rec)
            total_models += 1

        if by_id:
            providers[provider_key] = by_id
            provider_ordered_models[provider_key] = tuple(ordered)

    return _CatalogIndex(
        source=source,
        url=str(snapshot.get("source") or DEFAULT_MODELS_DEV_URL),
        snapshot_date=str(snapshot.get("snapshot_date") or ""),
        fetched_at=fetched_at,
        provider_count=len(providers),
        model_count=total_models,
        providers=providers,
        provider_ordered_models=provider_ordered_models,
        provider_hosts={host: tuple(keys) for host, keys in hosts_acc.items()},
        by_lower_id={k: tuple(v) for k, v in lower_acc.items()},
        by_bare_id={k: tuple(v) for k, v in bare_acc.items()},
    )


def refreshed_catalog_cache_path() -> Path:
    """Shared on-disk cache for an online refresh, so every worker sees it."""
    return get_shared_cache_root() / "models_dev_catalog.json"


def _snapshot_version() -> tuple[int, int, int] | None:
    try:
        stat = refreshed_catalog_cache_path().stat()
    except OSError:
        return None
    return stat.st_ino, stat.st_mtime_ns, stat.st_size


def _load_cached_index() -> _CatalogIndex | None:
    path = refreshed_catalog_cache_path()
    try:
        if not path.is_file():
            return None
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, Mapping):
            return None
        fetched_at = payload.get("fetched_at")
        return _build_index(
            payload,
            source="remote",
            fetched_at=str(fetched_at) if fetched_at else None,
        )
    except Exception:
        logger.warning("Ignoring unreadable models.dev catalog cache at %s", path, exc_info=True)
        return None


def _write_cached_snapshot(snapshot: dict[str, Any]) -> None:
    path = refreshed_catalog_cache_path()
    try:
        atomic_write_json(path, snapshot)
    except OSError:
        logger.warning(
            "Could not persist refreshed models.dev catalog cache at %s", path, exc_info=True
        )


def _load_bundled_index() -> _CatalogIndex:
    if not BUNDLED_SNAPSHOT_PATH.is_file():
        logger.warning("Bundled models.dev snapshot not found at %s", BUNDLED_SNAPSHOT_PATH)
        return _CatalogIndex(
            source="bundled",
            url=DEFAULT_MODELS_DEV_URL,
            snapshot_date="",
            fetched_at=None,
            provider_count=0,
            model_count=0,
            providers={},
            provider_ordered_models={},
            provider_hosts={},
            by_lower_id={},
            by_bare_id={},
        )
    payload = json.loads(gzip.decompress(BUNDLED_SNAPSHOT_PATH.read_bytes()).decode("utf-8"))
    return _build_index(payload, source="bundled")


def _get_index() -> _CatalogIndex:
    global _active_index, _cache_version
    with _catalog_lock:
        # Detect atomic replacements made by another, already running API worker.
        version = _snapshot_version()
        if _active_index is None or version != _cache_version:
            _active_index = _load_cached_index() or _load_bundled_index()
            _cache_version = version
        return _active_index


def _clear_cached_index() -> None:
    path = refreshed_catalog_cache_path()
    try:
        path.unlink(missing_ok=True)
    except OSError:
        logger.warning("Could not remove models.dev catalog cache at %s", path, exc_info=True)


def reset_models_dev_catalog() -> None:
    """Reset catalog state back to the bundled snapshot, dropping any refresh cache."""
    global _active_index, _cache_version, _last_refresh_error
    with _catalog_lock:
        _active_index = None
        _cache_version = None
        _last_refresh_error = None
        _clear_cached_index()


def get_models_dev_catalog_status() -> dict[str, Any]:
    """Return non-sensitive metadata describing the active models.dev catalog."""
    with _catalog_lock:
        index = _get_index()
        err = _last_refresh_error
    return {
        "source": index.source,
        "url": index.url,
        "snapshot_date": index.snapshot_date,
        "fetched_at": index.fetched_at,
        "provider_count": index.provider_count,
        "model_count": index.model_count,
        "last_error": err,
    }


async def refresh_models_dev_catalog(
    url: str = DEFAULT_MODELS_DEV_URL,
    *,
    timeout: float = 20.0,
) -> dict[str, Any]:
    """Fetch the latest models.dev JSON online and atomically swap the in-memory index."""
    global _active_index, _cache_version, _last_refresh_error
    async with _get_refresh_async_lock():
        try:
            async with httpx.AsyncClient(
                timeout=timeout,
                follow_redirects=True,
                verify=not disable_ssl_verify_enabled(),
                headers={"User-Agent": "DeepTutor-ModelCatalog/1.0"},
            ) as client:
                response = await client.get(url)
                response.raise_for_status()
                raw_data = response.json()
            fetched_now = datetime.now(timezone.utc)
            snapshot = distill_models_dev_payload(
                raw_data,
                snapshot_date=fetched_now.strftime("%Y-%m-%d"),
            )
            fetched_at = fetched_now.strftime("%Y-%m-%dT%H:%M:%SZ")
            snapshot["fetched_at"] = fetched_at
            new_index = _build_index(snapshot, source="remote", fetched_at=fetched_at)
        except httpx.TimeoutException as exc:
            msg = "Timed out while fetching models.dev catalog."
            with _catalog_lock:
                _last_refresh_error = msg
            raise ModelsDevRefreshError(msg) from exc
        except httpx.HTTPStatusError as exc:
            msg = f"models.dev returned HTTP {exc.response.status_code}."
            with _catalog_lock:
                _last_refresh_error = msg
            raise ModelsDevRefreshError(msg) from exc
        except httpx.HTTPError as exc:
            msg = "Could not connect to models.dev."
            with _catalog_lock:
                _last_refresh_error = msg
            raise ModelsDevRefreshError(msg) from exc
        except (ValueError, TypeError, OverflowError) as exc:
            msg = f"Invalid models.dev catalog payload: {exc}"
            with _catalog_lock:
                _last_refresh_error = msg
            raise ModelsDevRefreshError(msg) from exc

        await asyncio.to_thread(_write_cached_snapshot, snapshot)
        with _catalog_lock:
            _active_index = new_index
            _cache_version = _snapshot_version()
            _last_refresh_error = None
        return get_models_dev_catalog_status()


def _normalize_model_id(model_id: str) -> str:
    raw = (model_id or "").strip()
    if not raw:
        return ""
    if raw.lower().startswith("models/"):
        raw = raw[7:].strip()
    return raw


def _candidate_keys(lower_id: str) -> tuple[str, ...]:
    """Exact and ISO-date-stripped spellings, never stripping quantization `:tag` suffixes."""
    keys = [lower_id]
    if ":" not in lower_id:
        dated = _DATED_SUFFIX_RE.sub("", lower_id)
        if dated and dated != lower_id:
            keys.append(dated)
    return tuple(keys)


def _publishers_for_binding(
    index: _CatalogIndex,
    binding: str | None,
    base_url: str | None = None,
) -> tuple[str, ...]:
    found: list[str] = []
    binding_lower = (binding or "").strip().lower().replace("-", "_")
    if binding_lower:
        for pub in BINDING_TO_PUBLISHERS.get(binding_lower, ()):
            if pub in index.providers and pub not in found:
                found.append(pub)
        hyphen = binding_lower.replace("_", "-")
        for direct in (binding_lower, hyphen):
            if direct in index.providers and direct not in found:
                found.append(direct)
    if base_url:
        host = (urlsplit(base_url.strip()).hostname or "").lower()
        if host:
            for pub in index.provider_hosts.get(host, ()):
                if pub in index.providers and pub not in found:
                    found.append(pub)
    return tuple(found)


def _search_publishers(
    index: _CatalogIndex,
    publishers: Iterable[str],
    candidate_ids: Sequence[str],
) -> CatalogModelRecord | None:
    for pub in publishers:
        table = index.providers.get(pub)
        if not table:
            continue
        for key in candidate_ids:
            rec = table.get(key)
            if rec is not None:
                return rec
    return None


def lookup_catalog_model(
    model_id: str | None,
    *,
    binding: str | None = None,
    base_url: str | None = None,
) -> CatalogModelRecord | None:
    """Resolve authoritative models.dev metadata for *model_id*.

    Resolution priority:
    1. Publishers mapped directly from *binding* / *base_url* (trying full ID first,
       then bare ID when *model_id* carries a ``vendor/`` namespace).
    2. Explicit ``vendor/model`` namespace mapped to its official first-party publisher.
    3. Official ``FIRST_PARTY_PUBLISHERS`` when *binding* is unset or is a multi-vendor
       gateway / aggregator. (Single-vendor bindings do not fall through to unrelated
       vendors for un-namespaced IDs.)
    """
    cleaned = _normalize_model_id(model_id or "")
    if not cleaned:
        return None

    index = _get_index()
    if not index.providers:
        return None

    lower = cleaned.lower()
    full_keys = _candidate_keys(lower)
    has_namespace = "/" in lower
    prefix, bare = lower.split("/", 1) if has_namespace else ("", lower)
    bare_keys = _candidate_keys(bare) if has_namespace else ()
    all_keys = (*full_keys, *(k for k in bare_keys if k not in full_keys))

    binding_lower = (binding or "").strip().lower().replace("-", "_")
    binding_pubs = _publishers_for_binding(index, binding_lower, base_url)
    if binding_pubs:
        hit = _search_publishers(index, binding_pubs, all_keys)
        if hit is not None:
            return hit

    if has_namespace:
        vendor_pubs = VENDOR_PREFIX_TO_PUBLISHERS.get(prefix, ())
        if vendor_pubs:
            hit = _search_publishers(index, vendor_pubs, (*bare_keys, *full_keys))
            if hit is not None:
                return hit

    allow_global_first_party = (
        not binding_lower
        or binding_lower in GATEWAY_BINDINGS
        or binding_lower in {"custom", "custom_anthropic"}
    )
    if allow_global_first_party:
        hit = _search_publishers(index, FIRST_PARTY_PUBLISHERS, all_keys)
        if hit is not None:
            return hit

    return None


def lookup_catalog_context_window(
    model_id: str | None,
    *,
    binding: str | None = None,
    base_url: str | None = None,
) -> int | None:
    """Resolve published total context capacity for *model_id*, or ``None`` if ambiguous."""
    rec = lookup_catalog_model(model_id, binding=binding, base_url=base_url)
    if rec is not None and rec.context_window is not None:
        return rec.context_window

    cleaned = _normalize_model_id(model_id or "")
    if not cleaned:
        return None
    binding_lower = (binding or "").strip().lower().replace("-", "_")
    if binding_lower and binding_lower not in GATEWAY_BINDINGS:
        return None
    index = _get_index()
    if not index.providers:
        return None

    lower = cleaned.lower()
    # Unanimous cross-publisher consensus fallback when no first-party publisher
    # carries the ID directly (e.g., open-weight or regional models listed identically
    # across multiple gateways). Quantization tags are never stripped.
    for candidate in _candidate_keys(lower):
        matches = index.by_lower_id.get(candidate) or index.by_bare_id.get(candidate) or ()
        capacities = {m.context_window for m in matches if m.context_window is not None}
        if len(capacities) == 1:
            return next(iter(capacities))
    return None


def _family_dedupe_key(model_id: str, record: CatalogModelRecord | None) -> str:
    if record and record.family:
        return record.family.strip().lower()
    bare = _normalize_model_id(model_id).lower().rsplit("/", 1)[-1]
    bare = _DATED_SUFFIX_RE.sub("", bare)
    bare = bare.split(":", 1)[0]
    parts = [p for p in re.split(r"[-_.]", bare) if p]
    if len(parts) >= 2:
        return f"{parts[0]}-{parts[1]}"
    return bare


def _canonical_stem(model_id: str, record: CatalogModelRecord | None) -> str:
    if record and record.canonical_id:
        return _DATED_SUFFIX_RE.sub("", record.canonical_id.strip().lower())
    bare = _normalize_model_id(model_id).lower().rsplit("/", 1)[-1]
    bare = _DATED_SUFFIX_RE.sub("", bare.split(":", 1)[0])
    bare = _SPECIALIZED_VARIANT_RE.sub("", bare)
    return bare


def _vendor_group(model_id: str, record: CatalogModelRecord | None) -> str:
    lower = _normalize_model_id(model_id).lower()
    if "/" in lower:
        prefix = lower.split("/", 1)[0]
        pubs = VENDOR_PREFIX_TO_PUBLISHERS.get(prefix)
        return pubs[0] if pubs else prefix
    if record and record.canonical_id and "/" in record.canonical_id:
        return record.canonical_id.split("/", 1)[0].lower()
    return ""


def _is_native_to_binding(
    model_id: str,
    record: CatalogModelRecord | None,
    binding: str,
) -> bool:
    binding_lower = (binding or "").strip().lower().replace("-", "_")
    tokens = _BINDING_NATIVE_TOKENS.get(binding_lower)
    if not tokens:
        return True
    if record and record.canonical_id and "/" in record.canonical_id:
        cid_vendor = record.canonical_id.split("/", 1)[0].strip().lower()
        return any(cid_vendor == tok or cid_vendor.startswith(f"{tok}-") for tok in tokens)
    lower = _normalize_model_id(model_id).lower()
    if "/" in lower:
        id_vendor = lower.split("/", 1)[0]
        return any(id_vendor == tok or id_vendor.startswith(f"{tok}-") for tok in tokens)
    return any(lower == tok or lower.startswith((f"{tok}-", f"{tok}.", tok)) for tok in tokens)


def _rank_candidates(
    candidates: Sequence[tuple[str, CatalogModelRecord | None]],
    *,
    binding: str = "",
    limit: int = 3,
) -> list[str]:
    if limit <= 0 or not candidates:
        return []

    scored: list[tuple[tuple[Any, ...], str, CatalogModelRecord | None]] = []
    has_namespaced = False

    for idx, (model_id, rec) in enumerate(candidates):
        if _NON_CHAT_RE.search(model_id):
            continue
        if rec is not None:
            if rec.status == "deprecated":
                continue
            if "text" not in rec.outputs or "image" in rec.outputs or "video" in rec.outputs:
                continue
            if rec.tool_call is False:
                continue

        lower = _normalize_model_id(model_id).lower()
        if "/" in lower:
            has_namespaced = True
            prefix = lower.split("/", 1)[0]
            mainstream = 1 if prefix in _MAINSTREAM_VENDOR_PREFIXES else 0
        else:
            mainstream = 1

        has_rec = 1 if rec is not None else 0
        native_owner = 1 if _is_native_to_binding(model_id, rec, binding) else 0
        has_tools = 1 if (rec is not None and rec.tool_call is True) else 0
        not_specialized = 0 if _SPECIALIZED_VARIANT_RE.search(model_id) else 1
        reasonable_cost = (
            0
            if (rec is not None and rec.cost_output is not None and rec.cost_output > 100.0)
            else 1
        )
        is_preview = (
            rec is not None and (rec.experimental or rec.status in {"alpha", "beta"})
        ) or bool(_PREVIEW_RE.search(model_id))
        stable = 0 if is_preview else 1
        release_dt = rec.release_date if rec is not None else ""
        cost_tier = round(min((rec.cost_output or 0.0) if rec is not None else 0.0, 100.0), 4)

        score = (
            has_rec,
            native_owner,
            mainstream,
            has_tools,
            not_specialized,
            reasonable_cost,
            stable,
            release_dt,
            cost_tier,
            -idx,
        )
        scored.append((score, model_id, rec))

    if not scored:
        return []

    scored.sort(key=lambda item: item[0], reverse=True)

    selected: list[str] = []
    seen_ids: set[str] = set()
    seen_stems: set[str] = set()
    seen_families: set[str] = set()
    seen_vendors: set[str] = set()

    binding_lower = (binding or "").strip().lower().replace("-", "_")
    is_multi_vendor_gateway = (
        not binding_lower
        or binding_lower in GATEWAY_BINDINGS
        or binding_lower not in _BINDING_NATIVE_TOKENS
    )

    native_pool = [item for item in scored if _is_native_to_binding(item[1], item[2], binding)]
    fallback_pool = [
        item for item in scored if not _is_native_to_binding(item[1], item[2], binding)
    ]

    for pool in (native_pool, fallback_pool):
        if not pool or len(selected) >= limit:
            continue

        # Pass 1a (multi-vendor gateways only): pick at most one flagship per distinct
        # vendor first so aggregators surface diverse top ecosystems (e.g. DeepSeek + GLM + Qwen).
        if has_namespaced and is_multi_vendor_gateway:
            for _, model_id, rec in pool:
                if len(selected) >= limit:
                    break
                if _SPECIALIZED_VARIANT_RE.search(model_id):
                    continue
                vendor = _vendor_group(model_id, rec)
                if not vendor or vendor in seen_vendors:
                    continue
                family = _family_dedupe_key(model_id, rec)
                stem = _canonical_stem(model_id, rec)
                if family in seen_families or stem in seen_stems:
                    continue
                selected.append(model_id)
                seen_ids.add(model_id)
                seen_stems.add(stem)
                seen_families.add(family)
                seen_vendors.add(vendor)

        # Pass 1b: fill up to `limit` across distinct model families.
        for _, model_id, rec in pool:
            if len(selected) >= limit:
                break
            if model_id in seen_ids:
                continue
            family = _family_dedupe_key(model_id, rec)
            stem = _canonical_stem(model_id, rec)
            if family in seen_families or stem in seen_stems:
                continue
            selected.append(model_id)
            seen_ids.add(model_id)
            seen_stems.add(stem)
            seen_families.add(family)

        # Pass 2: if a single-family vendor (e.g. MiniMax `minimax-m` or xAI `grok`)
        # has fewer than `limit` distinct family tags, fill remaining slots with
        # distinct canonical releases (excluding dated/specialized duplicates).
        if len(selected) < limit:
            for _, model_id, rec in pool:
                if len(selected) >= limit:
                    break
                if model_id in seen_ids:
                    continue
                if _SPECIALIZED_VARIANT_RE.search(model_id):
                    continue
                stem = _canonical_stem(model_id, rec)
                if stem in seen_stems:
                    continue
                selected.append(model_id)
                seen_ids.add(model_id)
                seen_stems.add(stem)

    return selected


def recommend_model_ids(
    discovered_models: Sequence[Mapping[str, Any] | str],
    *,
    binding: str = "",
    base_url: str = "",
    limit: int = 3,
) -> list[str]:
    """Rank a live discovered model list and return up to *limit* recommended chat IDs.

    Returns ``[]`` when no candidate matches ``models.dev``, preserving clean
    behavior on local or synthetic model listings.
    """
    candidates: list[tuple[str, CatalogModelRecord | None]] = []
    matched_any = False

    for row in discovered_models:
        if isinstance(row, str):
            model_id = row.strip()
            services = None
        elif isinstance(row, Mapping):
            model_id = str(row.get("id") or "").strip()
            services = row.get("services")
        else:
            continue
        if not model_id:
            continue
        if isinstance(services, list) and "llm" not in services:
            continue

        rec = lookup_catalog_model(model_id, binding=binding, base_url=base_url)
        if rec is not None:
            matched_any = True
        candidates.append((model_id, rec))

    if not matched_any:
        return []

    return _rank_candidates(candidates, binding=binding, limit=limit)


def recommended_models_for_binding(binding: str, *, limit: int = 3) -> list[str]:
    """Return pre-probe Top-*limit* recommended chat models for a known provider binding."""
    binding_lower = (binding or "").strip().lower().replace("-", "_")
    if not binding_lower or binding_lower in {
        "custom",
        "custom_anthropic",
        "openai_codex",
        "github_copilot",
        "codebuddy",
        "claude_code",
        "ollama",
        "lm_studio",
        "vllm",
        "llama_cpp",
        "litellm",
        "lemonade",
        "ovms",
    }:
        return []

    index = _get_index()
    publishers = _publishers_for_binding(index, binding_lower)
    if not publishers:
        return []

    # Use the primary publisher mapped for this binding so CN/Global duplicate
    # catalogs do not mix incompatible model ID spellings.
    primary_records = index.provider_ordered_models.get(publishers[0], ())
    if not primary_records:
        return []

    candidates = [(rec.model_id, rec) for rec in primary_records]
    return _rank_candidates(candidates, binding=binding_lower, limit=limit)


__all__ = [
    "BUNDLED_SNAPSHOT_PATH",
    "CatalogModelRecord",
    "DEFAULT_MODELS_DEV_URL",
    "ModelsDevRefreshError",
    "distill_models_dev_payload",
    "encode_snapshot_gzip",
    "get_models_dev_catalog_status",
    "lookup_catalog_context_window",
    "lookup_catalog_model",
    "recommend_model_ids",
    "recommended_models_for_binding",
    "refresh_models_dev_catalog",
    "reset_models_dev_catalog",
]
