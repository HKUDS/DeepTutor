"""Helpers for selecting configured LLM models without mutating settings."""

from __future__ import annotations

from contextvars import ContextVar
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from deeptutor.core.reasoning_efforts import VALID_REASONING_EFFORTS, normalize_reasoning_effort
from deeptutor.services.provider_registry import find_by_name

# Re-exported for existing service-layer importers: the canonical
# reasoning-effort vocabulary lives in ``deeptutor.core.reasoning_efforts``.


# Web turns have a composer where omitting the effort means Auto. CLI and
# SDK calls have no such implicit choice. The turn task inherits this scope.
composer_reasoning = ContextVar("composer_reasoning", default=False)


@dataclass(frozen=True, slots=True)
class LLMSelection:
    """A safe reference to one configured LLM model.

    The selection intentionally carries IDs only. Provider secrets stay in the
    server-side catalog and are resolved only at runtime.

    ``reasoning_effort`` is an optional per-conversation override (#641):
    when set, it takes precedence over the profile/model's own
    ``reasoning_effort`` default for calls made with this selection. ``None``
    means "no override" — the existing profile/global/provider default
    resolution applies unchanged.
    """

    profile_id: str
    model_id: str
    reasoning_effort: str | None = None

    @classmethod
    def from_payload(cls, value: Any) -> "LLMSelection | None":
        if isinstance(value, LLMSelection):
            return value
        if value is None:
            return None
        if not isinstance(value, dict):
            raise ValueError("Invalid LLM selection: expected an object.")

        profile_id = str(value.get("profile_id") or "").strip()
        model_id = str(value.get("model_id") or "").strip()
        if not profile_id and not model_id:
            return None
        if not profile_id or not model_id:
            raise ValueError("Invalid LLM selection: profile_id and model_id are required.")

        # ``or ""`` keeps the historical behavior of treating a falsy
        # non-string value as "no override".
        reasoning_effort = normalize_reasoning_effort(value.get("reasoning_effort") or "")
        if reasoning_effort is not None and reasoning_effort not in VALID_REASONING_EFFORTS:
            raise ValueError(
                "Invalid LLM selection: unsupported reasoning_effort "
                f"{reasoning_effort!r}. Expected one of "
                f"{', '.join(VALID_REASONING_EFFORTS)}."
            )
        return cls(profile_id=profile_id, model_id=model_id, reasoning_effort=reasoning_effort)

    def to_dict(self) -> dict[str, str]:
        payload = {"profile_id": self.profile_id, "model_id": self.model_id}
        if self.reasoning_effort:
            payload["reasoning_effort"] = self.reasoning_effort
        return payload


def chat_request_limits() -> tuple[int, int]:
    """Get the agent's window and response target from the same settings snapshot."""
    import yaml

    from deeptutor.services.config.loader import DEFAULT_CHAT_PARAMS, get_chat_params
    from deeptutor.services.llm.context_window import (
        MAX_EFFECTIVE_CONTEXT_WINDOW,
        coerce_positive_int,
    )

    try:
        params = get_chat_params()
    except (OSError, AttributeError, TypeError, ValueError, yaml.YAMLError):
        params = DEFAULT_CHAT_PARAMS
    window = (
        coerce_positive_int(params.get("context_window")) or DEFAULT_CHAT_PARAMS["context_window"]
    )
    responding = params.get("responding")
    output = (
        coerce_positive_int(responding.get("max_tokens")) if isinstance(responding, dict) else None
    )
    return min(window, MAX_EFFECTIVE_CONTEXT_WINDOW), max(
        256, output or DEFAULT_CHAT_PARAMS["responding"]["max_tokens"]
    )


def saved_window_fields(model: dict[str, Any]) -> dict[str, Any]:
    """Only expose validated fields to users of shared model profiles."""
    from deeptutor.services.llm.context_window import configured_model_window

    value, source = configured_model_window(model)
    return {"context_window": value, "context_window_source": source} if value else {}


def window_option(
    model: dict[str, Any],
    output_target: int,
    global_window: int,
    *,
    binding: str | None = None,
    base_url: str | None = None,
) -> dict[str, Any]:
    """Preserve the raw option field for old clients and report the actual agent limit."""
    from deeptutor.services.llm.context_window import (
        configured_model_window,
        default_context_window_for_model,
        resolve_chat_window,
    )
    from deeptutor.services.llm.output_limits import cap_output_tokens, known_output_limit

    name = str(model.get("model") or "").strip()
    configured, source = configured_model_window(model)
    effective, source = resolve_chat_window(
        model=name,
        global_window=global_window,
        context_window=configured,
        source=source,
        binding=binding,
        base_url=base_url,
    )
    limit = known_output_limit(name)
    return {
        "context_window": configured
        or default_context_window_for_model(model=name, binding=binding, base_url=base_url),
        "context_window_source": source,
        "effective_context_window": effective,
        "output_target": cap_output_tokens(output_target, model=name, context_window=effective),
        **({"known_output_limit": limit} if limit else {}),
    }


