"""A failed partner turn is marked as failed and never shows the raw provider error."""

from __future__ import annotations

import asyncio
import json

import pytest

from deeptutor.core.stream import StreamEventType
from deeptutor.partners.bus.events import InboundMessage
from deeptutor.partners.bus.queue import MessageBus
from deeptutor.services.partners.interaction import session_store_for
from deeptutor.services.partners.manager import PartnerConfig, PartnerManager
from deeptutor.services.partners.runtime import PartnerRunner
from deeptutor.services.partners.turn_failure import classify_error
from tests.services.partners.scripts import event, finish

RAW_401 = (
    "Error code: 401 - {'error': {'message': 'Authentication Fails, Your api key: "
    "****abcd is invalid', 'type': 'authentication_error'}}"
)
RAW_403 = (
    "Error code: 403 - {'error': {'message': 'The request is prohibited due to a violation "
    "of provider Terms Of Service.', 'code': 403}, 'user_id': 'user_2synthetic'}"
)
SECRETS = ("****abcd", "user_2synthetic", "Error code", "{'error'")


def _failed(raw: str, **metadata):
    return [
        event(
            StreamEventType.TOOL_CALL,
            content="rag",
            metadata={"call_id": "t1", "args": {"query": "probability"}},
        ),
        # The loop quotes the error once before its salvage attempt also fails.
        event(
            StreamEventType.PROGRESS,
            content=f"A step failed ({raw}); answering with what has been gathered.",
            metadata={"trace_kind": "warning"},
        ),
        event(
            StreamEventType.ERROR,
            content=raw,
            metadata={"turn_terminal": True, "status": "failed", **metadata},
        ),
        event(StreamEventType.DONE, metadata={"status": "failed"}),
    ]


def _assert_clean(value) -> None:
    text = json.dumps(value, ensure_ascii=False)
    assert not [secret for secret in SECRETS if secret in text]


async def _web_turn(manager: PartnerManager, question: str) -> list[dict]:
    turn = manager.start_web_turn("ada", "web-x", question)
    queue = turn.subscribe()
    await asyncio.wait_for(turn.task, timeout=2)
    return [queue.get_nowait() for _ in range(queue.qsize())]


@pytest.mark.parametrize(
    ("raw", "metadata", "kind", "retryable"),
    [
        (RAW_401, {}, "auth", False),
        (RAW_403, {}, "forbidden", False),
        # A blanket "retryable" from upstream never makes a refusal resendable.
        (RAW_403, {"retryable": True}, "forbidden", False),
        ("refused", {"provider_failure": {"http_status": 403}}, "forbidden", False),
        ("refused", {"error_code": "provider_request_rejected"}, "rejected", False),
        ("模型服务认证失败（x），请检查 API key 与账号权限。", {}, "auth", False),
        ("[openai] HTTP 429 slow down", {}, "rate_limited", True),
        ("[openai] HTTP 502 bad gateway", {}, "unavailable", True),
        ("Request timed out", {}, "unavailable", True),
        ("ValueError: boom", {}, "unknown", True),
        ("ValueError: boom", {"retryable": False}, "unknown", False),
    ],
)
def test_classification(raw, metadata, kind, retryable):
    failure = classify_error(raw, metadata)
    assert (failure.kind, failure.retryable) == (kind, retryable)


@pytest.mark.asyncio
@pytest.mark.parametrize(("raw", "kind"), [(RAW_401, "auth"), (RAW_403, "forbidden")])
async def test_web_turn_and_history_mark_the_failure_without_the_raw_error(
    partners_root, fake_orchestrator, raw, kind
):
    fake_orchestrator.script = _failed(raw, provider_failure={"request_id": "user_2synthetic"})
    manager = PartnerManager()
    manager.save_config("ada", PartnerConfig(name="Ada"))
    await manager.start_partner("ada")
    try:
        frames = await _web_turn(manager, "What is P(A)?")
    finally:
        await manager.stop_partner("ada")

    failure = {"kind": kind, "retryable": False}
    assert frames[-2]["type"] == "content"
    assert frames[-2]["failure"] == failure
    assert frames[-1] == {"type": "done"}
    _assert_clean(frames)
    # One attempt: a refused request is not sent again on its own.
    assert len(fake_orchestrator.seen_contexts) == 1

    store = manager.session_store("ada")
    question, reply = store.messages("web-x")
    assert question["content"] == "What is P(A)?"
    assert reply["metadata"]["turn_failure"] == failure
    assert store.list_sessions()[0]["last_failure"] == failure
    _assert_clean(store._path("web-x").read_text(encoding="utf-8"))


