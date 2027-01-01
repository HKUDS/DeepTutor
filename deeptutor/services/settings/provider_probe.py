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
from deeptutor.services.llm.models_dev_catalog import recommend_model_ids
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
    # The connection test is a real search, so it is counted like any other.
    from deeptutor.services.llm.service_usage import ServiceMeasurement

    meter = ServiceMeasurement("web_search", provider=binding, spec=spec, base_url=base_url)
    try:
        response = get_provider(binding, **kwargs).search(query, **kwargs)
    except BaseException:
        meter.finish(status="failed")
        raise
    meter.finish(model=response.model)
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


async def _account_models(binding: str, api_key: str | None) -> list[str] | None:
    """Models of an account that signs in by itself, ``None`` when it did not confirm them.

    Only catalogs are read. CodeBuddy's availability check sends chat requests,
    so an earlier result of it is reused and a new one is never started here.
    """
    if binding == "openai_codex":
        from deeptutor.services.codex_auth.service import get_codex_oauth_service

        return get_codex_oauth_service().signed_in_models()
    if binding == "codebuddy":
        from deeptutor.services.llm.provider_core.codebuddy_models import (
            fetch_codebuddy_models_with_source,
        )

        names, source = await fetch_codebuddy_models_with_source(api_key, ask=False)
        return None if source == "fallback" else names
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
    if spec and spec.is_oauth:
        return await _probe_account(spec.name, api_key)
    base_url = base_url.strip().rstrip("/")
    try:
        parsed = urlsplit(base_url)
        valid = parsed.scheme in {"http", "https"} and parsed.hostname and not parsed.username
        # Accessing .port validates malformed/non-numeric ports as well.
        parsed.port
    except ValueError:
        valid = False
    if not valid:
        return {"status": "invalid_url", "models": []}
    # Other services store the full inference endpoint. Discovery lives beside it.
    for suffix in (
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
    ):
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
    ordered_models = [models[name] for name in prioritize_model_names(list(models), binding)]
    result = {
        "status": "connected",
        "models": ordered_models,
    }
    if recommended := recommend_model_ids(ordered_models, binding=binding, base_url=base_url):
        result["recommended_models"] = recommended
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
