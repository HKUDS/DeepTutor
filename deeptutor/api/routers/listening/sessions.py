"""Session creation, link resolution, and local media serving endpoints."""

import hashlib
import json
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, File, Form, HTTPException, Response, UploadFile
from fastapi.responses import FileResponse

from deeptutor.multi_user.context import get_current_user
from deeptutor.services.listening.media_resolver import (
    parse_audio_link,
    resolve_video_link,
    validate_upload_media,
)
from deeptutor.services.listening.schemas import (
    DictationProgress,
    ImportLink,
    ListeningLocalMedia,
    ListeningSession,
    ListeningSource,
)
from deeptutor.services.listening.store import (
    LISTENING_SESSION_ID_RE,
    load_dictation_progress,
    require_listening_session,
    resolve_local_media_path,
    save_dictation_progress,
    saved_listening_session,
)
from deeptutor.services.session import get_session_store
from deeptutor.services.storage import get_attachment_store
from deeptutor.services.workspace.context import current_workspace_id

router = APIRouter()


@router.post("/resolve")
async def resolve_listening_link(payload: ImportLink) -> ListeningSource:
    return await resolve_video_link(payload.url)


@router.post("/sessions", status_code=201)
async def create_listening_session(
    request_id: Annotated[UUID, Form()],
    url: Annotated[str | None, Form(max_length=2048)] = None,
    kind: Annotated[Literal["audio", "video"] | None, Form()] = None,
    file: Annotated[UploadFile | None, File()] = None,
) -> ListeningSession:
    url = (url or "").strip()
    if bool(url) == bool(file) or (file is not None and kind is None):
        raise HTTPException(400, detail="Provide one media link or one audio or video file")

    identity = json.dumps([get_current_user().id, current_workspace_id(), request_id.hex]).encode()
    session_id = f"listening_{hashlib.sha256(identity).hexdigest()[:32]}"
    store = get_session_store()
    existing = await store.get_session(session_id)
    if existing is not None:
        return saved_listening_session(existing)

    if file is not None and kind is not None:
        media = validate_upload_media(file, kind)
        attachments = get_attachment_store()
        await attachments.put_file(
            session_id=session_id,
            attachment_id=media.attachment_id,
            filename="media",
            file=file.file,
        )
    else:
        media = parse_audio_link(url) or await resolve_video_link(url)

    if isinstance(media, ListeningSource):
        platform = "YouTube" if media.provider == "youtube" else "Bilibili"
        title = f"{platform} · {media.video_id}"
    else:
        title = media.name
    try:
        saved = await store.create_session(
            title=title,
            session_id=session_id,
            preferences={"listening_media": media.model_dump()},
        )
    except Exception:
        # A concurrent retry can win the insert. Its file uses a different
        # attachment id, so rolling back this upload cannot remove the winner.
        saved = await store.get_session(session_id)
        if isinstance(media, ListeningLocalMedia):
            saved_media = ((saved or {}).get("preferences") or {}).get("listening_media") or {}
            if saved_media.get("attachment_id") != media.attachment_id:
                await get_attachment_store().delete_attachment(session_id, media.attachment_id)
        if saved is None:
            raise
    return saved_listening_session(saved)


@router.get("/sessions/{session_id}/media", response_class=FileResponse)
@router.head("/sessions/{session_id}/media", include_in_schema=False)
async def get_listening_media(session_id: str) -> FileResponse:
    session = (
        await get_session_store().get_session(session_id)
        if LISTENING_SESSION_ID_RE.fullmatch(session_id)
        else None
    )
    media = saved_listening_session(session).media if session is not None else None
    if not isinstance(media, ListeningLocalMedia):
        raise HTTPException(404, detail="Listening file not found")
    path = resolve_local_media_path(session_id, media)
    if path is None:
        raise HTTPException(404, detail="Listening file not found")
    return FileResponse(
        path,
        media_type=media.media_type,
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.get("/sessions/{session_id}/dictation")
async def get_dictation(session_id: str, response: Response) -> DictationProgress | None:
    await require_listening_session(session_id)
    response.headers["Cache-Control"] = "private, no-store"
    return await load_dictation_progress(session_id)


@router.put("/sessions/{session_id}/dictation", status_code=204)
async def save_dictation(session_id: str, progress: DictationProgress) -> None:
    await require_listening_session(session_id)
    await save_dictation_progress(session_id, progress)
