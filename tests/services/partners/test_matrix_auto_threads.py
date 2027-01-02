"""Opt-in Matrix threads: routing, persistence and delivery (#3628)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

pytest.importorskip("nio")

from aiohttp import web
from nio import AsyncClient, RoomMessageMedia, RoomMessageText, RoomSendError, RoomSendResponse

from deeptutor.partners.bus.events import InboundMessage, OutboundMessage
from deeptutor.partners.bus.queue import MessageBus
from deeptutor.partners.channels.matrix import MatrixChannel
from deeptutor.partners.matrix_threads import thread_session_key
from deeptutor.services.partners import runtime
from deeptutor.services.partners.runtime import _thread_delivery_meta

BOT = "@bot:example.org"
ALICE = "@alice:example.org"
BOB = "@bob:example.org"
ROOM = "!room:example.org"
INVALID_ROOT = "Cannot start threads from an event with a relation"


class FakeClient:
    """Records sends; ``errors`` are returned in order before successes."""

    def __init__(self, *errors: RoomSendError | Exception) -> None:
        self.errors = list(errors)
        self.sent: list[dict[str, Any]] = []

    async def room_send(self, *, room_id: str, content: dict[str, Any], **_: Any) -> Any:
        self.sent.append(content)
        if self.errors:
            error = self.errors.pop(0)
            if isinstance(error, Exception):
                raise error
            return error
        return RoomSendResponse("$sent", room_id)

    async def room_typing(self, **_: Any) -> None:
        return None


@pytest.fixture
def make_channel(tmp_path, monkeypatch):
    monkeypatch.setattr(MatrixChannel, "state_dir", lambda self: tmp_path / "matrix")

    def make(*errors: RoomSendError | Exception, **config: Any) -> MatrixChannel:
        channel = MatrixChannel(
            {
                "user_id": BOT,
                "allow_from": ["*"],
                "group_policy": "mention",
                "auto_thread_rooms": [ROOM],
                **config,
            },
            MessageBus(),
        )
        channel.client = FakeClient(*errors)
        return channel

    return make


def room(room_id: str = ROOM, members: int = 5) -> Any:
    return SimpleNamespace(room_id=room_id, display_name="Study group", member_count=members)


def message(
    event_id: str,
    body: str = "hello",
    *,
    sender: str = ALICE,
    mention: bool = False,
    thread: str | None = None,
    relates_to: dict[str, Any] | None = None,
    media: bool = False,
) -> Any:
    content: dict[str, Any] = {"msgtype": "m.image" if media else "m.text", "body": body}
    if mention:
        content["m.mentions"] = {"user_ids": [BOT]}
    if thread:
        relates_to = {"rel_type": "m.thread", "event_id": thread}
    if relates_to is not None:
        content["m.relates_to"] = relates_to
    source = {
        "event_id": event_id,
        "sender": sender,
        "origin_server_ts": 0,
        "type": "m.room.message",
        "content": content,
    }
    if media:
        return RoomMessageMedia(source, "mxc://example.org/file", body)
    return RoomMessageText(source, body, None, None)


async def receive(channel: MatrixChannel, event: Any, where: Any = None) -> InboundMessage | None:
    handler = (
        channel._on_media_message if isinstance(event, RoomMessageMedia) else channel._on_message
    )
    await handler(where or room(), event)
    return None if channel.bus.inbound.empty() else await channel.bus.consume_inbound()


async def answer(channel: MatrixChannel, inbound: InboundMessage) -> list[dict[str, Any]]:
    """Deliver an answer through the metadata the Partner runtime really echoes."""
    await channel.send(
        OutboundMessage(
            channel="matrix",
            chat_id=inbound.chat_id,
            content="answer",
            metadata=_thread_delivery_meta(inbound),
        )
    )
    return channel.client.sent


def in_thread(root: str, reply_to: str) -> dict[str, Any]:
    return {
        "rel_type": "m.thread",
        "event_id": root,
        "m.in_reply_to": {"event_id": reply_to},
        "is_falling_back": True,
    }


# ── starting and continuing threads ───────────────────────────────


@pytest.mark.asyncio
async def test_mention_starts_a_thread_on_the_triggering_event(make_channel):
    channel = make_channel()

    inbound = await receive(channel, message("$q1", mention=True))

    assert inbound.session_key == thread_session_key(ROOM, "$q1")
    [sent] = await answer(channel, inbound)
    assert sent["m.relates_to"] == in_thread("$q1", "$q1")


@pytest.mark.asyncio
async def test_participants_share_a_thread_and_topics_stay_separate(make_channel):
    channel = make_channel()
    first = await receive(channel, message("$q1", mention=True))
    second = await receive(channel, message("$q2", sender=BOB, mention=True))

    follow_up = await receive(channel, message("$f1", sender=BOB, thread="$q1"))

    assert follow_up.session_key == first.session_key != second.session_key
    [sent] = await answer(channel, follow_up)
    assert sent["m.relates_to"] == in_thread("$q1", "$f1")


@pytest.mark.asyncio
async def test_follow_up_needs_no_mention_after_restart(make_channel):
    before = await receive(make_channel(), message("$q1", mention=True))

    after = await receive(make_channel(), message("$f1", thread="$q1"))

    assert after.session_key == before.session_key


@pytest.mark.asyncio
async def test_unrelated_thread_is_ignored_until_the_bot_is_mentioned_there(make_channel):
    channel = make_channel()
    await receive(channel, message("$q1", mention=True))

    assert await receive(channel, message("$o1", thread="$other")) is None
    joined = await receive(channel, message("$o2", thread="$other", mention=True))
    follow_up = await receive(channel, message("$o3", thread="$other"))

    assert joined.session_key == follow_up.session_key == thread_session_key(ROOM, "$other")


@pytest.mark.asyncio
async def test_same_root_id_in_another_room_is_another_thread(make_channel):
    channel = make_channel(auto_thread_rooms=["*"])
    await receive(channel, message("$q1", mention=True))

    assert await receive(channel, message("$f1", thread="$q1"), room("!b:example.org")) is None


@pytest.mark.asyncio
async def test_media_follow_up_joins_the_thread_conversation(make_channel, monkeypatch):
    channel = make_channel()

    async def no_download(*_: Any) -> tuple[None, str]:
        return None, "[attachment: a.png]"

    monkeypatch.setattr(channel, "_fetch_media_attachment", no_download)
    first = await receive(channel, message("$q1", mention=True))

    follow_up = await receive(channel, message("$m1", "a.png", thread="$q1", media=True))

    assert follow_up.session_key == first.session_key
    assert follow_up.metadata["thread_root_event_id"] == "$q1"


@pytest.mark.asyncio
async def test_linked_account_stays_in_the_shared_thread(make_channel, monkeypatch):
    """A linked sender's turn must not move into their personal history."""
    monkeypatch.setattr(runtime, "linked_user_id", lambda *_: "user-1")
    monkeypatch.setattr(runtime, "actor_for_account", lambda user_id: user_id)
    inbound = await receive(make_channel(), message("$q1", mention=True))

    runtime.PartnerRunner("p", SimpleNamespace(), MessageBus())._identify(inbound)

    assert inbound.actor is None


