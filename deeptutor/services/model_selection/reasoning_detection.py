"""Read explicit model reasoning metadata without generation probes or settings writes."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
import json
from typing import Any
from urllib.parse import quote, urlsplit

import aiohttp

from deeptutor.core.reasoning_efforts import VALID_REASONING_EFFORTS
from deeptutor.services.keypool import primary_api_key
from deeptutor.services.llm.config import LLMConfig
from deeptutor.services.llm.openai_http_client import disable_ssl_verify_enabled
from deeptutor.services.llm.reasoning_params import (
    build_openai_compatible_reasoning_kwargs,
    conversation_levels,
    resolve_reasoning_control,
)
from deeptutor.services.llm.thinking_levels import vendor_levels
from deeptutor.services.llm.utils import build_auth_headers, sanitize_url
from deeptutor.services.provider_registry import (
    ANTHROPIC_EFFORT_BASED_FAMILIES,
    effective_backend,
    find_by_name,
)


@dataclass(frozen=True)
class ReasoningDetection:
    levels: list[str] | None
    source: str
    detected_at: str
    selectable_levels: list[str] | None = None
    recommended_levels: list[str] | None = None


def _levels(value: Any) -> list[str] | None:
    if not isinstance(value, list) or len(value) > 64:
        return None
    values = [item.get("effort") if isinstance(item, Mapping) else item for item in value]
    if any(not isinstance(item, str) or not item.strip() or len(item) > 128 for item in values):
        return None
    values = [
        item.strip().lower() if item.strip().lower() in VALID_REASONING_EFFORTS else item.strip()
        for item in values
    ]
    return [level for level in VALID_REASONING_EFFORTS if level in values] + [
        level for level in dict.fromkeys(values) if level not in VALID_REASONING_EFFORTS
    ]


def _record_levels(record: Mapping[str, Any]) -> list[str] | None:
    declarations = []
    # Gateways may attach explicit model metadata to model_info instead of
    # the top-level model record. A parameter name alone is not a level list.
    containers = [record]
    model_info = record.get("model_info")
    if isinstance(model_info, Mapping):
        containers.append(model_info)
    for container in containers:
        for key in ("supported_reasoning_efforts", "supported_reasoning_levels"):
            if key in container:
                declarations.append(_levels(container[key]))
        capabilities = container.get("capabilities")
        for reasoning in (
            container.get("reasoning"),
            capabilities.get("reasoning") if isinstance(capabilities, Mapping) else None,
        ):
            if isinstance(reasoning, Mapping) and "supported_efforts" in reasoning:
                declarations.append(_levels(reasoning["supported_efforts"]))
        effort = capabilities.get("effort") if isinstance(capabilities, Mapping) else None
        if isinstance(effort, Mapping):
            if effort.get("supported") is False:
                thinking = capabilities.get("thinking")
                if isinstance(thinking, Mapping) and thinking.get("supported") is False:
                    declarations.append([])
            elif effort.get("supported") is True:
                declared = _levels(
                    [
                        level
                        for level, support in effort.items()
                        if isinstance(support, Mapping) and support.get("supported") is True
                    ]
                )
                if declared:
                    declarations.append(declared)
    if not declarations:
        return None
    return _consistent_levels(declarations)


def _consistent_levels(declarations: list[list[str] | None]) -> list[str]:
    first = declarations[0]
    if first is None or any(value is None or set(value) != set(first) for value in declarations):
        raise ValueError("Invalid or conflicting reasoning levels")
    return first


def extract_reasoning_levels(
    payload: Any, model: str, *, resolved_model: bool = False
) -> list[str] | None:
    try:
        return _lookup_levels(payload, model, resolved_model=resolved_model)
    except ValueError:
        return None


def _lookup_levels(payload: Any, model: str, *, resolved_model: bool = False) -> list[str] | None:
    """Match list entries exactly; a native single-model endpoint may resolve an alias."""
    if not isinstance(payload, Mapping):
        return None
    records = payload.get("data", payload.get("models", payload))
    if isinstance(records, Mapping):
        if resolved_model and isinstance(records.get("id"), str) and records["id"]:
            return _record_levels(records)
        records = [records]
    if not isinstance(records, list):
        raise ValueError("Invalid model list")
    matches = [
        item
        for item in records
        if isinstance(item, Mapping) and item.get("id", item.get("slug")) == model
    ]
    if not matches:
        return None
    results = [_record_levels(item) for item in matches]
    if all(result is None for result in results):
        return None
    return _consistent_levels(results)


async def _read_metadata(session: Any, url: str, headers: dict[str, str]) -> tuple[int, Any]:
    # Only read the configured connection's fixed model endpoint. Never follow
    # redirects or let a provider response choose the next URL.
    async with session.get(url, headers=headers, allow_redirects=False) as response:
        if response.status != 200:
            return response.status, None
        raw = bytearray()
        async for chunk in response.content.iter_chunked(65536):
            raw.extend(chunk)
            if len(raw) > 2_000_000:
                return response.status, None
        return response.status, json.loads(raw)


def compatible_reasoning_levels(config: LLMConfig, levels: list[str] | None) -> list[str] | None:
    if not levels:
        return levels
    spec = find_by_name(config.binding)
    # The provider adapters remap unsupported levels. Offer only exact choices.
    limits = conversation_levels(
        config.binding,
        config.model,
        responses=config.api_format == "openai_responses" or config.wire_api == "responses",
    )
    if limits == ("none", "high") and "adaptive" in levels:
        # MiniMax M3 uses adaptive for the composer's High toggle.
        return [level for level in limits if level == "high" or level in levels]
    if limits is not None:
        return [level for level in levels if level in limits]
    if effective_backend(spec, config.api_format) == "anthropic":
        return [level for level in levels if level in {"low", "medium", "high", "xhigh", "max"}]
    # Do not offer several distinct labels for a transport's one binary switch.
    selectable = []
    for level in levels:
        if level not in VALID_REASONING_EFFORTS:
            continue
        mapped = build_openai_compatible_reasoning_kwargs(
            spec=spec, binding=config.binding, model=config.model, reasoning_effort=level
        )
        if mapped and mapped.get("reasoning_effort", level) == level:
            selectable.append(level)
    return selectable


def _recommended_levels(config: LLMConfig, model: Mapping[str, Any]) -> list[str] | None:
    """Use built-in template defaults only as an unverified recommendation."""
    spec = find_by_name(config.binding)
    if (
        spec is None
        or spec.is_oauth
        or spec.is_gateway
        or spec.name in {"custom", "custom_anthropic"}
    ):
        return None
    capabilities = model.get("capabilities")
    declared = capabilities.get("reasoning") if isinstance(capabilities, Mapping) else None
    control = resolve_reasoning_control(spec.name, config.model, declared_reasoning=declared)
    if control["mode"] == "levels":
        levels = control["levels"]
    elif control["mode"] == "toggle":
        levels = [control["off_value"], control["on_value"]]
    else:
        return None
    if config.api_format == "openai_responses" or config.wire_api == "responses":
        levels = compatible_reasoning_levels(config, levels) or []
    return levels or None


async def detect_reasoning_levels(
    config: LLMConfig, model: Mapping[str, Any] | None = None
) -> ReasoningDetection:
    detected_at = datetime.now(timezone.utc).isoformat()
    model = model or {}

    def unknown() -> ReasoningDetection:
        return ReasoningDetection(
            None, "unknown", detected_at, recommended_levels=_recommended_levels(config, model)
        )

    if config.binding == "openai_codex":
        levels = _levels(model.get("codex_supported_reasoning_levels"))
        return ReasoningDetection(
            levels,
            "managed_catalog" if levels is not None else "unknown",
            detected_at,
            [level for level in levels if level in VALID_REASONING_EFFORTS]
            if levels is not None
            else None,
        )

    spec = find_by_name(config.binding)
    if spec and spec.is_oauth:
        return unknown()
    # Other native protocols need their own metadata reader; do not guess
    # endpoints or forward their credentials to an OpenAI-compatible route.
    backend = effective_backend(spec, config.api_format)
    if backend not in {"openai_compat", "anthropic"}:
        return unknown()
    base = sanitize_url(config.base_url or config.effective_url or "").rstrip("/")
    if not base:
        return unknown()
    # The standard OpenAI Models API exposes identity, not effort levels.
    if spec and spec.name == "openai" and urlsplit(base).hostname == "api.openai.com":
        return unknown()
    anthropic = backend == "anthropic"
    # Older/unknown Anthropic families use budget-based thinking. Their effort
    # metadata cannot describe the controls our adapter actually sends.
    native_minimax = (
        spec is not None
        and spec.name in {"minimax", "minimax_anthropic"}
        and vendor_levels(config.binding, config.model)
    )
    if (
        anthropic
        and not native_minimax
        and not any(family in config.model.lower() for family in ANTHROPIC_EFFORT_BASED_FAMILIES)
    ):
        return unknown()
    request_model = config.model
    if anthropic:
        # Match the SDK adapter: normalize /v1 once and strip only its known prefix.
        if base.endswith("/v1"):
            base = base[:-3]
        request_model = request_model.removeprefix("anthropic/")
        url = f"{base}/v1/models/{quote(request_model, safe='')}"
    else:
        url = f"{base}/models"
    headers = build_auth_headers(
        primary_api_key(config.api_key), "anthropic" if anthropic else config.binding
    )
    headers.update(config.extra_headers or {})
    connector = aiohttp.TCPConnector(ssl=False) if disable_ssl_verify_enabled() else None
    levels = None
    try:
        async with aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=12), connector=connector, trust_env=True
        ) as session:
            # A gateway may expose detailed metadata only for a selected model.
            # Use one shared time budget; do not retry auth, throttling, malformed
            # payloads or redirects, and do not send extra generation requests.
            async with asyncio.timeout(12):
                status, payload = await _read_metadata(session, url, headers)
                # Only missing metadata permits a detail lookup. A malformed or
                # contradictory declaration ends the probe as unknown.
                levels = _lookup_levels(payload, request_model, resolved_model=anthropic)
                if (
                    not anthropic
                    and levels is None
                    and request_model
                    and request_model not in {".", ".."}
                    and (
                        status in {404, 405}
                        or (
                            status == 200
                            and isinstance(payload, Mapping)
                            and any(key in payload for key in ("data", "models", "id", "slug"))
                        )
                    )
                ):
                    _, detail = await _read_metadata(
                        session, f"{url}/{quote(request_model, safe='')}", headers
                    )
                    levels = extract_reasoning_levels(detail, request_model)
    except (aiohttp.ClientError, TimeoutError, ValueError, RecursionError):
        pass
    if levels is None:
        return unknown()
    return ReasoningDetection(
        levels, "provider_metadata", detected_at, compatible_reasoning_levels(config, levels)
    )
