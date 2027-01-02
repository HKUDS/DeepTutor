"""Turn-runtime tests for HEIC/HEIF photo attachments in Deep Solve (#3160)."""

from __future__ import annotations

import base64
import io
from types import SimpleNamespace
from typing import Any

from PIL import Image
import pillow_heif
import pytest

from deeptutor.core.stream import StreamEvent, StreamEventType
from deeptutor.services.llm.multimodal import prepare_multimodal_messages
from deeptutor.services.session.sqlite_store import SQLiteSessionStore
from deeptutor.services.session.turn_runtime import TurnRuntimeManager
from deeptutor.services.storage import attachment_store


async def _noop_async(*_args, **_kwargs):
    return None


def _empty_skill_service() -> SimpleNamespace:
    return SimpleNamespace(
        summary_entries=lambda: [],
        load_always_for_context=lambda: "",
        load_for_context=lambda _skills: "",
        list_skills=lambda: [],
    )


@pytest.fixture(autouse=True)
def _isolate_runtime(monkeypatch: pytest.MonkeyPatch, tmp_path):
    from deeptutor.services.path_service import PathService
    from deeptutor.services.task_board import TaskBoardStore

    monkeypatch.setenv("CHAT_ATTACHMENT_DIR", str(tmp_path / "attachments"))
    attachment_store.reset_attachment_store()
    paths = PathService(workspace_root=tmp_path / "data")
    monkeypatch.setattr("deeptutor.services.workspace.service.get_path_service", lambda: paths)
    board = TaskBoardStore(tmp_path / "tasks.sqlite")
    monkeypatch.setattr(
        "deeptutor.services.task_board.get_task_board_store", lambda **_kwargs: board
    )
    monkeypatch.setattr(
        "deeptutor.services.skill.runtime.skill_sources",
        lambda **kwargs: [(_empty_skill_service(), None, "account")],
    )
    monkeypatch.setattr(TurnRuntimeManager, "_maybe_generate_session_title", _noop_async)
    yield
    attachment_store.reset_attachment_store()


def _patch_turn_services(monkeypatch: pytest.MonkeyPatch, orchestrator_cls: type) -> None:
    class FakeContextBuilder:
        def __init__(self, *_args, **_kwargs) -> None:
            pass

        async def build(self, **_kwargs):
            return SimpleNamespace(
                conversation_history=[],
                conversation_summary="",
                context_text="",
                token_count=0,
                budget=0,
            )

    monkeypatch.setattr("deeptutor.services.llm.config.get_llm_config", lambda: SimpleNamespace())
    monkeypatch.setattr(
        "deeptutor.services.session.context_builder.ContextBuilder", FakeContextBuilder
    )
    monkeypatch.setattr("deeptutor.runtime.orchestrator.ChatOrchestrator", orchestrator_cls)
    monkeypatch.setattr("deeptutor.services.skill.get_skill_service", _empty_skill_service)
    monkeypatch.setattr(
        "deeptutor.services.persona.get_persona_service",
        lambda: SimpleNamespace(load_for_context=lambda _name: ""),
    )


def _portrait_heic() -> bytes:
    pillow_heif.register_heif_opener()
    img = Image.new("RGB", (40, 20), (200, 10, 10))
    exif = img.getexif()
    exif[274] = 6  # 90° CW -> 20x40 portrait
    buf = io.BytesIO()
    img.save(buf, format="HEIF", exif=exif.tobytes())
    return buf.getvalue()


@pytest.mark.asyncio
async def test_deep_solve_turn_converts_portrait_heic_to_upright_jpeg(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    store = SQLiteSessionStore(tmp_path / "heic.db")
    captured: list[Any] = []

    class FakeOrchestrator:
        async def handle(self, context):
            captured.append(context)
            yield StreamEvent(type=StreamEventType.CONTENT, source="deep_solve", content="ok")
            yield StreamEvent(type=StreamEventType.DONE, source="deep_solve")

    _patch_turn_services(monkeypatch, FakeOrchestrator)
    runtime = TurnRuntimeManager(store)

    session, turn = await runtime.start_turn(
        {
            "type": "start_turn",
            "session_id": None,
            "capability": "deep_solve",
            "content": "What text is visible on this worksheet?",
            "tools": [],
            "knowledge_bases": [],
            "attachments": [
                {
                    "type": "image",
                    "filename": "IMG_WORKSHEET.HEIC",
                    "mime_type": "image/heic",
                    "base64": base64.b64encode(_portrait_heic()).decode("ascii"),
                }
            ],
            "language": "en",
            "config": {},
        }
    )
    events = [event async for event in runtime.subscribe_turn(turn["id"], after_seq=0)]
    assert not [e for e in events if e["type"] == "error"], events

    att = captured[0].attachments[0]
    assert (att.type, att.mime_type, att.filename) == ("image", "image/jpeg", "IMG_WORKSHEET.jpg")

    mm = prepare_multimodal_messages(
        [{"role": "user", "content": "What text is visible?"}],
        captured[0].attachments,
        binding="openai",
        model="gpt-4o",
    )
    data_url = next(p for p in mm.messages[0]["content"] if p.get("type") == "image_url")[
        "image_url"
    ]["url"]
    assert data_url.startswith("data:image/jpeg;base64,")
    with Image.open(io.BytesIO(base64.b64decode(data_url.split(",", 1)[1]))) as decoded:
        assert (decoded.format, decoded.size) == ("JPEG", (20, 40))

    stored = attachment_store.get_attachment_store().resolve_path(
        session_id=session["id"], attachment_id=att.id, filename="IMG_WORKSHEET.jpg"
    )
    assert stored is not None and stored.read_bytes().startswith(b"\xff\xd8\xff")


@pytest.mark.asyncio
async def test_deep_solve_turn_rejects_corrupt_heic_before_model_call(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    store = SQLiteSessionStore(tmp_path / "heic-corrupt.db")
    called = False

    class FailOrchestrator:
        async def handle(self, context):
            nonlocal called
            called = True
            yield StreamEvent(type=StreamEventType.DONE, source="deep_solve")

    _patch_turn_services(monkeypatch, FailOrchestrator)
    runtime = TurnRuntimeManager(store)

    _, turn = await runtime.start_turn(
        {
            "type": "start_turn",
            "session_id": None,
            "capability": "deep_solve",
            "content": "Solve this",
            "tools": [],
            "knowledge_bases": [],
            "attachments": [
                {
                    "type": "image",
                    "filename": "BROKEN.HEIC",
                    "mime_type": "image/heic",
                    "base64": base64.b64encode(b"corrupted").decode("ascii"),
                }
            ],
            "language": "en",
            "config": {},
        }
    )
    events = [event async for event in runtime.subscribe_turn(turn["id"], after_seq=0)]
    assert called is False
    err = next(e for e in events if e["type"] == "error")
    assert "BROKEN.HEIC" in err["content"]
    assert err["metadata"]["error_code"] == "invalid_attachment"
    assert err["metadata"]["retryable"] is False
