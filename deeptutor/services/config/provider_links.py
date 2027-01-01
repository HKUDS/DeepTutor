"""Provider references layered over legacy profiles, preserving all model IDs.

A legacy profile remains a provider source. New connections and models refer to
sources by identity, never by vendor, URL, or masked credential equality.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

CREDENTIAL_FIELDS = ("api_key", "api_version", "extra_headers", "proxy", "app_id")
PROVIDER_FIELDS = (
    "name",
    "provider",
    "binding",
    "base_url",
    "api_format",
    "wire_api",
    "enabled",
    *CREDENTIAL_FIELDS,
    "discovery",
    "source_service",
    "service_overrides",
    "user_name",
)


def is_profile_provider_enabled(catalog: dict, profile: dict, model: dict | None = None) -> bool:
    """Return False when the effective provider for *model* (or *profile*) is disabled."""
    model_ref = model.get("provider_ref") if isinstance(model, dict) else None
    if isinstance(model_ref, dict) and (
        model_ref.get("connection_id") or (model_ref.get("service") and model_ref.get("profile_id"))
    ):
        try:
            source, _ = provider_source(catalog, model_ref)
        except ValueError:
            return True
        return source.get("enabled") is not False

    if profile.get("enabled") is False:
        return False
    ref = profile.get("provider_ref") or (
        {"connection_id": profile["connection_id"]} if profile.get("connection_id") else None
    )
    if isinstance(ref, dict):
        try:
            source, _ = provider_source(catalog, ref)
        except ValueError:
            return True
        if source.get("enabled") is False:
            return False
    return True


def is_profile_selectable(catalog: dict, service: str, profile: dict) -> bool:
    """Whether *profile* can currently be chosen for *service*.

    A disabled provider keeps its credentials and models so it can be turned
    back on, but it is never a selectable default while disabled.  A profile
    with at least one model whose effective provider is enabled stays selectable
    even when the profile's own default provider is disabled.
    """
    if profile.get("provider_only"):
        return False
    if service == "search":
        return is_profile_provider_enabled(catalog, profile)
    return any(
        is_profile_provider_enabled(catalog, profile, model)
        for model in profile.get("models", [])
        if isinstance(model, dict)
    )


def provider_source(catalog: dict, ref: dict) -> tuple[dict, str | None]:
    if ref.get("connection_id"):
        for source in catalog.get("connections", []):
            if source.get("id") == ref["connection_id"]:
                return source, source.get("source_service")
    elif ref.get("service") and ref.get("profile_id"):
        for source in catalog.get("services", {}).get(ref["service"], {}).get("profiles", []):
            if source.get("id") == ref["profile_id"] and not source.get("provider_ref"):
                return source, ref["service"]
    raise ValueError("This provider is no longer configured. Choose an existing provider.")


def provider_endpoint(
    url: str, source_service: str | None, service: str, binding: str = "custom"
) -> str:
    """Keep legacy endpoints exact for their original use; derive only new uses."""
    if service == source_service or {service, source_service} <= {"llm", "task"}:
        return url
    # Keep query/fragment (e.g. Azure's ?api-version=...) out of the path
    # suffix match and reattach it verbatim after deriving the new path.
    split_at = min(
        (index for index in (url.find("?"), url.find("#")) if index >= 0),
        default=len(url),
    )
    head, tail = url[:split_at], url[split_at:]
    base = head.rstrip("/")
    for suffix in (
        "/embeddings",
        "/api/embed",
        "/api/embeddings",
        "/v2/embed",
        "/audio/speech",
        "/audio/transcriptions",
        "/tts/unidirectional/sse",
        "/tts/unidirectional",
        "/auc/bigmodel/recognize/flash",
        "/images/generations",
        "/videos/generations",
        "/chat/completions",
        "/responses",
        "/messages",
    ):
        if base.endswith(suffix):
            base = base.removesuffix(suffix)
            break
    if service == "embedding" and base:
        from urllib.parse import urlsplit, urlunsplit

        parsed = urlsplit(base)
        if binding == "ollama":
            path = parsed.path.removesuffix("/v1").removesuffix("/api") + "/api/embed"
        elif binding == "cohere":
            path = (
                parsed.path.removesuffix("/v1").removesuffix("/v2").removesuffix("/embed")
                + "/v2/embed"
            )
        else:
            path = parsed.path + "/embeddings"
        return urlunsplit(parsed._replace(path=path)) + tail
    return base + tail


def _source_default_url(source: dict, service: str | None) -> str:
    """Recognize registry defaults before translating across native protocols."""
    from deeptutor.services.config.provider_runtime import (
        EMBEDDING_PROVIDERS,
        IMAGEGEN_PROVIDERS,
        STT_PROVIDERS,
        TTS_PROVIDERS,
        VIDEOGEN_PROVIDERS,
    )
    from deeptutor.services.provider_registry import (
        api_format_for_provider,
        api_format_from_legacy,
        find_by_name,
    )

    binding = source.get("binding") or source.get("provider") or ""
    if service in {"llm", "task"}:
        spec = find_by_name(binding)
        if spec:
            api_format = (
                api_format_for_provider(source["api_format"], spec)
                if source.get("api_format") is not None
                else api_format_from_legacy(spec, source.get("wire_api"))
            )
            return spec.default_api_base_for(api_format)
    else:
        tables: dict[str, Any] = {
            "embedding": EMBEDDING_PROVIDERS,
            "tts": TTS_PROVIDERS,
            "stt": STT_PROVIDERS,
            "imagegen": IMAGEGEN_PROVIDERS,
            "videogen": VIDEOGEN_PROVIDERS,
        }
        spec = tables.get(service, {}).get(binding)
    return getattr(spec, "default_api_base", "") or ""


def _is_vendor_chat_url(url: str, binding: str) -> bool:
    """Whether *url* is on the host *binding*'s chat API is served from."""
    from urllib.parse import urlsplit

    default = _source_default_url({"binding": binding}, "llm")
    return bool(default) and urlsplit(url).hostname == urlsplit(default).hostname


