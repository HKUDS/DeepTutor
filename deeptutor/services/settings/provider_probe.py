"""Read-only provider connectivity and model discovery, without a model invocation."""

from __future__ import annotations

import asyncio
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import aiohttp
import requests

from deeptutor.services.llm.cloud_provider import _auth_binding, _get_aiohttp_connector
from deeptutor.services.llm.minimax_models import prioritize_model_names
from deeptutor.services.llm.utils import build_auth_headers, collect_model_names


def model_services(item: dict) -> list[str]:
    """Classify explicit metadata, never a model name or a vision input alone.

    Sources: OpenRouter /models architecture; Aliyun /api/v1/models capabilities.
    This describes model types, not protocol compatibility or account access.
    """
    detected = set()

    def values(value):
        return value if isinstance(value, list) else []

    architecture = item.get("architecture")
    architecture = architecture if isinstance(architecture, dict) else {}
    metadata = item.get("inference_metadata")
    metadata = metadata if isinstance(metadata, dict) else {}
    outputs = {
        str(value).lower()
        for value in [
            *values(architecture.get("output_modalities")),
            *values(item.get("output_modalities")),
            *values(metadata.get("response_modality")),
        ]
    }
    methods = values(
        item.get("supportedGenerationMethods", item.get("supported_generation_methods"))
    )
    kinds = set(str(value) for value in values(item.get("capabilities")))
    if any(
        isinstance(method, str)
        and method in {"generateContent", "generateMessage", "chat", "completion"}
        for method in methods
    ) or kinds & {"TG", "Reasoning"}:
        detected.add("llm")
    if (
        any(
            isinstance(method, str)
            and method in {"embedContent", "batchEmbedContents", "embedText", "embedding"}
            for method in methods
        )
        or item.get("type") == "embedding"
        or "embeddings" in outputs
        or kinds & {"ME", "TR"}
    ):
        detected.add("embedding")
    if "text" in outputs and "embedding" not in detected and not kinds & {"ASR", "Realtime-ASR"}:
        detected.add("llm")
    if "audio" in outputs or kinds & {"TTS", "Realtime-Text-to-Speech"}:
        detected.add("tts")
    # Audio understanding does not establish a transcription endpoint.
    if kinds & {"ASR", "Realtime-ASR"} or item.get("type") in ("transcription", "speech-to-text"):
        detected.add("stt")
    if "image" in outputs or "IG" in kinds:
        detected.add("imagegen")
    if "video" in outputs or "VG" in kinds:
        detected.add("videogen")
    return sorted(detected)


def detect_capabilities(items: list) -> list[dict]:
    detected = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        services = model_services(item)
        detected.update(services)
        if {"tts", "stt"} & set(services):
            detected.add("voice")
        if {"imagegen", "videogen"} & set(services):
            detected.add("generation")
    return [{"category": category, "evidence": "metadata"} for category in sorted(detected)]


def discovery_request(binding: str, base_url: str, api_version: str = "") -> tuple[str, dict]:
    """Use vendor metadata on the configured host only; never infer another region."""
    parsed = urlsplit(base_url)
    path = parsed.path.rstrip("/")
    params: dict[str, str | int] = (
        {"api-version": api_version} if api_version and binding in {"azure", "azure_openai"} else {}
    )
    if binding == "ollama":
        path = path.removesuffix("/v1") + "/api/tags"
    elif binding == "dashscope" and (parsed.hostname or "").endswith(".aliyuncs.com"):
        # The official native catalog includes capability metadata and pagination.
        path = path.replace("/compatible-mode/v1", "/api/v1")
        if "/services/" in path:
            path = path.split("/services/", 1)[0]
        path += "/models"
        params = {"page_no": 1, "page_size": 100}
    else:
        path += "/models"
        if binding == "openrouter":
            params["output_modalities"] = "all"
    return urlunsplit(parsed._replace(path=path, query="", fragment="")), params


def test_search_access(
    binding: str,
    base_url: str,
    api_key: str | None,
    *,
    proxy: str = "",
    max_results: int = 1,
    require_results: bool = True,
    query: str = "DeepTutor configuration health check",
):
    """Test exactly one search adapter, never a fallback or live credentials."""
    from deeptutor.services.config.provider_runtime import (
        search_missing_credential,
        search_provider_spec,
    )
    from deeptutor.services.search.providers import get_provider

    spec = search_provider_spec(binding)
    if not spec or binding == "none":
        raise ValueError("Choose a supported search provider.")
    missing = search_missing_credential(binding, api_key or "", base_url)
    if missing:
        raise ValueError(f"Search provider requires {missing}.")
    kwargs = {"api_key": api_key or "", "base_url": base_url, "max_results": max_results}
    if proxy:
        kwargs["proxy"] = proxy
    response = get_provider(binding, **kwargs).search(query, **kwargs)
    if require_results and not (response.answer or response.search_results):
        raise ValueError("Search provider returned no answer or results.")
    return response


