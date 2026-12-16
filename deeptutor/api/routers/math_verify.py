"""REST polling and manual trigger endpoints for mathematical formula verification."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from deeptutor.services.math_verify import (
    METADATA_KEY,
    get_math_verify_coordinator,
    is_math_verify_available,
    load_math_verify_settings,
    normalize_math_verify_record,
)
from deeptutor.services.session import get_session_store

router = APIRouter()


class MathVerifySummaryDTO(BaseModel):
    valid: int = 0
    invalid: int = 0
    undecidable: int = 0
    unchecked: int = 0


class MathVerifyItemDTO(BaseModel):
    formula_key: str
    tex: str
    relation_index: int = 0
    relation_count: int = 1
    verdict: str
    evidence: dict[str, Any] | None = None
    reason: str | None = None
    elapsed_ms: int = 0


class MathVerifyRecordDTO(BaseModel):
    version: int = 1
    status: str
    trigger: str = "auto"
    updated_at: float = 0.0
    summary: MathVerifySummaryDTO = Field(default_factory=MathVerifySummaryDTO)
    items: list[MathVerifyItemDTO] = Field(default_factory=list)
    error: str | None = None


class MessageMathVerifyResponse(BaseModel):
    session_id: str
    message_id: str
    math_verify: MathVerifyRecordDTO | None = None
    show_undecidable: bool = False


async def _load_target_message(session_id: str, message_id: str) -> tuple[Any, dict[str, Any]]:
    store = get_session_store()
    getter = getattr(store, "get_message", None)
    message: dict[str, Any] | None = None
    if callable(getter):
        message = await getter(session_id, message_id)
    else:
        for row in await store.get_messages(session_id):
            if str(row.get("id")) == str(message_id):
                message = row
                break
    if message is None:
        raise HTTPException(status_code=404, detail="Message not found")
    if str(message.get("role") or "") != "assistant":
        raise HTTPException(status_code=400, detail="Only assistant messages can be verified")
    return store, message


@router.get(
    "/{session_id}/messages/{message_id}/math-verify",
    response_model=MessageMathVerifyResponse,
)
async def get_message_math_verify(
    session_id: str,
    message_id: str,
) -> MessageMathVerifyResponse:
    """Poll the persisted mathematical verification record for one assistant message."""

    _store, message = await _load_target_message(session_id, message_id)
    metadata = message.get("metadata") if isinstance(message.get("metadata"), dict) else {}
    normalized = normalize_math_verify_record(metadata.get(METADATA_KEY))
    settings = load_math_verify_settings()
    return MessageMathVerifyResponse(
        session_id=session_id,
        message_id=str(message.get("id")),
        math_verify=MathVerifyRecordDTO.model_validate(normalized) if normalized else None,
        show_undecidable=settings.show_undecidable,
    )


@router.post(
    "/{session_id}/messages/{message_id}/math-verify",
    response_model=MessageMathVerifyResponse,
)
async def trigger_message_math_verify(
    session_id: str,
    message_id: str,
) -> MessageMathVerifyResponse:
    """Manually trigger or re-run formula verification for an assistant message."""

    if not is_math_verify_available():
        raise HTTPException(
            status_code=503,
            detail="Mathematical formula verification module is unavailable.",
        )
    store, message = await _load_target_message(session_id, message_id)
    settings = load_math_verify_settings()
    record = await get_math_verify_coordinator().trigger_manual(
        store=store,
        session_id=session_id,
        message_id=message["id"],
        content=str(message.get("content") or ""),
        settings=settings,
    )
    return MessageMathVerifyResponse(
        session_id=session_id,
        message_id=str(message.get("id")),
        math_verify=MathVerifyRecordDTO.model_validate(record),
        show_undecidable=settings.show_undecidable,
    )
