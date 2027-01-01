"""Apply window metadata only to the deployment it describes.

These helpers run on settings changes, never on a chat request. Route comparisons
are local to an edit: credentials are neither serialized nor logged.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .context_settings import coerce_positive_int, configured_model_window
from .provider_links import is_profile_provider_enabled, provider_source

if TYPE_CHECKING:
    from .context_window_detection import ContextWindowDetectionResult
    from .model_catalog import ModelCatalogService

_WINDOW_FIELDS = (
    "context_window",
    "context_window_tokens",
    "context_window_source",
    "context_window_detected_at",
)
_CONNECTION_FIELDS = (
    "base_url",
    "provider",
    "binding",
    "api_format",
    "wire_api",
    "api_version",
    "api_key",
    "extra_headers",
    "proxy",
)


def _deployments(catalog: dict[str, Any]):
    for profile in catalog.get("services", {}).get("llm", {}).get("profiles", []):
        if profile.get("managed_by") or profile.get("read_only"):
            continue
        inherited = profile.get("provider_ref") or (
            {"connection_id": profile["connection_id"]} if profile.get("connection_id") else {}
        )
        for model in profile.get("models", []):
            if model.get("managed_by"):
                continue
            ref = model.get("provider_ref") or inherited
            try:
                source = provider_source(catalog, ref)[0] if ref else profile
            except ValueError:
                continue  # Let the settings validator report an unbound model.
            override = (source.get("service_overrides") or {}).get("llm") or {}
            route = (
                model.get("model"),
                ref,
                profile.get("api_format"),
                override if override.get("enabled") else None,
                *(source.get(key) for key in _CONNECTION_FIELDS),
            )
            yield (profile.get("id"), model.get("id")), (model, route, source)


def _window_state(model: dict) -> tuple:
    return tuple(model.get(key) for key in _WINDOW_FIELDS)


def _apply_metadata(model: dict, value: int, timestamp: str) -> None:
    model.pop("context_window_tokens", None)
    model.update(context_window=str(value), context_window_source="metadata")
    if timestamp:
        model["context_window_detected_at"] = timestamp
    else:
        model.pop("context_window_detected_at", None)


def _providers(catalog: dict):
    for connection in catalog.get("connections", []):
        yield (None, connection.get("id")), connection
    for service, entries in catalog.get("services", {}).items():
        if isinstance(entries, dict):
            for profile in entries.get("profiles") or []:
                yield (service, profile.get("id")), profile


def reconcile_catalog_windows(previous: dict, catalog: dict) -> None:
    """Keep automatic values in sync with applied model and provider edits."""
    # Invalidate before walking models, even if an account currently has no
    # models. A later addition must never consume a previous account's listing.
    prior_providers = dict(_providers(previous))
    for provider_id, provider in _providers(catalog):
        old_provider = prior_providers.get(provider_id)
        if (
            old_provider
            and provider.get("discovery")
            and provider["discovery"] == old_provider.get("discovery")
            and any(provider.get(k) != old_provider.get(k) for k in _CONNECTION_FIELDS)
        ):
            provider.pop("discovery", None)

    old = dict(_deployments(previous))
    for key, (model, route, source) in _deployments(catalog):
        before, old_route, old_source = old.get(key, ({}, None, {}))
        changed = route != old_route
        if changed and before and _window_state(model) == _window_state(before):
            # A renamed deployment or a different provider is a new target.
            # An explicit operator setting survives credential rotation.
            if route[0] != old_route[0] or configured_model_window(model)[1] != "manual":
                for field in _WINDOW_FIELDS:
                    model.pop(field, None)

        discovery = source.get("discovery") or {}
        if not isinstance(discovery, dict) or discovery.get("status") != "connected":
            continue
        if discovery == old_source.get("discovery"):
            if not changed:
                continue
            if route[1] == old_route[1] and route[2:] != old_route[2:]:
                continue
        override = route[3] or {}
        if override.get("base_url") or override.get("binding"):
            continue  # The ordinary provider listing did not probe this override.
        capacities = {
            coerce_positive_int(row.get("context_window"))
            for row in discovery.get("models") or []
            if isinstance(row, dict) and row.get("id") == model.get("model")
        } - {None}
        if len(capacities) == 1:
            _apply_metadata(model, capacities.pop(), str(discovery.get("checked_at") or ""))


def persist_diagnostic_window(
    service: ModelCatalogService, tested: dict, result: ContextWindowDetectionResult
) -> bool:
    """Commit only verified metadata for an unchanged, already-applied model."""
    if result.source != "metadata" or result.context_window <= 0:
        return False
    bucket = tested.get("services", {}).get("llm", {})
    key = (bucket.get("active_profile_id"), bucket.get("active_model_id"))
    raw_profile = next(
        (p for p in bucket.get("profiles", []) if isinstance(p, dict) and p.get("id") == key[0]),
        None,
    )
    raw_model = (
        next(
            (
                m
                for m in raw_profile.get("models", [])
                if isinstance(m, dict) and m.get("id") == key[1]
            ),
            None,
        )
        if raw_profile
        else None
    )
    if (
        raw_profile is None
        or raw_model is None
        or not is_profile_provider_enabled(tested, raw_profile, raw_model)
        or configured_model_window(raw_model)[1] == "manual"
    ):
        return False
    candidate = dict(_deployments(tested)).get(key)
    if not candidate:
        return False

    class StaleProbe(Exception):
        pass

    def update(current: dict) -> None:
        current_bucket = current.get("services", {}).get("llm", {})
        cur_profile = next(
            (
                p
                for p in current_bucket.get("profiles", [])
                if isinstance(p, dict) and p.get("id") == key[0]
            ),
            None,
        )
        cur_model = (
            next(
                (
                    m
                    for m in cur_profile.get("models", [])
                    if isinstance(m, dict) and m.get("id") == key[1]
                ),
                None,
            )
            if cur_profile
            else None
        )
        actual = dict(_deployments(current)).get(key)
        if (
            not actual
            or cur_profile is None
            or cur_model is None
            or not is_profile_provider_enabled(current, cur_profile, cur_model)
            or configured_model_window(actual[0])[1] == "manual"
            or candidate[1] != actual[1]
            or _window_state(candidate[0]) != _window_state(actual[0])
        ):
            raise StaleProbe
        _apply_metadata(actual[0], result.context_window, result.detected_at)

    try:
        service.update(update)
    except StaleProbe:
        return False
    return True