async def probe_search_provider(
    binding: str, base_url: str, api_key: str | None, *, proxy: str = ""
) -> dict:
    from deeptutor.services.config.provider_runtime import search_missing_credential
    from deeptutor.services.search.providers.searxng import SearxngResponseError

    missing = search_missing_credential(binding, api_key or "", base_url)
    if missing:
        return {"status": "invalid_url" if missing == "base_url" else "auth_error", "models": []}
    try:
        response = await asyncio.wait_for(
            asyncio.to_thread(
                test_search_access, binding, base_url, api_key, proxy=proxy, require_results=False
            ),
            timeout=25,
        )
        result = {
            "status": "connected",
            "models": [],
            "capabilities": [{"category": "search", "evidence": "metadata"}],
        }
        if not (response.answer or response.search_results):
            result["warning"] = "empty_results"
        return result
    except (TimeoutError, requests.Timeout):
        return {"status": "timeout", "models": []}
    except requests.ConnectionError:
        return {"status": "unreachable", "models": []}
    except (requests.exceptions.InvalidURL, requests.exceptions.InvalidSchema):
        return {"status": "invalid_url", "models": []}
    except SearxngResponseError:
        return {"status": "invalid_response", "models": []}
    except requests.HTTPError as exc:
        status = exc.response.status_code if exc.response is not None else None
        category = (
            "json_forbidden"
            if binding == "searxng" and status == 403
            else "auth_error"
            if status in {401, 403}
            else "rate_limited"
            if status == 429
            else "http_error"
        )
        return {"status": category, "models": [], "http_status": status}
    except Exception:
        # No upstream exception text: it may contain the submitted key.
        return {"status": "http_error", "models": []}


_INFERENCE_PATH_SUFFIXES = (
    "/embeddings",
    "/audio/speech",
    "/audio/transcriptions",
    "/images/generations",
    "/videos/generations",
    "/chat/completions",
    "/responses",
    "/messages",
    "/api/embed",
    "/api/embeddings",
)


def _is_valid_http_url(url: str) -> bool:
    try:
        parsed = urlsplit(url)
        valid = bool(parsed.scheme in {"http", "https"} and parsed.hostname and not parsed.username)
        # Accessing .port validates malformed/non-numeric ports as well.
        parsed.port
    except ValueError:
        return False
    return valid


async def _verify_codebuddy_http_credentials(
    accounts_url: str,
    headers: dict[str, str],
) -> dict | None:
    """Verify CodeBuddy credentials via read-only GET /v2/accounts.

    Returns ``None`` when the cloud confirms valid credentials, or a structured
    failure probe result dict otherwise. Never falls back to cached local labels
    or performs inference calls.
    """
    async with aiohttp.ClientSession(
        timeout=aiohttp.ClientTimeout(total=20),
        connector=_get_aiohttp_connector(),
        trust_env=True,
    ) as session:
        async with session.get(accounts_url, headers=headers, allow_redirects=False) as response:
            if response.status in {401, 403}:
                return {
                    "status": "auth_error",
                    "models": [],
                    "http_status": response.status,
                }
            if response.status in {404, 405, 501}:
                return {
                    "status": "unavailable",
                    "models": [],
                    "http_status": response.status,
                }
            if response.status == 429:
                return {"status": "rate_limited", "models": [], "http_status": 429}
            if response.status != 200:
                return {
                    "status": "http_error",
                    "models": [],
                    "http_status": response.status,
                }
            try:
                payload = await response.json()
            except (ValueError, aiohttp.ContentTypeError):
                return {"status": "unavailable", "models": []}
            if not isinstance(payload, dict):
                return {"status": "unavailable", "models": []}
            code = payload.get("code")
            error = payload.get("error")
            if (
                payload.get("success") is False
                or error
                or (code is not None and str(code) not in {"", "0"})
            ):
                error_code = str(error.get("code") or "") if isinstance(error, dict) else ""
                if str(code) in {"401", "403"} or error_code in {"401", "403"}:
                    return {"status": "auth_error", "models": []}
                return {"status": "unavailable", "models": []}
            data = payload.get("data")
            if not isinstance(data, dict) or not isinstance(data.get("accounts"), list):
                return {"status": "unavailable", "models": []}
            return None