# ── prefix ────────────────────────────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("prefix", "body", "content"),
    [
        ("!tutor", "!tutor what is a ring?", "what is a ring?"),
        ("!tutor", "!Tutor: what is a ring?", "what is a ring?"),
        ("!tutor", "!tutor :) hi", ":) hi"),
        ("!tutor", "!tutor", "!tutor"),
        ("?", "?why", "why"),
        ("!ai", "!airplane", None),
        ("!tutor", "ask !tutor", None),
        ("  ", "  hello", None),
        ("", "hello", None),
    ],
)
async def test_prefix_starts_a_thread_and_is_removed(make_channel, prefix, body, content):
    inbound = await receive(make_channel(auto_thread_prefix=prefix), message("$q1", body))

    if content is None:
        assert inbound is None
    else:
        assert inbound.content == content
        assert inbound.session_key == thread_session_key(ROOM, "$q1")


@pytest.mark.asyncio
async def test_media_file_name_is_not_a_prefix(make_channel):
    channel = make_channel(auto_thread_prefix="?")

    assert await receive(channel, message("$m1", "?.png", media=True)) is None


# ── messages that cannot be a thread root ─────────────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("relates_to", "target"),
    [
        ({"m.in_reply_to": {"event_id": "$old"}}, "$e1"),
        ({"rel_type": "m.replace", "event_id": "$original"}, "$original"),
    ],
)
async def test_reply_or_edit_gets_a_plain_reply(make_channel, relates_to, target):
    channel = make_channel()

    inbound = await receive(channel, message("$e1", mention=True, relates_to=relates_to))

    assert inbound.session_key == f"matrix:{ROOM}"
    [sent] = await answer(channel, inbound)
    assert sent["m.relates_to"] == {"m.in_reply_to": {"event_id": target}}
    assert await receive(channel, message("$f1", thread="$e1")) is None


# ── access rules and defaults ─────────────────────────────────────


@pytest.mark.asyncio
async def test_allow_from_still_applies_inside_a_joined_thread(make_channel):
    channel = make_channel(allow_from=[ALICE], auto_thread_prefix="!tutor")
    await receive(channel, message("$q1", mention=True))

    assert await receive(channel, message("$f1", sender=BOB, thread="$q1")) is None
    assert await receive(channel, message("$q2", "!tutor hi", sender=BOB)) is None


