"""Account defaults for consulting a helper while DeepTutor answers."""

from __future__ import annotations

from typing import Any, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from deeptutor.knowledge.kb_types import SUBAGENT_KB_TYPE
from deeptutor.services.settings.interface_settings import get_ui_settings
from deeptutor.services.subagent.config import CONSULT_BUDGET_MAX, CONSULT_BUDGET_MIN


class ChatConsultSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Connected agents travel as a KB selection on the turn, never as answer_by.
    knowledge_bases: list[str] = Field(default_factory=list, max_length=1)
    consult_partner_id: str | None = Field(default=None, min_length=1)
    subagent_consult_budget: int | None = Field(
        default=None, strict=True, ge=CONSULT_BUDGET_MIN, le=CONSULT_BUDGET_MAX
    )

    @model_validator(mode="after")
    def single_target(self) -> Self:
        if self.knowledge_bases and self.consult_partner_id:
            raise ValueError("Choose either a connected agent or a Partner.")
        return self


def account_agents() -> dict[str, str]:
    from deeptutor.multi_user.knowledge_access import account_kb_manager

    manager = account_kb_manager()
    return {
        f"account:kb:{name}": name
        for name in manager.list_knowledge_bases()
        if _connected(manager.get_metadata(name))
    }


def _connected(meta: dict[str, Any] | None) -> bool:
    return bool(
        meta
        and meta.get("type") == SUBAGENT_KB_TYPE
        and meta.get("agent_kind")
        and meta["agent_kind"] != "partner"
    )


def partner_choices() -> dict[str, str]:
    from deeptutor.multi_user.partner_access import visible_partner_cards

    return {p["partner_id"]: p["name"] for p in visible_partner_cards()}


def read_defaults() -> ChatConsultSettings:
    return ChatConsultSettings.model_validate(get_ui_settings().get("chat_consult", {}))


def resolve_consult(
    payload: dict[str, Any], preferences: dict[str, Any], defaults: ChatConsultSettings | None
) -> None:
    """Resolve missing fields only. A client can send an empty partner ID to opt out."""
    from deeptutor.multi_user.knowledge_access import resolve_kb_metadata

    if payload.get("subagent_consult_budget") is None:
        budget = (
            defaults.subagent_consult_budget
            if defaults
            else preferences.get("subagent_consult_budget")
        )
        if budget is not None:
            payload["subagent_consult_budget"] = budget
    if payload.get("answer_by") or payload.get("partner_discussion_group_id"):
        return
    partner = defaults.consult_partner_id if defaults else preferences.get("consult_partner_id")
    refs = defaults.knowledge_bases if defaults else []
    if not partner and not refs:
        return
    selected = payload.get("knowledge_bases") or []
    # The web composer echoes the preselection. Recheck it at admission too:
    # access may have changed between opening the draft and sending it.
    if "consult_partner_id" in payload:
        if partner and payload["consult_partner_id"] != partner:
            return
        if refs and refs[0] not in selected and refs[0].removeprefix("account:kb:") not in selected:
            return
    elif any(_connected(resolve_kb_metadata(ref)) for ref in selected):
        return
    if partner:
        if partner not in partner_choices():
            raise RuntimeError(
                "The selected Partner is unavailable. Choose another or clear the selection."
            )
        payload["consult_partner_id"] = partner
    elif refs:
        if refs[0] not in account_agents() or not _connected(resolve_kb_metadata(refs[0])):
            raise RuntimeError(
                "The selected agent is unavailable. Choose another or clear the selection."
            )
        if "consult_partner_id" not in payload:
            payload["knowledge_bases"] = [*selected, *refs]