async def _probe_codebuddy_provider(
    base_url: str = "",
    api_key: str | None = None,
    extra_headers: dict[str, str] | None = None,
) -> dict:
    """Verify CodeBuddy credentials and discover models without inference calls."""
    import os

    import httpx

    from deeptutor.services.codebuddy_auth import get_codebuddy_auth_service
    from deeptutor.services.codebuddy_credentials import (
        API_PATH_PREFIX,
        CodeBuddyAuthUnavailable,
        load_credentials,
        refresh_credentials,
        resolve_api_base,
    )
    from deeptutor.services.llm.provider_core.codebuddy_http_provider import normalize_api_key
    from deeptutor.services.llm.provider_core.codebuddy_models import (
        fetch_codebuddy_models_with_source,
    )

    raw_base = base_url.strip().rstrip("/")
    accounts_root = ""
    if raw_base:
        if not _is_valid_http_url(raw_base):
            return {"status": "invalid_url", "models": []}
        for suffix in _INFERENCE_PATH_SUFFIXES:
            if raw_base.endswith(suffix):
                raw_base = raw_base.removesuffix(suffix)
                break
        accounts_root = raw_base.removesuffix(API_PATH_PREFIX)

    key = normalize_api_key(api_key) or normalize_api_key(os.environ.get("CODEBUDDY_API_KEY"))
    credentials = None if key else load_credentials()

    try:
        async with asyncio.timeout(30):
            if not key and credentials is None:
                auth_status = await get_codebuddy_auth_service().status()
                if auth_status.get("connection") != "connected":
                    if auth_status.get("error_code") == "login_timeout":
                        return {"status": "timeout", "models": []}
                    return {
                        "status": "auth_error",
                        "models": [],
                        "warning": "login_required",
                    }
            else:
                if credentials is not None and credentials.is_expired():
                    try:
                        credentials = await refresh_credentials(credentials)
                    except CodeBuddyAuthUnavailable:
                        return {"status": "auth_error", "models": []}
                if not accounts_root:
                    api_base = (
                        credentials.api_base if credentials is not None else resolve_api_base("")
                    )
                    accounts_root = api_base.rstrip("/").removesuffix(API_PATH_PREFIX)
                    if not _is_valid_http_url(accounts_root):
                        return {"status": "invalid_url", "models": []}
                headers: dict[str, str] = {}
                if key:
                    headers["Authorization"] = f"Bearer {key}"
                    headers["X-API-Key"] = key
                elif credentials is not None:
                    headers["Authorization"] = f"Bearer {credentials.access_token}"
                    if credentials.user_id:
                        headers["X-User-Id"] = credentials.user_id
                headers.update(extra_headers or {})
                failure = await _verify_codebuddy_http_credentials(
                    f"{accounts_root}{API_PATH_PREFIX}/accounts", headers
                )
                if failure is not None:
                    return failure

            model_ids, source = await fetch_codebuddy_models_with_source(
                key, probe_availability=False
            )
    except (asyncio.TimeoutError, TimeoutError, httpx.TimeoutException):
        return {"status": "timeout", "models": []}
    except (aiohttp.ClientError, httpx.HTTPError, ValueError, OSError):
        return {"status": "unreachable", "models": []}
    except Exception:  # noqa: BLE001 — structured error, never leak credentials
        return {"status": "unreachable", "models": []}

    models = [
        {"id": model_id, "services": ["llm"]}
        for model_id in dict.fromkeys(model_ids)
        if isinstance(model_id, str) and model_id.strip()
    ]
    result: dict[str, Any] = {
        "status": "connected",
        "models": models,
        "capabilities": [{"category": "llm", "evidence": "metadata"}],
        "source": source,
    }
    if source == "cache":
        result["warning"] = "cached_catalog"
    elif source == "fallback":
        result["warning"] = "fallback_catalog"
    return result