def _llm_service(catalog: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(catalog, dict):
        return {}
    services = catalog.get("services")
    return services.get("llm", {}) if isinstance(services, dict) else {}


def declared_reasoning_levels(value: object) -> list[str] | None:
    """Normalize a model's declared ``codex_supported_reasoning_levels``.

    ``None`` when the catalog declares nothing. Serializers must then omit the
    field instead of emitting ``null``: a ``null`` here crashed every consumer
    that guarded with ``!== undefined`` rather than an array check, and only
    non-admin payloads carried it (#2732, #2833).
    """
    if not isinstance(value, list):
        return None
    return [str(level).strip().lower() for level in value if str(level).strip()]


def reasoning_fields(model: dict[str, Any]) -> dict[str, Any]:
    """Omit unset lists for every caller, but preserve an explicit empty selection."""
    fields: dict[str, Any] = {}
    enabled = model.get("enabled_reasoning_efforts")
    if isinstance(enabled, list):
        fields["enabled_reasoning_efforts"] = enabled
    levels = declared_reasoning_levels(model.get("codex_supported_reasoning_levels"))
    if levels is not None:
        fields["supported_reasoning_efforts"] = levels
    return fields


def uses_responses(profile: dict[str, Any]) -> bool:
    if profile.get("api_format") is not None:
        return profile["api_format"] == "openai_responses"
    return profile.get("wire_api") == "responses"


def list_llm_options(catalog: dict[str, Any]) -> dict[str, Any]:
    """Return a redacted list of configured chat-selectable LLM models."""
    service = _llm_service(catalog)
    active_profile_id = str(service.get("active_profile_id") or "")
    active_model_id = str(service.get("active_model_id") or "")

    options: list[dict[str, Any]] = []
    global_window, output_target = chat_request_limits()
    # Local import: the llm package imports back into this module at load time.
    from deeptutor.services.llm.capabilities import supports_vision_declared
    from deeptutor.services.llm.reasoning_params import resolve_reasoning_control

    for profile in service.get("profiles", []) or []:
        if not isinstance(profile, dict):
            continue
        profile_id = str(profile.get("id") or "").strip()
        if not profile_id:
            continue
        provider = str(profile.get("binding") or "").strip()
        profile_name = str(profile.get("name") or provider or "LLM").strip()
        # Human-readable provider name from the registry ("OpenRouter",
        # "VolcEngine Coding Plan", ...) so the UI never shows binding keys.
        provider_spec = find_by_name(provider)
        provider_label = provider_spec.label if provider_spec else provider

        for model in profile.get("models", []) or []:
            if not isinstance(model, dict):
                continue
            model_id = str(model.get("id") or "").strip()
            model_value = str(model.get("model") or "").strip()
            if not model_id or not model_value:
                continue

            from deeptutor.services.config.provider_links import resolve_profile_provider

            effective = resolve_profile_provider(catalog, "llm", profile, model)
            model_provider = str(effective.get("binding") or provider)
            model_spec = find_by_name(model_provider)
            option: dict[str, Any] = {
                "profile_id": profile_id,
                "model_id": model_id,
                "profile_name": str(effective.get("name") or profile_name),
                "model_name": str(model.get("name") or model_value).strip(),
                "model": model_value,
                "provider": model_provider,
                "provider_label": model_spec.label
                if model_spec
                else model_provider or provider_label,
                "is_active_default": (
                    profile_id == active_profile_id and model_id == active_model_id
                ),
            }
            option.update(
                window_option(model, output_target, global_window, binding=model_provider)
            )
            option.update(reasoning_fields(model))
            reasoning_effort = str(model.get("reasoning_effort") or "").strip().lower()
            if reasoning_effort:
                option["reasoning_effort"] = reasoning_effort
            declared = model.get("capabilities") or {}
            for capability in ("reasoning", "vision"):
                if type(declared.get(capability)) is bool:
                    option[f"declared_{capability}"] = declared[capability]
            # The settings UI filters vision models on this field. A model's own
            # declaration wins over the process-global override table, which
            # only refreshes on the next runtime resolution -- otherwise a
            # freshly declared model stays hidden until something else resolves
            # (#2037). Same rule as `lightrag/roles.py` and the save-time gate.
            option["supports_vision"] = supports_vision_declared(
                declared.get("vision"), model_provider, model_value
            )
            option["reasoning_control"] = resolve_reasoning_control(
                model_provider,
                model_value,
                supported_reasoning_efforts=option.get("supported_reasoning_efforts"),
                enabled_reasoning_efforts=option.get("enabled_reasoning_efforts"),
                responses=uses_responses(effective),
                api_format=effective.get("api_format"),
                declared_reasoning=option.get("declared_reasoning"),
            )
            options.append(option)

    return {
        "active": {"profile_id": active_profile_id, "model_id": active_model_id}
        if active_profile_id and active_model_id
        else None,
        "options": options,
    }


def apply_llm_selection_to_catalog(
    catalog: dict[str, Any],
    selection: LLMSelection | dict[str, Any] | None,
) -> dict[str, Any]:
    """Return a catalog copy whose active LLM points at *selection*."""
    resolved = LLMSelection.from_payload(selection)
    selected = deepcopy(catalog)
    if resolved is None:
        return selected

    service = _llm_service(selected)
    for profile in service.get("profiles", []) or []:
        if not isinstance(profile, dict) or profile.get("id") != resolved.profile_id:
            continue
        for model in profile.get("models", []) or []:
            if isinstance(model, dict) and model.get("id") == resolved.model_id:
                service["active_profile_id"] = resolved.profile_id
                service["active_model_id"] = resolved.model_id
                return selected
        break

    raise ValueError("Invalid LLM selection: selected profile/model was not found.")


__all__ = [
    "LLMSelection",
    "VALID_REASONING_EFFORTS",
    "apply_llm_selection_to_catalog",
    "list_llm_options",
]
