"""Tests for the chat regenerate-last-turn flow.

Covers the SQLite store helpers added for tail rollback as well as the
``TurnRuntimeManager.regenerate_last_turn`` orchestration: assistant tail
deletion, user-message preservation, ``_persist_user_message`` propagation,
busy/empty session rejection, and skipping the long-term memory refresh on
regeneration.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest

from deeptutor.core.stream import StreamEvent, StreamEventType
from deeptutor.services.session.sqlite_store import SQLiteSessionStore
from deeptutor.services.session.turn_runtime import (
    TurnRuntimeManager,
    _extract_regenerate_flag,
)


async def _noop_refresh(**_kwargs):
    return None


@pytest.fixture
def store(tmp_path: Path) -> SQLiteSessionStore:
    return SQLiteSessionStore(db_path=tmp_path / "regenerate.db")


# ---------------------------------------------------------------------------
# _extract_regenerate_flag
# ---------------------------------------------------------------------------


class TestExtractRegenerateFlag:
    def test_default_is_false(self) -> None:
        assert _extract_regenerate_flag({}) is False

    def test_none_config_is_false(self) -> None:
        assert _extract_regenerate_flag(None) is False

    def test_true_bool(self) -> None:
        config = {"_regenerate": True}
        assert _extract_regenerate_flag(config) is True
        assert "_regenerate" not in config  # popped

    def test_true_string(self) -> None:
        assert _extract_regenerate_flag({"_regenerate": "true"}) is True

    def test_one_string(self) -> None:
        assert _extract_regenerate_flag({"_regenerate": "1"}) is True

    def test_false_string(self) -> None:
        assert _extract_regenerate_flag({"_regenerate": "false"}) is False


# ---------------------------------------------------------------------------
# Store helpers
# ---------------------------------------------------------------------------


class TestStoreTailRollback:
    def test_delete_message_removes_only_target(self, store: SQLiteSessionStore) -> None:
        session = asyncio.run(store.create_session())
        sid = session["id"]
        m1 = asyncio.run(store.add_message(sid, role="user", content="hi"))
        m2 = asyncio.run(store.add_message(sid, role="assistant", content="hello"))

        deleted = asyncio.run(store.delete_message(m2))
        assert deleted is True

        remaining = asyncio.run(store.get_messages(sid))
        assert [m["id"] for m in remaining] == [m1]
        assert remaining[0]["role"] == "user"

    def test_delete_message_returns_false_when_missing(self, store: SQLiteSessionStore) -> None:
        assert asyncio.run(store.delete_message(99999)) is False

    def test_get_last_message_no_filter(self, store: SQLiteSessionStore) -> None:
        session = asyncio.run(store.create_session())
        sid = session["id"]
        asyncio.run(store.add_message(sid, role="user", content="q1"))
        last_id = asyncio.run(store.add_message(sid, role="assistant", content="a1"))

        last = asyncio.run(store.get_last_message(sid))
        assert last is not None
        assert last["id"] == last_id
        assert last["role"] == "assistant"

    def test_get_last_message_filtered_by_role(self, store: SQLiteSessionStore) -> None:
        session = asyncio.run(store.create_session())
        sid = session["id"]
        u1 = asyncio.run(store.add_message(sid, role="user", content="q1"))
        asyncio.run(store.add_message(sid, role="assistant", content="a1"))
        u2 = asyncio.run(store.add_message(sid, role="user", content="q2"))
        asyncio.run(store.add_message(sid, role="assistant", content="a2"))

        last_user = asyncio.run(store.get_last_message(sid, role="user"))
        assert last_user is not None
        assert last_user["id"] == u2
        assert last_user["content"] == "q2"
        # Sanity: u1 still exists but is not the last user.
        assert u1 != u2

    def test_get_last_message_empty_session(self, store: SQLiteSessionStore) -> None:
        session = asyncio.run(store.create_session())
        assert asyncio.run(store.get_last_message(session["id"])) is None


# ---------------------------------------------------------------------------
# TurnRuntimeManager.regenerate_last_turn
# ---------------------------------------------------------------------------


class _FakeStartTurnRecorder:
    """Captures the payload passed to ``start_turn`` without launching it."""

    def __init__(self, store: SQLiteSessionStore) -> None:
        self.store = store
        self.calls: list[dict[str, Any]] = []
        self.replaced_assistant_ids: list[int | str] = []

    async def __call__(
        self,
        payload: dict[str, Any],
        *,
        replace_assistant_message_id: int | str | None = None,
        persist_llm_selection_only: bool = False,
    ) -> tuple[dict, dict]:
        self.calls.append(payload)
        if replace_assistant_message_id is not None:
            self.replaced_assistant_ids.append(replace_assistant_message_id)
            await self.store.delete_message(replace_assistant_message_id)
        return (
            {"id": payload["session_id"]},
            {"id": "fake-turn", "session_id": payload["session_id"]},
        )


def _seed_session(
    store: SQLiteSessionStore,
    *,
    user_content: str = "what is 2+2?",
    assistant_content: str | None = "4",
    user_metadata: dict[str, Any] | None = None,
) -> tuple[str, int, int | None]:
    """Create a session with a user (and optional assistant) message."""
    session = asyncio.run(store.create_session())
    sid = session["id"]
    asyncio.run(
        store.update_session_preferences(
            sid,
            {
                "capability": "chat",
                "tools": ["rag"],
                "knowledge_bases": ["kb1"],
                "language": "en",
            },
        )
    )
    user_id = asyncio.run(
        store.add_message(
            sid,
            role="user",
            content=user_content,
            capability="chat",
            attachments=[{"type": "file", "filename": "a.pdf"}],
            metadata=user_metadata,
        )
    )
    assistant_id: int | None = None
    if assistant_content is not None:
        assistant_id = asyncio.run(
            store.add_message(
                sid,
                role="assistant",
                content=assistant_content,
                capability="chat",
            )
        )
    return sid, user_id, assistant_id


class TestRegenerateLastTurn:
    @pytest.fixture(autouse=True)
    def _isolate_response_language(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        # Auto resolves the current account setting on regenerate, even when
        # the session remembers the previous turn's language.
        monkeypatch.setattr(
            "deeptutor.services.settings.interface_settings._interface_settings_file",
            lambda: tmp_path / "interface.json",
        )

    def test_assistant_tail_is_deleted_and_payload_replays_user(
        self, store: SQLiteSessionStore
    ) -> None:
        sid, user_id, assistant_id = _seed_session(store)
        runtime = TurnRuntimeManager(store=store)
        recorder = _FakeStartTurnRecorder(store)

        with patch.object(runtime, "start_turn", new=recorder):
            asyncio.run(runtime.regenerate_last_turn(sid))

        assert len(recorder.calls) == 1
        payload = recorder.calls[0]
        assert payload["session_id"] == sid
        assert payload["content"] == "what is 2+2?"
        assert payload["capability"] == "chat"
        assert payload["tools"] == ["rag"]
        assert payload["knowledge_bases"] == ["kb1"]
        assert payload["language"] == "en"
        assert payload["attachments"] == [{"type": "file", "filename": "a.pdf"}]
        assert payload["persist_user_message"] is False
        assert payload["regenerate"] is True
        assert payload["regenerated_from_message_id"] == user_id

        remaining = asyncio.run(store.get_messages(sid))
        assert [m["id"] for m in remaining] == [user_id]
        assert assistant_id is not None and assistant_id not in {m["id"] for m in remaining}

    @pytest.mark.asyncio
    @pytest.mark.parametrize("override", [None, {}, {"mode": "custom", "num_questions": 3}])
    async def test_regenerate_restores_mimic_source_unless_config_is_explicit(
        self, store: SQLiteSessionStore, override: dict | None
    ) -> None:
        sid = (await store.create_session())["id"]
        config = {"mode": "mimic", "paper_path": "exam", "max_questions": 2}
        await store.add_message(
            sid,
            role="user",
            content="Make a quiz",
            capability="deep_question",
            metadata={"request_snapshot": {"config": config, "enabledTools": ["web_search"]}},
        )
        runtime = TurnRuntimeManager(store=store)
        recorder = _FakeStartTurnRecorder(store)
        overrides = {"config": override} if override is not None else {}
        with patch.object(runtime, "start_turn", new=recorder):
            await runtime.regenerate_last_turn(sid, overrides=overrides)

        [payload] = recorder.calls
        assert payload["config"] == (config if override is None else override)
        assert payload["tools"] == []

    @pytest.mark.parametrize("replay_snapshot", [False, True])
    def test_replays_rich_attachment_payload_without_breaking_turn_request(
        self, store: SQLiteSessionStore, replay_snapshot: bool
    ) -> None:
        """A turn whose persisted attachment carries the rich fields stored at
        upload (id, extracted_chars, extracted_text) must still produce a
        valid TurnRequest on regenerate.

        #1484: regenerate echoed the stored message-row attachments verbatim,
        whose extra fields OutgoingAttachment forbids, so start_turn's
        TurnRequest validation raised and the WS closed with no terminal
        event — the UI hung on "Thinking..." forever.
        """
        session = asyncio.run(store.create_session())
        sid = session["id"]
        asyncio.run(store.update_session_preferences(sid, {"capability": "chat", "language": "en"}))
        asyncio.run(
            store.add_message(
                sid,
                role="user",
                content="summarize the pdf",
                capability="chat",
                attachments=[
                    {
                        "type": "file",
                        "url": "/files/attachments/s1/att-1/a.pdf",
                        "base64": "",
                        "filename": "a.pdf",
                        "mime_type": "application/pdf",
                        # Extra fields persisted by the executor at upload.
                        "id": "att-1",
                        "extracted_chars": 67619,
                        "extracted_text": "--- Page 1 --- body text",
                    }
                ],
            )
        )
        runtime = TurnRuntimeManager(store=store)
        recorder = _FakeStartTurnRecorder(store)
        with patch.object(runtime, "start_turn", new=recorder):
            asyncio.run(
                runtime.regenerate_last_turn(
                    sid,
                    overrides={"replay_snapshot": True} if replay_snapshot else None,
                )
            )

        from deeptutor.core.turn_request import TurnRequest

        payload = recorder.calls[0]
        # The payload must validate against the wire contract...
        TurnRequest.model_validate(payload)
        # ...with the extra fields stripped to the allowed attachment shape.
        assert payload["attachments"] == [
            {
                "type": "file",
                "url": "/files/attachments/s1/att-1/a.pdf",
                "base64": "",
                "filename": "a.pdf",
                "mime_type": "application/pdf",
                "id": "att-1",
            }
        ]

    @pytest.mark.parametrize("replay_snapshot", [False, True])
    def test_replays_inline_quotes_and_answers_after_upload_bytes_are_pruned(
        self, store: SQLiteSessionStore, replay_snapshot: bool
    ) -> None:
        from deeptutor.core.turn_request import TurnRequest
        from deeptutor.services.session.answer_attachments import read_answers
        from deeptutor.services.session.quote_attachments import read_quotes

        sid = asyncio.run(store.create_session())["id"]
        quote = "F = ma\nΔv = aΔt"
        card = '{"question_id":"q1","question":"Unit of force?","answer":"N"}'
        asyncio.run(
            store.add_message(
                sid,
                role="user",
                content="Check this.",
                attachments=[
                    {"type": "quote", "base64": "", "extracted_text": quote},
                    {"type": "answer", "base64": "", "extracted_text": card},
                ],
            )
        )
        runtime = TurnRuntimeManager(store=store)
        recorder = _FakeStartTurnRecorder(store)
        with patch.object(runtime, "start_turn", new=recorder):
            asyncio.run(
                runtime.regenerate_last_turn(sid, overrides={"replay_snapshot": replay_snapshot})
            )

        payload = recorder.calls[0]
        TurnRequest.model_validate(payload)
        assert read_quotes(payload["attachments"]) == [quote]
        answers = read_answers(payload["attachments"])
        assert [(a["question_id"], a["answer"]) for a in answers] == [("q1", "N")]

    @pytest.mark.parametrize("replay_snapshot", [False, True])
    def test_saved_request_is_opt_in_and_explicit_clears_win(
        self, store: SQLiteSessionStore, replay_snapshot: bool
    ) -> None:
        snapshot = {
            "capability": "deep_solve",
            "enabledTools": ["web_search"],
            "knowledgeBases": ["old-kb"],
            "language": "zh",
            "config": {"steps": 3},
            "notebookReferences": [{"notebook_id": "notebook-1", "record_ids": ["r1"]}],
            "historyReferences": ["earlier-session"],
            "partnerGroupReferences": [{"group_id": "group-1", "session_key": "s1"}],
            "questionNotebookReferences": [42],
            "bookReferences": [{"book_id": "book-1", "page_ids": ["p1"]}],
            "readingReferences": [
                {"material_id": "0123456789abcdef", "revision": 2, "locators": [1]}
            ],
            "memoryReferences": ["summary"],
            "skills": [],
            "mcp": ["server-1"],
            "persona": "",
            "llmSelection": {"profile_id": "old-profile", "model_id": "old-model"},
            "workspaceMode": "",
            "courseId": "",
            "masteryPathId": "",
            "masterySessionMode": "study",
            "autoRoute": False,
        }
        sid, _, _ = _seed_session(store, user_metadata={"request_snapshot": snapshot})
        asyncio.run(
            store.update_session_preferences(
                sid,
                {
                    "capability": "chat",
                    "tools": ["brainstorm"],
                    "knowledge_bases": ["new-kb"],
                    "language": "en",
                    "skills": ["current-skill"],
                    "mcp": [],
                    "persona": "current-persona",
                },
            )
        )
        runtime = TurnRuntimeManager(store=store)
        recorder = _FakeStartTurnRecorder(store)
        overrides = {"replay_snapshot": True} if replay_snapshot else None
        with patch.object(runtime, "start_turn", new=recorder):
            asyncio.run(runtime.regenerate_last_turn(sid, overrides=overrides))

        payload = recorder.calls[0]
        assert "replay_snapshot" not in payload
        if not replay_snapshot:
            assert "preserve_session_preferences" not in payload
            assert payload["capability"] == "chat"
            assert payload["tools"] == ["brainstorm"]
            assert payload["knowledge_bases"] == ["new-kb"]
            assert payload["language"] == "en"
            assert payload["config"] == {}
            assert "persona" not in payload
            return

        assert payload["capability"] == "deep_solve"
        assert payload["preserve_session_preferences"] is True
        assert payload["tools"] == ["web_search"]
        assert payload["knowledge_bases"] == ["old-kb"]
        assert payload["language"] == "zh"
        assert payload["config"] == {"steps": 3}
        assert payload["notebook_references"] == snapshot["notebookReferences"]
        assert payload["history_references"] == snapshot["historyReferences"]
        assert payload["partner_group_references"] == snapshot["partnerGroupReferences"]
        assert payload["question_notebook_references"] == [42]
        assert payload["book_references"] == snapshot["bookReferences"]
        assert payload["reading_references"] == snapshot["readingReferences"]
        assert payload["memory_references"] == ["summary"]
        assert payload["skills"] == []
        assert payload["mcp"] == ["server-1"]
        assert payload["persona"] == ""
        assert payload["llm_selection"] == snapshot["llmSelection"]
        assert payload["workspace_mode"] == ""
        assert "course_id" not in payload  # Retired course metadata is not replayed.
        assert payload["mastery_path_id"] == ""
        assert payload["mastery_session_mode"] == "study"
        assert payload["auto_route"] is False

    def test_resend_overrides_saved_fields_including_empty_values(
        self, store: SQLiteSessionStore
    ) -> None:
        sid, _, _ = _seed_session(
            store,
            user_metadata={
                "request_snapshot": {
                    "enabledTools": ["web_search"],
                    "knowledgeBases": ["old-kb"],
                    "language": "zh",
                    "config": {"steps": 3},
                    "memoryReferences": ["summary"],
                    "persona": "socratic",
                    "llmSelection": {"profile_id": "old-profile", "model_id": "old-model"},
                }
            },
        )
        runtime = TurnRuntimeManager(store=store)
        recorder = _FakeStartTurnRecorder(store)
        with patch.object(runtime, "start_turn", new=recorder):
            asyncio.run(
                runtime.regenerate_last_turn(
                    sid,
                    overrides={
                        "replay_snapshot": True,
                        "tools": [],
                        "knowledge_bases": [],
                        "language": "fr",
                        "config": {},
                        "memory_references": [],
                        "persona": "",
                        "llm_selection": {"profile_id": "new-profile", "model_id": "new-model"},
                    },
                )
            )
        payload = recorder.calls[0]
        assert payload["tools"] == []
        assert payload["knowledge_bases"] == []
        assert payload["language"] == "fr"
        assert payload["config"] == {}
        assert payload["memory_references"] == []
        assert payload["persona"] == ""
        assert payload["llm_selection"] == {
            "profile_id": "new-profile",
            "model_id": "new-model",
        }

    def test_regenerate_preserves_pocketbase_message_id(self, store: SQLiteSessionStore) -> None:
        sid, _, _ = _seed_session(store, assistant_content=None)
        runtime = TurnRuntimeManager(store=store)
        recorder = _FakeStartTurnRecorder(store)
        deleted_ids: list[str] = []

        async def last_message(_session_id: str, role: str | None = None):
            if role == "user":
                return {"id": "pbRecord123abc", "role": "user", "content": "try again"}
            return {"id": "pbAnswer123abc", "role": "assistant", "content": "old answer"}

        async def delete_message(message_id: int | str) -> bool:
            deleted_ids.append(str(message_id))
            return True

        with (
            patch.object(store, "get_last_message", new=last_message),
            patch.object(store, "delete_message", new=delete_message),
            patch.object(runtime, "start_turn", new=recorder),
        ):
            asyncio.run(runtime.regenerate_last_turn(sid, overrides={"replay_snapshot": True}))

        payload = recorder.calls[0]
        assert payload["regenerated_from_message_id"] == "pbRecord123abc"
        assert recorder.replaced_assistant_ids == ["pbAnswer123abc"]
        assert deleted_ids == ["pbAnswer123abc"]

    def test_validation_failure_preserves_existing_assistant_message(
        self, store: SQLiteSessionStore
    ) -> None:
        sid, user_id, assistant_id = _seed_session(store)
        runtime = TurnRuntimeManager(store=store)

        with pytest.raises(ValueError):
            asyncio.run(
                runtime.regenerate_last_turn(
                    sid,
                    overrides={"llm_selection": {"profile_id": "missing-model"}},
                )
            )

        remaining = asyncio.run(store.get_messages(sid))
        assert [message["id"] for message in remaining] == [user_id, assistant_id]

    @pytest.mark.parametrize("rejected_at", ["capability", "workspace", "llm"])
    @pytest.mark.parametrize("replay_snapshot", [False, True])
    def test_admission_rejection_preserves_existing_assistant_message(
        self,
        store: SQLiteSessionStore,
        monkeypatch: pytest.MonkeyPatch,
        rejected_at: str,
        replay_snapshot: bool,
    ) -> None:
        sid, user_id, assistant_id = _seed_session(store)
        runtime = TurnRuntimeManager(store=store)
        overrides: dict[str, Any] = {"replay_snapshot": True} if replay_snapshot else {}

        def reject(*_args: Any, **_kwargs: Any) -> None:
            raise PermissionError(f"{rejected_at} access revoked")

        if rejected_at == "capability":
            monkeypatch.setattr(
                "deeptutor.multi_user.learning_access.apply_learning_policy", reject
            )
        elif rejected_at == "workspace":
            asyncio.run(store.update_session_preferences(sid, {"workspace_id": "revoked"}))
            monkeypatch.setattr(
                "deeptutor.services.workspace.get_content_workspace_service", reject
            )
        else:
            overrides["llm_selection"] = {
                "profile_id": "revoked-profile",
                "model_id": "revoked-model",
            }
            monkeypatch.setattr(
                "deeptutor.multi_user.model_access.apply_allowed_llm_selection", reject
            )

        with pytest.raises((RuntimeError, PermissionError), match="access revoked"):
            asyncio.run(runtime.regenerate_last_turn(sid, overrides=overrides))

        # Admission did not launch a replacement, so both the old answer and
        # its original id must still be available for display or another try.
        remaining = asyncio.run(store.get_messages(sid))
        assert [message["id"] for message in remaining] == [user_id, assistant_id]
        assert remaining[-1]["content"] == "4"
        assert asyncio.run(store.get_active_turn(sid)) is None

    def test_startup_failure_preserves_old_answer_after_reopen(
        self,
        store: SQLiteSessionStore,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        sid, user_id, assistant_id = _seed_session(store)
        runtime = TurnRuntimeManager(store=store)

        from deeptutor.services.workspace.activity import acquire_activity

        thread = asyncio.run(store.create_session())
        asyncio.run(
            store.update_session_preferences(
                thread["id"],
                {"parent_session_id": sid, "tutor_source_message_id": str(assistant_id)},
            )
        )

        def refuse_activity(**kwargs):
            if kwargs:
                return acquire_activity(**kwargs)
            raise RuntimeError("execution startup failed")

        monkeypatch.setattr(
            "deeptutor.services.workspace.activity.acquire_activity", refuse_activity
        )
        with pytest.raises(RuntimeError, match="execution startup failed"):
            asyncio.run(runtime.regenerate_last_turn(sid))

        reopened = SQLiteSessionStore(store.db_path)
        remaining = asyncio.run(reopened.get_messages(sid))
        preferences = asyncio.run(reopened.get_session(thread["id"]))["preferences"]
        assert preferences["tutor_source_message_id"] == str(assistant_id)
        assert remaining[-1]["content"] == "4"
        assert [message["id"] for message in remaining] == [
            user_id,
            assistant_id,
        ]
        assert asyncio.run(store.get_active_turn(sid)) is None

    @pytest.mark.parametrize("replay_snapshot", [False, True])
    @pytest.mark.parametrize(
        ("changes", "expected"),
        [
            ({}, {"selection": "saved passage", "locator": 7}),
            ({"reading_material_id": "cafebabe"}, None),
            ({"reading_material_revision": 4}, None),
            ({"reading_viewport": {}}, {}),
            ({"reading_viewport": {"selection": "new passage"}}, {"selection": "new passage"}),
        ],
    )
    def test_reading_selection_survives_replay_of_same_revision(
        self, store, replay_snapshot, changes, expected
    ):
        from deeptutor.services.session._turn_runtime_shared import _request_snapshot_metadata

        metadata = _request_snapshot_metadata(
            payload={
                "reading_material_id": "deadbeef",
                "reading_material_revision": 3,
                "reading_viewport": {"selection": "saved passage", "locator": 7},
            },
            content="Explain this",
            capability="chat",
            config={},
            attachments=[],
            notebook_references=[],
            history_references=[],
            partner_group_references=[],
            question_notebook_references=[],
            book_references=[],
            persona="",
            memory_references=[],
            llm_selection=None,
        )
        sid, _, _ = _seed_session(store, user_content="Explain this", user_metadata=metadata)
        runtime = TurnRuntimeManager(store=store)
        with patch.object(runtime, "start_turn", new=_FakeStartTurnRecorder(store)) as recorder:
            asyncio.run(
                runtime.regenerate_last_turn(
                    sid, overrides={"replay_snapshot": replay_snapshot, **changes}
                )
            )
        assert recorder.calls[0].get("reading_viewport") == expected

    def test_sqlite_replacement_rolls_back_if_anchor_update_fails(self, store, monkeypatch):
        sid, user_id, assistant_id = _seed_session(store)

        def fail(*args):
            raise RuntimeError("anchor update failed")

        monkeypatch.setattr(store, "_detach_threads_for_messages_sync", fail)
        with pytest.raises(RuntimeError, match="anchor update failed"):
            asyncio.run(
                store.add_message(
                    sid,
                    "assistant",
                    "replacement",
                    parent_message_id=user_id,
                    replace_assistant_message_id=assistant_id,
                )
            )
        remaining = asyncio.run(SQLiteSessionStore(store.db_path).get_messages(sid))
        assert [row["id"] for row in remaining] == [user_id, assistant_id]
        assert remaining[-1]["content"] == "4"

    @pytest.mark.parametrize(
        ("overrides", "expected"),
        [
            ({}, [42, 17]),
            ({"question_notebook_references": [9]}, [9]),
            ({"question_notebook_references": []}, []),
        ],
    )
    def test_regenerate_replays_question_bank_references(
        self, store: SQLiteSessionStore, overrides: dict[str, Any], expected: list[int]
    ) -> None:
        sid, _, _ = _seed_session(
            store,
            user_metadata={"request_snapshot": {"questionNotebookReferences": [42, 17]}},
        )
        runtime = TurnRuntimeManager(store=store)
        recorder = _FakeStartTurnRecorder(store)

        with patch.object(runtime, "start_turn", new=recorder):
            asyncio.run(runtime.regenerate_last_turn(sid, overrides=overrides))

        assert recorder.calls[0]["question_notebook_references"] == expected

    def test_replays_book_references_from_request_snapshot(self, store: SQLiteSessionStore) -> None:
        sid, _, _ = _seed_session(
            store,
            user_metadata={
                "request_snapshot": {
                    "bookReferences": [{"book_id": "book-1", "page_ids": ["page-1"]}]
                }
            },
        )
        runtime = TurnRuntimeManager(store=store)
        recorder = _FakeStartTurnRecorder(store)

        with patch.object(runtime, "start_turn", new=recorder):
            asyncio.run(runtime.regenerate_last_turn(sid))

        assert recorder.calls[0]["book_references"] == [
            {"book_id": "book-1", "page_ids": ["page-1"]}
        ]

    def test_replays_mastery_path_from_request_snapshot(self, store: SQLiteSessionStore) -> None:
        sid, _, _ = _seed_session(
            store,
            user_metadata={"request_snapshot": {"masteryPathId": "path-1"}},
        )
        runtime = TurnRuntimeManager(store=store)
        recorder = _FakeStartTurnRecorder(store)

        with patch.object(runtime, "start_turn", new=recorder):
            asyncio.run(runtime.regenerate_last_turn(sid))

        assert recorder.calls[0]["mastery_path_id"] == "path-1"

    def test_replays_note_page_and_learning_block_from_request_snapshot(
        self, store: SQLiteSessionStore
    ) -> None:
        sid, _, _ = _seed_session(
            store,
            user_metadata={
                "request_snapshot": {
                    "noteDocumentId": "0c2d24985c4f",
                    "noteGeneration": {"block_id": "timeline-learning", "kind": "timeline"},
                }
            },
        )
        runtime = TurnRuntimeManager(store=store)
        recorder = _FakeStartTurnRecorder(store)

        with patch.object(runtime, "start_turn", new=recorder):
            asyncio.run(runtime.regenerate_last_turn(sid))

        assert recorder.calls[0]["note_document_id"] == "0c2d24985c4f"
        assert recorder.calls[0]["note_generation"] == {
            "block_id": "timeline-learning",
            "kind": "timeline",
        }

    def test_note_companion_answer_without_snapshot_keeps_its_page(
        self, store: SQLiteSessionStore
    ) -> None:
        sid, _, _ = _seed_session(store)
        asyncio.run(store.update_session_preferences(sid, {"note_document_id": "0c2d24985c4f"}))
        runtime = TurnRuntimeManager(store=store)
        recorder = _FakeStartTurnRecorder(store)

        with patch.object(runtime, "start_turn", new=recorder):
            asyncio.run(runtime.regenerate_last_turn(sid))

        assert recorder.calls[0]["note_document_id"] == "0c2d24985c4f"
        assert recorder.calls[0]["note_generation"] is None

    def test_user_tail_is_kept_and_no_delete(self, store: SQLiteSessionStore) -> None:
        sid, user_id, _ = _seed_session(store, assistant_content=None)
        runtime = TurnRuntimeManager(store=store)
        recorder = _FakeStartTurnRecorder(store)

        with patch.object(runtime, "start_turn", new=recorder):
            asyncio.run(runtime.regenerate_last_turn(sid))

        assert len(recorder.calls) == 1
        remaining = asyncio.run(store.get_messages(sid))
        assert [m["id"] for m in remaining] == [user_id]

    def test_empty_session_raises_nothing_to_regenerate(self, store: SQLiteSessionStore) -> None:
        session = asyncio.run(store.create_session())
        runtime = TurnRuntimeManager(store=store)

        with pytest.raises(RuntimeError) as exc:
            asyncio.run(runtime.regenerate_last_turn(session["id"]))
        assert str(exc.value) == "nothing_to_regenerate"

    def test_missing_session_raises_nothing_to_regenerate(self, store: SQLiteSessionStore) -> None:
        runtime = TurnRuntimeManager(store=store)
        with pytest.raises(RuntimeError) as exc:
            asyncio.run(runtime.regenerate_last_turn("does-not-exist"))
        assert str(exc.value) == "nothing_to_regenerate"

    def test_active_running_turn_raises_busy(self, store: SQLiteSessionStore) -> None:
        sid, _, _ = _seed_session(store)
        # Create a running turn directly via the store.
        asyncio.run(store.create_turn(sid, capability="chat"))

        runtime = TurnRuntimeManager(store=store)
        with pytest.raises(RuntimeError) as exc:
            asyncio.run(runtime.regenerate_last_turn(sid))
        assert str(exc.value) == "regenerate_busy"

    @pytest.mark.asyncio
    async def test_end_to_end_skips_memory_refresh_and_no_duplicate_user(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        """Run a real turn, regenerate it, and confirm the runtime contracts.

        - The original user message is preserved (no duplicate row).
        - The previous assistant message is replaced.
        - ``memory_store.emit`` is **not** invoked for the regenerate turn
          (it would have been invoked for the original).
        - The new SESSION event carries ``regenerate``/``regenerated_from_message_id``.
        """
        store = SQLiteSessionStore(tmp_path / "regen_e2e.db")
        runtime = TurnRuntimeManager(store)
        input_history = []

        class FakeContextBuilder:
            def __init__(self, *_args, **_kwargs) -> None:
                pass

            async def build(self, **kwargs):
                rows = await store.get_messages_for_context(
                    kwargs["session_id"], leaf_message_id=kwargs["leaf_message_id"]
                )
                input_history.append([row["content"] for row in rows])
                return SimpleNamespace(
                    conversation_history=[],
                    conversation_summary="",
                    context_text="",
                    token_count=0,
                    budget=0,
                )

        responses = iter(["original answer", "regenerated answer", "resent answer"])

        class FakeOrchestrator:
            async def handle(self, _context):
                yield StreamEvent(
                    type=StreamEventType.CONTENT,
                    source="chat",
                    stage="responding",
                    content=next(responses),
                    metadata={"call_kind": "llm_final_response"},
                )
                yield StreamEvent(type=StreamEventType.DONE, source="chat")

        refresh_calls: list[Any] = []

        async def tracking_emit(event):
            refresh_calls.append(event)

        monkeypatch.setattr(
            "deeptutor.services.llm.config.get_llm_config", lambda: SimpleNamespace()
        )
        monkeypatch.setattr(
            "deeptutor.services.session.context_builder.ContextBuilder",
            FakeContextBuilder,
        )
        monkeypatch.setattr("deeptutor.runtime.orchestrator.ChatOrchestrator", FakeOrchestrator)
        monkeypatch.setattr(
            "deeptutor.services.memory.get_memory_store",
            lambda: SimpleNamespace(
                read_l3_concat=lambda: "",
                emit=tracking_emit,
            ),
        )

        # First turn — populates user + assistant rows and triggers memory refresh.
        session, first_turn = await runtime.start_turn(
            {
                "type": "start_turn",
                "content": "what is 2+2?",
                "session_id": None,
                "capability": "chat",
                "tools": [],
                "knowledge_bases": [],
                "attachments": [],
                "language": "en",
                "config": {},
            }
        )
        async for _ in runtime.subscribe_turn(first_turn["id"], after_seq=0):
            pass

        sid = session["id"]
        before = await store.get_messages(sid)
        assert [m["role"] for m in before] == ["user", "assistant"]
        assert before[1]["content"] == "original answer"
        original_user_id = before[0]["id"]
        first_turn_refresh_count = len(refresh_calls)

        chat_traces = [
            event
            for event in refresh_calls
            if getattr(event, "surface", None) == "chat" and getattr(event, "kind", None) == "query"
        ]
        assert len(chat_traces) == 1
        assert chat_traces[0].payload["query"] == "what is 2+2?"
        assert chat_traces[0].session_id == sid
        assert chat_traces[0].turn_id == first_turn["id"]

        # Regenerate — must not duplicate user, must replace assistant, must skip memory refresh.
        _, regen_turn = await runtime.regenerate_last_turn(sid)
        events = []
        async for event in runtime.subscribe_turn(regen_turn["id"], after_seq=0):
            events.append(event)

        assert events[0]["type"] == "session"
        session_meta = events[0].get("metadata") or {}
        assert session_meta.get("regenerate") is True
        assert session_meta.get("regenerated_from_message_id") == original_user_id

        after = await store.get_messages(sid)
        assert [m["role"] for m in after] == ["user", "assistant"]
        assert after[0]["id"] == original_user_id
        assert after[1]["content"] == "regenerated answer"
        assert input_history[-1] == ["what is 2+2?"]
        # Memory refresh count must not increase on regenerate.
        assert len(refresh_calls) == first_turn_refresh_count
        assert (
            len(
                [
                    event
                    for event in refresh_calls
                    if getattr(event, "surface", None) == "chat"
                    and getattr(event, "kind", None) == "query"
                ]
            )
            == 1
        )

        # Resend replays the saved request, but a setting changed since that
        # request must remain the conversation setting for later turns.
        await store.update_session_preferences(sid, {"language": "zh"})
        _, resend_turn = await runtime.regenerate_last_turn(
            sid, overrides={"replay_snapshot": True}
        )
        async for _ in runtime.subscribe_turn(resend_turn["id"], after_seq=0):
            pass
        assert (await store.get_session(sid))["preferences"]["language"] == "zh"
        assert (await store.get_messages(sid))[-1]["content"] == "resent answer"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("answered", [True, False])
    @pytest.mark.parametrize("plan_reply_variants", [False, True])
    async def test_regenerate_does_not_send_the_question_twice(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        answered: bool,
        plan_reply_variants: bool,
    ) -> None:
        """The regenerated question is the turn's user message, not history.

        Uses the real ContextBuilder: the stored question row ends the ancestor
        chain, and the answer loop appends the user message again, so leaving
        it in the history made the model read the question twice.
        """
        store = SQLiteSessionStore(tmp_path / "regen_history.db")
        runtime = TurnRuntimeManager(store)
        seen: list[tuple[list[tuple[str, str]], str]] = []
        answers = iter(["first answer", "second answer", "regenerated answer"])

        class CapturingOrchestrator:
            async def handle(self, context):
                seen.append(
                    (
                        [(m["role"], m["content"]) for m in context.conversation_history],
                        context.user_message,
                    )
                )
                yield StreamEvent(
                    type=StreamEventType.CONTENT,
                    source="chat",
                    stage="responding",
                    content=next(answers),
                    metadata={"call_kind": "llm_final_response"},
                )
                yield StreamEvent(type=StreamEventType.DONE, source="chat")

        llm_config = SimpleNamespace(
            model="gpt-4o", binding="openai", context_window=128_000, max_tokens=4096
        )
        monkeypatch.setattr(
            "deeptutor.services.model_selection.runtime.activate_llm_selection",
            lambda _selection: (llm_config, None),
        )
        monkeypatch.setattr(
            "deeptutor.runtime.orchestrator.ChatOrchestrator", CapturingOrchestrator
        )

        async def _emit(_event):
            return None

        monkeypatch.setattr(
            "deeptutor.services.memory.get_memory_store",
            lambda: SimpleNamespace(read_l3_concat=lambda: "", emit=_emit),
        )

        # Plan access itself is covered separately. Exercise its admitted
        # regeneration path through the real executor and ContextBuilder.
        with patch(
            "deeptutor.services.session.turns.request_preparer._check_plan_access",
            return_value=plan_reply_variants,
        ):
            sid = None
            for question in ["what is 2+2?", "now explain derivatives"]:
                session, turn = await runtime.start_turn(
                    {
                        "type": "start_turn",
                        "content": question,
                        "session_id": sid,
                        "capability": "chat",
                        "tools": [],
                        "knowledge_bases": [],
                        "attachments": [],
                        "language": "en",
                        "config": {},
                    }
                )
                sid = session["id"]
                async for _ in runtime.subscribe_turn(turn["id"], after_seq=0):
                    pass
            if not answered:
                # A failed or cancelled turn leaves the question without an answer;
                # regenerate then has no assistant row to replace.
                last = (await store.get_messages(sid))[-1]
                assert last["role"] == "assistant"
                await store.delete_message(last["id"])

            _, regen_turn = await runtime.regenerate_last_turn(sid)
            async for _ in runtime.subscribe_turn(regen_turn["id"], after_seq=0):
                pass

            original_history, original_question = seen[1]
            regen_history, regen_question = seen[-1]
            assert original_history == [("user", "what is 2+2?"), ("assistant", "first answer")]
            assert regen_question == original_question == "now explain derivatives"
            assert regen_history == original_history
            messages = await store.get_messages(sid)
            assert messages[-1]["content"] == "regenerated answer"
            assert sum(m["content"] == "now explain derivatives" for m in messages) == 1
            assert any(m["content"] == "second answer" for m in messages) == (
                answered and plan_reply_variants
            )

    @pytest.mark.asyncio
    async def test_resend_persists_the_recovered_model_only(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        """A Resend writes back the model it ran with, and nothing else.

        The failed turn's context is replayed, but its settings are not: the
        model the user selected now is the one the conversation keeps, while
        the failed turn's other preferences stay where they are (#2105).
        """
        store = SQLiteSessionStore(tmp_path / "regen_model.db")
        runtime = TurnRuntimeManager(store)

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

        class FakeOrchestrator:
            async def handle(self, _context):
                yield StreamEvent(
                    type=StreamEventType.CONTENT,
                    source="chat",
                    stage="responding",
                    content="answer",
                    metadata={"call_kind": "llm_final_response"},
                )
                yield StreamEvent(type=StreamEventType.DONE, source="chat")

        monkeypatch.setattr(
            "deeptutor.services.llm.config.get_llm_config", lambda: SimpleNamespace()
        )
        monkeypatch.setattr(
            "deeptutor.services.session.context_builder.ContextBuilder",
            FakeContextBuilder,
        )
        monkeypatch.setattr("deeptutor.runtime.orchestrator.ChatOrchestrator", FakeOrchestrator)
        monkeypatch.setattr(
            "deeptutor.services.model_selection.apply_llm_selection_to_catalog",
            lambda catalog, selection: catalog,
        )
        monkeypatch.setattr(
            "deeptutor.services.config.provider_runtime.apply_llm_selection_to_catalog",
            lambda loaded, selection: loaded,
        )

        session, first_turn = await runtime.start_turn(
            {
                "type": "start_turn",
                "content": "what is 2+2?",
                "session_id": None,
                "capability": "chat",
                "tools": [],
                "knowledge_bases": [],
                "attachments": [],
                "language": "en",
                "config": {},
            }
        )
        async for _ in runtime.subscribe_turn(first_turn["id"], after_seq=0):
            pass
        sid = session["id"]
        await store.update_session_preferences(sid, {"language": "zh", "tools": ["rag"]})

        _, resend_turn = await runtime.regenerate_last_turn(
            sid,
            overrides={
                "replay_snapshot": True,
                "llm_selection": {"profile_id": "p-new", "model_id": "m-new"},
            },
        )
        async for _ in runtime.subscribe_turn(resend_turn["id"], after_seq=0):
            pass

        preferences = (await store.get_session(sid))["preferences"]
        # The model the recovery ran with survives a reload ...
        assert preferences["llm_selection"] == {
            "profile_id": "p-new",
            "model_id": "m-new",
        }
        # ... and the failed turn's other preferences are left alone.
        assert preferences["language"] == "zh"
        assert preferences["tools"] == ["rag"]

    def test_overrides_take_precedence(self, store: SQLiteSessionStore) -> None:
        sid, _, _ = _seed_session(store)
        runtime = TurnRuntimeManager(store=store)
        recorder = _FakeStartTurnRecorder(store)

        with patch.object(runtime, "start_turn", new=recorder):
            asyncio.run(
                runtime.regenerate_last_turn(
                    sid,
                    overrides={
                        "tools": ["web_search"],
                        "knowledge_bases": [],
                        "language": "zh",
                        "config": {"temperature": 0.2},
                    },
                )
            )

        payload = recorder.calls[0]
        assert payload["tools"] == ["web_search"]
        assert payload["knowledge_bases"] == []
        assert payload["language"] == "zh"
        assert payload["config"]["temperature"] == 0.2
        # Runtime flags must still be set even when overrides supply config.
        assert payload["persist_user_message"] is False
        assert payload["regenerate"] is True