async def probe_provider(
    binding: str,
    base_url: str,
    api_key: str | None = None,
    api_format: str = "auto",
    extra_headers: dict[str, str] | None = None,
    api_version: str = "",
) -> dict:
    """A successful, recognized listing verifies access to that endpoint only.

    Unsupported discovery never implies valid credentials. Errors are intentionally
    structured: upstream bodies/exception strings can contain credentials or URLs.
    No configuration writes or billable inference calls are made here.
    """
    from deeptutor.services.provider_registry import canonical_provider_name

    if binding == "volcengine_speech":
        return {"status": "unavailable", "models": []}
    if canonical_provider_name(binding) == "codebuddy":
        return await _probe_codebuddy_provider(base_url, api_key, extra_headers)
    base_url = base_url.strip().rstrip("/")
    if not _is_valid_http_url(base_url):
        return {"status": "invalid_url", "models": []}
    # Other services store the full inference endpoint. Discovery lives beside it.
    for suffix in _INFERENCE_PATH_SUFFIXES:
        if base_url.endswith(suffix):
            base_url = base_url.removesuffix(suffix)
            break
    headers = build_auth_headers(api_key, _auth_binding(binding, api_format))
    headers.pop("Content-Type", None)
    headers.update(extra_headers or {})
    url, params = discovery_request(binding, base_url, api_version)
    try:
        async with (
            asyncio.timeout(30),
            aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=20),
                connector=_get_aiohttp_connector(),
                trust_env=True,
            ) as session,
        ):
            all_items = []
            seen = set()
            warning = None
            for _page in range(30):
                async with session.get(
                    url, headers=headers, params=dict(params) or None, allow_redirects=False
                ) as response:
                    if response.status in {401, 403}:
                        return {
                            "status": "auth_error",
                            "models": [],
                            "http_status": response.status,
                        }
                    if response.status in {404, 405, 501}:
                        return {
                            "status": "unavailable",
                            "models": [],
                            "http_status": response.status,
                        }
                    if response.status == 429:
                        return {"status": "rate_limited", "models": [], "http_status": 429}
                    if response.status != 200:
                        return {
                            "status": "http_error",
                            "models": [],
                            "http_status": response.status,
                        }
                    try:
                        payload = await response.json()
                    except (ValueError, aiohttp.ContentTypeError):
                        return {"status": "unavailable", "models": []}
                    output = payload.get("output") if isinstance(payload, dict) else None
                    native = isinstance(output, dict) and isinstance(output.get("models"), list)
                    items = (
                        output["models"]
                        if native
                        else (
                            payload
                            if isinstance(payload, list)
                            else payload.get("data", payload.get("models"))
                            if isinstance(payload, dict)
                            else None
                        )
                    )
                    if not isinstance(items, list) or (
                        isinstance(payload, dict) and payload.get("success") is False
                    ):
                        return {"status": "unavailable", "models": []}
                    normalized = [
                        {**item, "id": item.get("id") or item.get("model")}
                        if isinstance(item, dict)
                        else item
                        for item in items
                    ]
                    names = list(dict.fromkeys(collect_model_names(normalized)))
                    if items and not names:
                        return {"status": "unavailable", "models": []}
                    if items and all(name in seen for name in names):
                        warning = "partial_models"
                        break
                    all_items.extend(normalized)
                    seen.update(names)
                    if native:
                        total = output.get("total")
                        if not isinstance(total, (int, float)) or len(seen) >= total or not items:
                            break
                        params["page_no"] = (
                            int(output.get("page_no") or params.get("page_no", 1)) + 1
                        )
                    elif isinstance(payload, dict) and payload.get("has_more"):
                        cursor = payload.get("last_id")
                        if (
                            not isinstance(cursor, str)
                            or not cursor
                            or params.get("after_id") == cursor
                        ):
                            warning = "partial_models"
                            break
                        params["after_id"] = cursor
                    else:
                        break
            else:
                warning = "partial_models"
            models = {}
            for item in all_items:
                names = collect_model_names([item])
                for name in names:
                    entry: dict[str, Any] = {"id": name}
                    kinds = model_services(item) if isinstance(item, dict) else []
                    if kinds:
                        entry["services"] = kinds
                    models[name] = entry
            result = {
                "status": "connected",
                "models": [models[name] for name in prioritize_model_names(list(models), binding)],
            }
            capabilities = detect_capabilities(all_items)
            if capabilities:
                result["capabilities"] = capabilities
            if warning:
                result["warning"] = warning
            return result
    except (asyncio.TimeoutError, TimeoutError):
        return {"status": "timeout", "models": []}
    except (aiohttp.ClientError, ValueError, OSError):
        return {"status": "unreachable", "models": []}
