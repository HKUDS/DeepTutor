"""Collect Auto preference and per-turn routing signals."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping


def _optional_bool(value: Any) -> bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"1", "true", "yes", "on"}:
            return True
        if lowered in {"0", "false", "no", "off"}:
            return False
    return bool(value)


@dataclass(frozen=True)
class AutoPreference:
    turn_auto_route: bool | None
    session_auto_route: bool | None
    global_auto_route: bool
    effective_auto_route: bool


@dataclass(frozen=True)
class RoutingSignals:
    content: str
    requested_capability: str
    auto_preference: AutoPreference
    capability_once: bool = False
    workspace_mode: str = ""
    entry_kind: str = "web"
    interactive: bool = True
    allow_waiting_input: bool = True
    allow_auto_route_confirm: bool = False
    semantic_enabled: bool = False
    special_context: Mapping[str, bool] = field(default_factory=dict)
    attachment_signals: tuple[str, ...] = ()
    available_capabilities: tuple[str, ...] | None = None
    granted_capabilities: tuple[str, ...] | None = None
    mode_preferences: Mapping[str, Mapping[str, bool]] | None = None

    @property
    def effective_auto_route(self) -> bool:
        return self.auto_preference.effective_auto_route


def resolve_auto_preference(
    *,
    turn_auto_route: Any = None,
    session_auto_route: Any = None,
    global_auto_route: Any = False,
    entry_kind: str = "web",
    interactive: bool = True,
) -> AutoPreference:
    """Resolve Auto as turn > session > global.

    Non-interactive omitted stays off (data-model.md AutoPreference.effective_auto_route).
    """
    turn = _optional_bool(turn_auto_route)
    session = _optional_bool(session_auto_route)
    global_enabled = bool(_optional_bool(global_auto_route) or False)
    if turn is not None:
        effective = turn
    elif session is not None:
        effective = session
    elif not interactive or entry_kind in {"cli", "sdk", "partner"}:
        effective = False
    else:
        effective = global_enabled
    return AutoPreference(
        turn_auto_route=turn,
        session_auto_route=session,
        global_auto_route=global_enabled,
        effective_auto_route=effective,
    )


def collect_routing_signals(
    payload: Mapping[str, Any],
    *,
    session_preferences: Mapping[str, Any] | None = None,
    global_auto_route: Any = False,
    entry_kind: str | None = None,
    interactive: bool | None = None,
    available_capabilities: tuple[str, ...] | None = None,
    granted_capabilities: tuple[str, ...] | None = None,
    semantic_enabled: bool = False,
    mode_preferences: Mapping[str, Mapping[str, bool]] | None = None,
) -> RoutingSignals:
    preferences = session_preferences or {}
    resolved_entry = str(entry_kind or payload.get("entry_kind") or "web")
    resolved_interactive = (
        True
        if resolved_entry == "web"
        else (
            bool(interactive)
            if interactive is not None
            else resolved_entry not in {"cli", "sdk", "partner"}
        )
    )
    special = {
        "selection_tutor": bool(payload.get("selection_tutor_context")),
        "note_companion": bool(payload.get("note_document_id")),
        "creation": bool(payload.get("create_target") or preferences.get("create_target")),
        "handoff": bool(payload.get("answer_by")),
        "regenerate": bool(payload.get("regenerate")),
        "preserve_session_preferences": bool(payload.get("preserve_session_preferences")),
        "followup_question": bool(payload.get("followup_question_context")),
        "partner": resolved_entry == "partner" or bool(payload.get("partner_session")),
    }
    workspace_mode = str(payload.get("workspace_mode") or "").strip()
    if not workspace_mode and (
        payload.get("mastery_path_id") or preferences.get("mastery_path_id")
    ):
        workspace_mode = "mastery_path"
    attachments = payload.get("attachments") or ()
    attachment_signals = tuple(
        str(item.get("type") or item.get("filename") or "attachment")
        for item in attachments
        if isinstance(item, Mapping)
    )
    return RoutingSignals(
        content=str(payload.get("content") or ""),
        requested_capability=str(
            payload.get("capability") or payload.get("requested_capability") or "chat"
        ),
        auto_preference=resolve_auto_preference(
            turn_auto_route=payload.get("auto_route"),
            session_auto_route=preferences.get("auto_route"),
            global_auto_route=global_auto_route,
            entry_kind=resolved_entry,
            interactive=resolved_interactive,
        ),
        capability_once=bool(payload.get("capability_once")),
        workspace_mode=workspace_mode,
        entry_kind=resolved_entry,
        interactive=resolved_interactive,
        allow_waiting_input=resolved_interactive,
        # CLI/SDK --yes maps here (data-model.md ResearchConfirmation.allow_noninteractive).
        # Interactive web callers may never bypass confirmation via this flag.
        allow_auto_route_confirm=(
            False
            if resolved_entry == "web"
            else bool(payload.get("allow_auto_route_confirm"))
        ),
        semantic_enabled=semantic_enabled,
        special_context=special,
        attachment_signals=attachment_signals,
        available_capabilities=available_capabilities,
        granted_capabilities=granted_capabilities,
        mode_preferences=mode_preferences,
    )