@pytest.mark.asyncio
async def test_a_later_success_is_not_marked_failed(partners_root, fake_orchestrator):
    fake_orchestrator.scripts = [_failed(RAW_401), finish("one half")]
    manager = PartnerManager()
    manager.save_config("ada", PartnerConfig(name="Ada"))
    await manager.start_partner("ada")
    try:
        await _web_turn(manager, "What is P(A)?")
        frames = await _web_turn(manager, "What is P(A)?")
    finally:
        await manager.stop_partner("ada")

    assert frames[-2] == {"type": "content", "content": "one half"}
    assert "last_failure" not in manager.session_store("ada").list_sessions()[0]


@pytest.mark.asyncio
async def test_backup_answer_after_a_primary_failure_is_a_success(partners_root, fake_orchestrator):
    fake_orchestrator.scripts = [_failed(RAW_403), finish("backup answer")]
    manager = PartnerManager()
    manager.save_config(
        "ada",
        PartnerConfig(
            name="Ada",
            llm_selection={"profile_id": "p1", "model_id": "m1"},
            backup_llm_selection={"profile_id": "p2", "model_id": "m2"},
        ),
    )
    await manager.start_partner("ada")
    try:
        frames = await _web_turn(manager, "hi")
    finally:
        await manager.stop_partner("ada")

    assert frames[-2] == {"type": "content", "content": "backup answer"}
    _assert_clean(frames)


@pytest.mark.asyncio
async def test_channel_reply_and_mirror_use_the_partner_language(partners_root, fake_orchestrator):
    fake_orchestrator.script = _failed(RAW_403)
    mirrored: list[dict] = []

    async def mirror(_msg, frame):
        mirrored.append(frame)

    runner = PartnerRunner(
        "ada", PartnerConfig(name="Ada", language="zh"), MessageBus(), on_channel_activity=mirror
    )
    await runner._handle_inbound(
        InboundMessage(channel="telegram", sender_id="42", chat_id="42", content="hi")
    )

    sent = [runner.bus.outbound.get_nowait() for _ in range(runner.bus.outbound.qsize())]
    assert sent[-1].content.startswith("没能回答：")
    content = next(frame for frame in mirrored if frame["type"] == "content")
    assert content["failure"]["kind"] == "forbidden"
    _assert_clean([mirrored, [item.content for item in sent]])


def test_history_saved_by_older_versions_is_shown_as_a_clean_failure(partners_root):
    store = session_store_for("ada", None)
    store.append("web-old", "user", "What is P(A)?")
    store.append(
        "web-old",
        "assistant",
        f"Sorry, the turn failed: {RAW_403}",
        events=[
            {
                "type": "progress",
                "content": f"A step failed ({RAW_403});",
                "metadata": {"trace_kind": "warning"},
            },
            {"type": "error", "content": RAW_403, "metadata": {}},
        ],
    )
    before = store._path("web-old").read_text(encoding="utf-8")

    for shown in (
        store.messages("web-old"),
        store.messages_page("web-old")["messages"],
        store.list_sessions(),
        store.conversation_history("web-old"),
    ):
        _assert_clean(shown)
    reply = store.messages_page("web-old")["messages"][-1]
    assert reply["metadata"]["turn_failure"] == {"kind": "forbidden", "retryable": False}
    # Reading never rewrites the user's conversation file.
    assert store._path("web-old").read_text(encoding="utf-8") == before