def _legacy_api_format(binding: str, wire_api: Any) -> str | None:
    """Keep the legacy format unless treating it as explicit would change it."""
    from deeptutor.services.provider_registry import (
        api_format_for_provider,
        api_format_from_legacy,
        canonical_provider_name,
        find_by_name,
    )

    spec = find_by_name(canonical_provider_name(binding))
    derived = api_format_from_legacy(spec, wire_api)
    # Fixed-format providers such as Azure clamp explicit choices to their
    # default. None keeps the key present and lets the runtime use wire_api
    # exactly as it would for a directly selected legacy profile.
    if api_format_for_provider(derived, spec) != derived:
        return None
    return derived


def resolve_profile_provider(
    catalog: dict, service: str, profile: dict, model: dict | None = None
) -> dict:
    profile_ref = profile.get("provider_ref")
    model_ref = (model or {}).get("provider_ref")
    ref = model_ref or profile_ref
    if not isinstance(ref, dict):
        overrides = profile.get("service_overrides")
        override = (
            overrides.get("llm" if service == "task" else service)
            if isinstance(overrides, dict)
            else None
        )
        if not isinstance(override, dict) or not override.get("enabled"):
            return profile
        result = deepcopy(profile)
        if override.get("binding"):
            result["provider" if service == "search" else "binding"] = override["binding"]
        if override.get("base_url"):
            result["base_url"] = override["base_url"]
        return result
    source, source_service = provider_source(catalog, ref)
    result = deepcopy(profile)
    if source.get("enabled") is False:
        result["enabled"] = False
    else:
        result.pop("enabled", None)
    overrides = source.get("service_overrides")
    override = (
        overrides.get("llm" if service == "task" else service, {})
        if isinstance(overrides, dict)
        else {}
    )
    if not isinstance(override, dict) or not override.get("enabled"):
        override = {}
    binding = (
        override.get("binding")
        or ref.get("binding")
        or source.get("binding")
        or source.get("provider")
        or "custom"
    )
    result["provider" if service == "search" else "binding"] = binding
    for field in CREDENTIAL_FIELDS:
        result[field] = deepcopy(source.get(field, {} if field == "extra_headers" else ""))
    # An empty provider URL deliberately uses the service's registry default.
    source_url = str(source.get("base_url") or "")
    target_default = (
        _source_default_url({"binding": binding}, service)
        if override.get("binding") and binding != ref.get("binding")
        else ref.get("default_base_url", "")
    )
    if service in {"llm", "task"}:
        # References may have been created before the connection changed
        # protocol. Resolve the current vendor default instead of freezing the
        # address captured on the model; explicit connection URLs still win.
        target_default = (
            _source_default_url({**source, "binding": binding}, service) or target_default
        )
    result["base_url"] = (
        provider_endpoint(source_url, source_service, service, binding)
        if source_url
        else target_default
    )
    uses_default = not source_url
    if source_url and source_service != service and target_default:
        default = _source_default_url(source, source_service)
        if default and source_url.rstrip("/") == default.rstrip("/"):
            result["base_url"] = target_default
            uses_default = True
    if (
        service == "search"
        and source_service != "search"
        and _is_vendor_chat_url(result["base_url"], binding)
    ):
        # Search adapters POST to their Base URL verbatim, so a chat address
        # borrowed from the vendor's own connection is never a search endpoint.
        # Blank selects the adapter's default. Other hosts stay as written: a
        # gateway's key must not be redirected to the official API.
        result["base_url"] = ""
    if override.get("base_url"):
        result["base_url"] = str(override["base_url"])
        uses_default = False
    if service == "embedding":
        from .embedding_endpoint import normalize_embedding_endpoint_for_display

        if uses_default and binding == "gemini":
            result["base_url"] = ""
        result["base_url"] = normalize_embedding_endpoint_for_display(
            binding, result["base_url"], (model or {}).get("model")
        )
    # A profile's explicit protocol applies to its own provider (#2451).
    # When one model selects a different provider, use that source's protocol
    # alongside its URL and credentials. Reference metadata such as the default
    # URL does not change which provider the model selects.
    inherited_ref = profile_ref or (
        {"connection_id": profile["connection_id"]}
        if profile.get("connection_id")
        else {"service": service, "profile_id": profile.get("id")}
    )
    uses_profile_provider = not model_ref or (
        isinstance(inherited_ref, dict)
        and all(
            ref.get(key) == inherited_ref.get(key)
            for key in ("connection_id", "service", "profile_id")
        )
    )
    profile_fmt = profile.get("api_format") if uses_profile_provider else None
    profile_wire = profile.get("wire_api") if uses_profile_provider else None
    if profile_fmt not in (None, "", "auto"):
        result["api_format"] = profile_fmt
        result["wire_api"] = profile_wire if profile_wire not in (None, "", "auto") else "auto"
    elif profile_fmt in (None, "") and profile_wire not in (None, "", "auto"):
        # Keep the key available to callers even for wire_api-only profiles.
        result["api_format"] = _legacy_api_format(binding, profile_wire)
        result["wire_api"] = profile_wire
    else:
        source_fmt = source.get("api_format")
        source_wire = source.get("wire_api")
        if source_fmt not in (None, ""):
            result["api_format"] = source_fmt
            result["wire_api"] = source_wire or "auto"
        else:
            # Apply the same legacy rule when inheriting the source protocol.
            result["api_format"] = _legacy_api_format(binding, source_wire)
            result["wire_api"] = source_wire or "auto"
    if source.get("owner_bound"):
        result["owner_bound"] = True
    result["name"] = source.get("name") or profile.get("name", "")
    return result


def referenced_models(catalog: dict, ref: dict) -> list[tuple[str, str, str | None]]:
    result = []
    for service, bucket in catalog.get("services", {}).items():
        for profile in bucket.get("profiles", []):
            inherited = profile.get("provider_ref") or (
                {"connection_id": profile["connection_id"]}
                if profile.get("connection_id")
                else {"service": service, "profile_id": profile["id"]}
            )
            models = (
                profile.get("models", [])
                if service != "search"
                else ([{}] if not profile.get("provider_only") else [])
            )
            for model in models:
                source = model.get("provider_ref") or inherited
                identity = (
                    source.get("connection_id"),
                    source.get("service"),
                    source.get("profile_id"),
                )
                if identity == (
                    ref.get("connection_id"),
                    ref.get("service"),
                    ref.get("profile_id"),
                ):
                    result.append((service, profile["id"], model.get("id")))
    return result