@pytest.mark.asyncio
async def test_room_allowlist_still_applies(make_channel):
    blocked = make_channel(group_policy="allowlist", group_allow_from=[])
    allowed = make_channel(group_policy="allowlist", group_allow_from=[ROOM])

    assert await receive(blocked, message("$q1", mention=True)) is None
    assert (await receive(allowed, message("$q1", mention=True))).session_key_override


@pytest.mark.asyncio
async def test_open_room_keeps_answering_unaddressed_messages_in_the_timeline(make_channel):
    channel = make_channel(group_policy="open")

    inbound = await receive(channel, message("$q1"))

    assert inbound.session_key == f"matrix:{ROOM}"
    [sent] = await answer(channel, inbound)
    assert "m.relates_to" not in sent


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("config", "where"),
    [
        ({"auto_thread_rooms": []}, room()),
        ({"auto_thread_rooms": ["!b:example.org"]}, room()),
        ({"auto_thread_rooms": ["*"]}, room(members=2)),
    ],
    ids=["default", "other-room", "direct-chat"],
)
async def test_rooms_without_the_option_are_unchanged(make_channel, tmp_path, config, where):
    channel = make_channel(auto_thread_prefix="!tutor", **config)

    top_level = await receive(channel, message("$q1", "!tutor hi", mention=True), where)
    threaded = await receive(channel, message("$f1", thread="$t", mention=True), where)

    assert top_level.content == "!tutor hi"
    assert top_level.metadata == {"room": "Study group", "event_id": "$q1"}
    assert top_level.session_key == threaded.session_key == f"matrix:{ROOM}"
    assert _thread_delivery_meta(threaded)["thread_root_event_id"] == "$t"
    assert not (tmp_path / "matrix").exists()


# ── server rejects the thread root ────────────────────────────────


@pytest.mark.asyncio
async def test_rejected_root_falls_back_to_one_plain_reply(make_channel):
    channel = make_channel(RoomSendError(INVALID_ROOT, "M_UNKNOWN"))
    inbound = await receive(channel, message("$q1", mention=True))

    rejected, retried = await answer(channel, inbound)

    assert rejected["m.relates_to"]["rel_type"] == "m.thread"
    assert retried["m.relates_to"] == {"m.in_reply_to": {"event_id": "$q1"}}
    assert retried["body"] == rejected["body"]
    # No such thread exists, so the bot must not claim to be in it.
    assert await receive(channel, message("$f1", thread="$q1")) is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error",
    [
        RoomSendError("You are not allowed to send", "M_FORBIDDEN"),
        RoomSendError("unknown error"),
        RoomSendError("Too many requests", "M_LIMIT_EXCEEDED"),
        TimeoutError(),
    ],
    ids=["forbidden", "ambiguous", "rate-limited", "timeout"],
)
async def test_other_failures_do_not_trigger_the_fallback(make_channel, error):
    channel = make_channel(error)
    inbound = await receive(channel, message("$q1", mention=True))

    with pytest.raises((RuntimeError, TimeoutError)):
        await answer(channel, inbound)

    assert len(channel.client.sent) == 1
    assert await receive(channel, message("$f1", thread="$q1")) is not None


@pytest.mark.asyncio
async def test_failed_fallback_is_reported_after_one_attempt(make_channel):
    channel = make_channel(
        RoomSendError(INVALID_ROOT, "M_UNKNOWN"), RoomSendError(INVALID_ROOT, "M_UNKNOWN")
    )
    inbound = await receive(channel, message("$q1", mention=True))

    with pytest.raises(RuntimeError):
        await answer(channel, inbound)

    assert len(channel.client.sent) == 2


@pytest.mark.asyncio
async def test_fallback_recognises_the_error_a_homeserver_returns(make_channel):
    """Run the real SDK against a server that answers the way Synapse does."""
    delivered: list[dict[str, Any]] = []

    async def handle(request: web.Request) -> web.Response:
        if "/send/" not in request.path:
            return web.json_response({})
        content = await request.json()
        if content["m.relates_to"].get("rel_type") == "m.thread":
            return web.json_response({"errcode": "M_UNKNOWN", "error": INVALID_ROOT}, status=400)
        delivered.append(content)
        return web.json_response({"event_id": "$sent"})

    app = web.Application()
    app.router.add_route("*", "/{path:.*}", handle)
    server = web.AppRunner(app)
    await server.setup()
    site = web.TCPSite(server, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    client = AsyncClient(f"http://127.0.0.1:{port}", user=BOT)
    client.access_token = "test-token"
    channel = make_channel()
    try:
        inbound = await receive(channel, message("$q1", mention=True))
        channel.client = client
        await channel.send(
            OutboundMessage(
                channel="matrix",
                chat_id=ROOM,
                content="answer",
                metadata=_thread_delivery_meta(inbound),
            )
        )
    finally:
        await client.close()
        await server.cleanup()

    assert [sent["m.relates_to"] for sent in delivered] == [{"m.in_reply_to": {"event_id": "$q1"}}]
