"""Read-only provider connectivity and model discovery, without a model invocation."""

from __future__ import annotations

import asyncio
from typing import Any
from urllib.parse import urlsplit

import aiohttp
import requests

from deeptutor.services.config.context_window_detection import metadata_context_window
from deeptutor.services.llm.cloud_provider import _get_aiohttp_connector
from deeptutor.services.llm.minimax_models import prioritize_model_names
from deeptutor.services.llm.model_listing import (
    describe_ollama_models,
    plan_listing,
    read_listing,
)
from deeptutor.services.provider_registry import find_by_name
from deeptutor.services.settings.model_kinds import classify, read_statement


def model_services(item: dict) -> list[str]:
    """Classify explicit metadata, never a model name or a vision input alone.

    This describes model types, not protocol compatibility or account access.
    """
    said = read_statement(item)
    return sorted(said.kinds or said.possible[:1])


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

            model_ids, source = await fetch_codebuddy_models_with_source(key, ask=False)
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


async def _account_models(binding: str, api_key: str | None) -> list[str] | None:
    """Models of an account that signs in by itself, ``None`` when it did not confirm them."""
    if binding == "openai_codex":
        from deeptutor.services.codex_auth.service import get_codex_oauth_service

        return get_codex_oauth_service().signed_in_models()
    if binding == "claude_code":
        from deeptutor.services.llm.provider_core.claude_code_provider import (
            fetch_claude_code_catalog_with_source,
        )

        catalog, source = await fetch_claude_code_catalog_with_source()
        return None if source == "fallback" else [row["id"] for row in catalog]
    from deeptutor.services.llm.factory import fetch_models

    return await fetch_models(binding, "", api_key)


async def _probe_account(binding: str, api_key: str | None) -> dict:
    """These have no key-and-address endpoint to probe; their own login is the check."""
    try:
        names = await asyncio.wait_for(_account_models(binding, api_key), timeout=30)
    except TimeoutError:
        return {"status": "timeout", "models": []}
    except Exception:
        # No upstream text: an OAuth error can carry credential-bearing URLs.
        return {"status": "auth_error", "models": []}
    if names is None:
        return {"status": "unavailable", "models": []}
    return {
        "status": "connected",
        "models": [{"id": name, "services": ["llm"]} for name in dict.fromkeys(names)],
        "capabilities": [{"category": "llm", "evidence": "metadata"}],
    }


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
    if binding in {"volcengine_speech", "edge"}:
        return {"status": "unavailable", "models": []}
    spec = find_by_name(binding)
    if spec and spec.name == "codebuddy":
        return await _probe_codebuddy_provider(base_url, api_key, extra_headers)
    if spec and spec.is_oauth:
        return await _probe_account(spec.name, api_key)
    base_url = base_url.strip().rstrip("/")
    if not _is_valid_http_url(base_url):
        return {"status": "invalid_url", "models": []}
    # Other services store the full inference endpoint. Discovery lives beside it.
    for suffix in _INFERENCE_PATH_SUFFIXES:
        if base_url.endswith(suffix):
            base_url = base_url.removesuffix(suffix)
            break
    listing = plan_listing(binding, base_url, api_format=api_format, api_version=api_version)
    async with aiohttp.ClientSession(
        timeout=aiohttp.ClientTimeout(total=20),
        connector=_get_aiohttp_connector(),
        trust_env=True,
    ) as session:
        found = await read_listing(session, listing, api_key, extra_headers)
        if found.status != "connected":
            result: dict[str, Any] = {"status": found.status, "models": []}
            if found.http_status is not None:
                result["http_status"] = found.http_status
            return result
        if binding == "ollama":
            unknown = [row["id"] for row in found.rows if not classify(row["id"], row)]
            abilities = await describe_ollama_models(session, listing.url, api_key, unknown)
            for row in found.rows:
                if known := abilities.get(row["id"]):
                    row["type"] = known
    models = _classified_models(found.rows)
    result = {
        "status": "connected",
        "models": [models[name] for name in prioritize_model_names(list(models), binding)],
    }
    if capabilities := detect_capabilities(found.rows):
        result["capabilities"] = capabilities
    if found.partial:
        result["warning"] = "partial_models"
    return result


def _classified_models(rows: list[dict]) -> dict[str, dict[str, Any]]:
    """One entry per ID. A catalog can list a model once for each thing it does."""
    models: dict[str, dict[str, Any]] = {}
    windows: dict[str, set[int]] = {}
    for row in rows:
        entry = models.setdefault(row["id"], {"id": row["id"]})
        if placed := classify(row["id"], row):
            services, source = placed
            if source == "metadata":
                # The vendor's word replaces a guess, and adds to its own word.
                own = entry.get("services", []) if "services_source" not in entry else []
                entry["services"] = sorted({*own, *services})
                entry.pop("services_source", None)
            elif "services" not in entry:
                # Marked, so the page can tell a guess from the vendor's word.
                entry["services"], entry["services_source"] = services, source
        window = metadata_context_window(row)
        if window is not None:
            windows.setdefault(row["id"], set()).add(window)
    for name, capacities in windows.items():
        # Never pick an arbitrary capacity from conflicting rows with the same ID.
        if len(capacities) == 1:
            models[name]["context_window"] = next(iter(capacities))
    return models
