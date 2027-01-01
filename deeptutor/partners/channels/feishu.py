"""Feishu/Lark channel implementation using lark-oapi SDK with WebSocket long connection."""

import asyncio
import base64
from collections import OrderedDict
from dataclasses import dataclass, field
from http import HTTPStatus
import importlib.util
import inspect
import json
import os
import re
import shlex
import threading
from threading import Lock, local
import time
from typing import Any, Literal
import uuid

from loguru import logger
from pydantic import Field

from deeptutor.partners.bus.events import OutboundMessage
from deeptutor.partners.bus.queue import MessageBus
from deeptutor.partners.channels.base import BaseChannel, ChannelDeliveryError
from deeptutor.partners.channels.math_format import (
    cleanup_temp_files,
    prepare_im_math_message,
)
from deeptutor.partners.config.schema import DeliveryOverrides, StreamingSupport
from deeptutor.partners.helpers import split_markdown_table_row

FEISHU_AVAILABLE = importlib.util.find_spec("lark_oapi") is not None

_lark_worker_loop = local()
_lark_loop_install_lock = Lock()


class _LarkWorkerLoop:
    """Route the SDK's module-level loop to the current Feishu listener."""

    def __init__(self, fallback: asyncio.AbstractEventLoop) -> None:
        self._fallback = fallback

    def __getattr__(self, name: str) -> Any:
        loop = getattr(_lark_worker_loop, "loop", self._fallback)
        return getattr(loop, name)


def _card_aware_ws_client(base_client: type[Any], ws_module: Any) -> type[Any]:
    """Dispatch card callbacks skipped by supported lark-oapi WebSocket clients.

    The SDK's event dispatcher already understands card actions; older WS
    clients return before calling it. Keep the original CARD frame type when
    writing the callback response so Feishu can replace the clicked card.
    """

    class CardAwareClient(base_client):
        async def _handle_data_frame(self, frame: Any) -> None:
            message_type = ws_module._get_by_key(frame.headers, ws_module.HEADER_TYPE)
            if message_type != ws_module.MessageType.CARD.value:
                await super()._handle_data_frame(frame)
                return

            headers = frame.headers
            message_id = ws_module._get_by_key(headers, ws_module.HEADER_MESSAGE_ID)
            part_count = int(ws_module._get_by_key(headers, ws_module.HEADER_SUM))
            part_number = int(ws_module._get_by_key(headers, ws_module.HEADER_SEQ))
            payload = frame.payload
            if part_count > 1:
                payload = self._combine(message_id, part_count, part_number, payload)
                if payload is None:
                    return

            response = ws_module.Response(code=HTTPStatus.OK)
            try:
                started = time.monotonic()
                result = self._event_handler.do_without_validation(payload)
                elapsed_ms = round((time.monotonic() - started) * 1000)
                header = headers.add()
                header.key = ws_module.HEADER_BIZ_RT
                header.value = str(elapsed_ms)
                if result is not None:
                    response.data = base64.b64encode(
                        ws_module.JSON.marshal(result).encode(ws_module.UTF_8)
                    )
            except Exception:
                logger.exception("Feishu card callback failed (message_id={})", message_id)
                response = ws_module.Response(code=HTTPStatus.INTERNAL_SERVER_ERROR)

            frame.payload = ws_module.JSON.marshal(response).encode(ws_module.UTF_8)
            await self._write_message(frame.SerializeToString())

    return CardAwareClient


# Message type display mapping
MSG_TYPE_MAP = {
    "image": "[image]",
    "audio": "[audio]",
    "file": "[file]",
    "sticker": "[sticker]",
}


def _extract_share_card_content(content_json: dict, msg_type: str) -> str:
    """Extract text representation from share cards and interactive messages."""
    parts = []

    if msg_type == "share_chat":
        parts.append(f"[shared chat: {content_json.get('chat_id', '')}]")
    elif msg_type == "share_user":
        parts.append(f"[shared user: {content_json.get('user_id', '')}]")
    elif msg_type == "interactive":
        parts.extend(_extract_interactive_content(content_json))
    elif msg_type == "share_calendar_event":
        parts.append(f"[shared calendar event: {content_json.get('event_key', '')}]")
    elif msg_type == "system":
        parts.append("[system message]")
    elif msg_type == "merge_forward":
        parts.append("[merged forward messages]")

    return "\n".join(parts) if parts else f"[{msg_type}]"


def _extract_interactive_content(content: dict) -> list[str]:
    """Recursively extract text and links from interactive card content."""
    parts = []

    if isinstance(content, str):
        try:
            content = json.loads(content)
        except (json.JSONDecodeError, TypeError):
            return [content] if content.strip() else []

    if not isinstance(content, dict):
        return parts

    if "title" in content:
        title = content["title"]
        if isinstance(title, dict):
            title_content = title.get("content", "") or title.get("text", "")
            if title_content:
                parts.append(f"title: {title_content}")
        elif isinstance(title, str):
            parts.append(f"title: {title}")

    for elements in (
        content.get("elements", []) if isinstance(content.get("elements"), list) else []
    ):
        for element in elements:
            parts.extend(_extract_element_content(element))

    card = content.get("card", {})
    if card:
        parts.extend(_extract_interactive_content(card))

    header = content.get("header", {})
    if header:
        header_title = header.get("title", {})
        if isinstance(header_title, dict):
            header_text = header_title.get("content", "") or header_title.get("text", "")
            if header_text:
                parts.append(f"title: {header_text}")

    return parts


def _extract_element_content(element: dict) -> list[str]:
    """Extract content from a single card element."""
    parts = []

    if not isinstance(element, dict):
        return parts

    tag = element.get("tag", "")

    if tag in ("markdown", "lark_md"):
        content = element.get("content", "")
        if content:
            parts.append(content)

    elif tag == "div":
        text = element.get("text", {})
        if isinstance(text, dict):
            text_content = text.get("content", "") or text.get("text", "")
            if text_content:
                parts.append(text_content)
        elif isinstance(text, str):
            parts.append(text)
        for field in element.get("fields", []):
            if isinstance(field, dict):
                field_text = field.get("text", {})
                if isinstance(field_text, dict):
                    c = field_text.get("content", "")
                    if c:
                        parts.append(c)

    elif tag == "a":
        href = element.get("href", "")
        text = element.get("text", "")
        if href:
            parts.append(f"link: {href}")
        if text:
            parts.append(text)

    elif tag == "button":
        text = element.get("text", {})
        if isinstance(text, dict):
            c = text.get("content", "")
            if c:
                parts.append(c)
        url = element.get("url", "") or element.get("multi_url", {}).get("url", "")
        if url:
            parts.append(f"link: {url}")

    elif tag == "img":
        alt = element.get("alt", {})
        parts.append(alt.get("content", "[image]") if isinstance(alt, dict) else "[image]")

    elif tag == "note":
        for ne in element.get("elements", []):
            parts.extend(_extract_element_content(ne))

    elif tag == "column_set":
        for col in element.get("columns", []):
            for ce in col.get("elements", []):
                parts.extend(_extract_element_content(ce))

    elif tag == "plain_text":
        content = element.get("content", "")
        if content:
            parts.append(content)

    else:
        for ne in element.get("elements", []):
            parts.extend(_extract_element_content(ne))

    return parts


def _extract_post_content(content_json: dict) -> tuple[str, list[str]]:
    """Extract text and image keys from Feishu post (rich text) message.

    Handles three payload shapes:
    - Direct:    {"title": "...", "content": [[...]]}
    - Localized: {"zh_cn": {"title": "...", "content": [...]}}
    - Wrapped:   {"post": {"zh_cn": {"title": "...", "content": [...]}}}
    """

    def _parse_block(block: dict) -> tuple[str | None, list[str]]:
        if not isinstance(block, dict) or not isinstance(block.get("content"), list):
            return None, []
        texts, images = [], []
        if title := block.get("title"):
            texts.append(title)
        for row in block["content"]:
            if not isinstance(row, list):
                continue
            for el in row:
                if not isinstance(el, dict):
                    continue
                tag = el.get("tag")
                if tag in ("text", "a"):
                    texts.append(el.get("text", ""))
                elif tag == "at":
                    texts.append(f"@{el.get('user_name', 'user')}")
                elif tag == "img" and (key := el.get("image_key")):
                    images.append(key)
        return (" ".join(texts).strip() or None), images

    # Unwrap optional {"post": ...} envelope
    root = content_json
    if isinstance(root, dict) and isinstance(root.get("post"), dict):
        root = root["post"]
    if not isinstance(root, dict):
        return "", []

    # Direct format
    if "content" in root:
        text, imgs = _parse_block(root)
        if text or imgs:
            return text or "", imgs

    # Localized: prefer known locales, then fall back to any dict child
    for key in ("zh_cn", "en_us", "ja_jp"):
        if key in root:
            text, imgs = _parse_block(root[key])
            if text or imgs:
                return text or "", imgs
    for val in root.values():
        if isinstance(val, dict):
            text, imgs = _parse_block(val)
            if text or imgs:
                return text or "", imgs

    return "", []


def _extract_post_text(content_json: dict) -> str:
    """Extract plain text from Feishu post (rich text) message content.

    Legacy wrapper for _extract_post_content, returns only text.
    """
    text, _ = _extract_post_content(content_json)
    return text


async def _shutdown_ws_client(client: Any, ws_loop: asyncio.AbstractEventLoop) -> None:
    """Cancel the SDK WebSocket client's tasks and close its connection.

    ``lark.ws.Client`` has no ``stop()``: its ``start()`` ends in a module-level
    ``_select()`` that never returns, so a reloaded or disabled channel used to
    keep a live connection receiving events under a closed-over channel object.
    Cancelling the loop's tasks makes ``start()`` return to the listener thread.
    """
    for task in asyncio.all_tasks(ws_loop):
        if task is not asyncio.current_task() and not task.done():
            task.cancel()
    conn = getattr(client, "_conn", None)
    if conn is None:
        return
    try:
        await conn.close()
    except Exception as e:  # noqa: BLE001 - teardown is best effort
        logger.debug("Error closing Feishu WebSocket connection: {}", e)


class FeishuConfig(DeliveryOverrides, StreamingSupport):
    """Feishu/Lark channel configuration using WebSocket long connection."""

    enabled: bool = False
    app_id: str = ""
    app_secret: str = ""
    domain: Literal["feishu", "lark"] = "feishu"
    encrypt_key: str = ""
    verification_token: str = ""
    allow_from: list[str] = Field(default_factory=list)
    react_emoji: str = "THUMBSUP"
    group_policy: Literal["open", "mention"] = "mention"

    # A pure image message cannot @mention the bot, so in "mention" mode
    # it is dropped before content parsing. Channels whose group exists
    # for photographed homework (#1244) can opt in to treating
    # image-only group messages as addressed to the bot. Off by default:
    # every other unmentioned group message stays ignored either way.
    group_image_messages: bool = Field(
        default=False,
        description=(
            "In mention mode, also accept image-only group messages (they cannot @mention the bot)."
        ),
    )

    # Group chats keep the bot's answer (and its narration/progress) threaded
    # under the triggering message so one chatty turn does not flood the main
    # timeline. A p2p chat has no such problem — there a thread is just a panel
    # the reader has to open — so p2p always gets a plain reply, whatever this
    # is set to.
    reply_in_thread: bool = Field(
        default=True,
        description=(
            "Deliver group-chat replies inside the message's thread; "
            "single chats always get a plain reply."
        ),
    )

    # Reasoning output never reaches a channel, so a thinking-heavy turn shows
    # nothing until the first answer token. The notice is a short message
    # ("🤔 正在思考…") that is deleted again as soon as the answer starts.
    thinking_notice: bool = Field(
        default=True,
        description=(
            "Post a brief 'thinking…' notice while the model reasons, removed "
            "once the answer starts arriving."
        ),
    )

    # CardKit renders streamed text with a client-side typewriter effect whose
    # pace comes from ``streaming_config``. The platform defaults (1 character
    # per 70 ms ≈ 14 chars/s) sit far below an LLM's output rate, so the card
    # kept typing long after the turn had finished. Keep the pace ahead of the
    # model; set either value to 0 to fall back to the platform defaults.
    # https://open.feishu.cn/document/cardkit-v1/streaming-updates-openapi-overview
    stream_print_frequency_ms: int = Field(default=30, ge=0, le=2000)
    stream_print_step: int = Field(default=6, ge=0, le=500)
    stream_print_strategy: Literal["fast", "delay"] = "fast"


_STREAM_ELEMENT_ID = "streaming_md"


@dataclass
class _FeishuStreamBuf:
    """Per-chat streaming accumulator using CardKit streaming API."""

    text: str = ""
    card_id: str | None = None
    sequence: int = 0
    last_edit: float = 0.0
    stream_id: str | None = None
    reply_to_message_id: str | None = None
    # When the first delta of this segment arrived, so the card's live/closed
    # logs can show how far behind the reader the stream actually ran.
    started_at: float = field(default_factory=time.monotonic)
    updates: int = 0
    # Card creation failures used to be retried on *every* delta (two blocking
    # API calls each, no backoff), which turned a reply into a slow dribble.
    # Count them and give up on live streaming for the segment instead.
    create_failures: int = 0
    stream_disabled: bool = False


@dataclass
class _ModelPicker:
    """Server-owned model choices; card button values contain only an index."""

    sender_id: str
    providers: list[dict[str, Any]]
    options: list[dict[str, Any]]
    current: dict[str, str]
    created_at: float
    pending: bool = False
    pending_index: int | None = None


class FeishuChannel(BaseChannel):
    """
    Feishu/Lark channel using WebSocket long connection.

    Uses WebSocket to receive events - no public IP or webhook required.

    Requires:
    - App ID and App Secret from Feishu Open Platform
    - Bot capability enabled
    - Event subscription enabled (im.message.receive_v1)
    """

    name = "feishu"
    display_name = "Feishu"

    # One CardKit content update costs a round trip (~0.5s on a warm
    # connection, ~2s cold). Coalescing already sends the full text each time,
    # so a slower cadence keeps the serial outbound lane ahead of the model
    # instead of queueing updates behind it.
    _STREAM_EDIT_INTERVAL = 1.0
    _STREAM_CREATE_RETRY_INTERVAL = 3.0  # min seconds between card-creation retries
    _MAX_STREAM_CREATE_FAILURES = 3  # then fall back to buffered delivery
    _MAX_THINKING_NOTICES = 50  # notices awaiting their answer, per channel
    _MAX_CONFIRMED_STREAMS = 1000
    _WORKING_REACTION_TTL = 60 * 60
    _MAX_WORKING_REACTIONS = 1000
    _REACTION_DELETE_RETRY_DELAYS = (0.15, 0.5)
    _REACTION_LATE_RETRY_DELAYS = (0, 5, 30, 120)
    _MODEL_PAGE_SIZE = 6
    _MODEL_PICKER_TTL = 60 * 60
    _MAX_MODEL_PICKERS = 100
    _WS_SHUTDOWN_TIMEOUT = 3.0

    @classmethod
    def default_config(cls) -> dict[str, Any]:
        return FeishuConfig().model_dump(by_alias=True)

    def __init__(self, config: Any, bus: MessageBus):
        if isinstance(config, dict):
            config = FeishuConfig.model_validate(config)
        super().__init__(config, bus)
        self.config: FeishuConfig = config
        self._client: Any = None
        self._ws_client: Any = None
        self._ws_thread: threading.Thread | None = None
        self._ws_loop: asyncio.AbstractEventLoop | None = None
        self._processed_message_ids: OrderedDict[str, None] = OrderedDict()  # Ordered dedup cache
        self._stream_bufs: dict[str, _FeishuStreamBuf] = {}
        self._confirmed_streams: OrderedDict[str, None] = OrderedDict()
        self._working_reactions: OrderedDict[str, tuple[str, float]] = OrderedDict()
        self._reaction_cleanup_tasks: dict[tuple[str, str], asyncio.Task[None]] = {}
        self._reaction_expiry_tasks: dict[str, asyncio.Task[None]] = {}
        self._model_pickers: OrderedDict[str, _ModelPicker] = OrderedDict()
        # chat_id → message id of the "thinking…" notice awaiting an answer.
        self._thinking_notices: OrderedDict[str, str] = OrderedDict()
        self._model_picker_lock = Lock()
        self._loop: asyncio.AbstractEventLoop | None = None

    @staticmethod
    def _stream_key(chat_id: str, metadata: dict[str, Any] | None = None) -> str:
        """Scope streaming buffers to the stream segment when available."""
        meta = metadata or {}
        return str(meta.get("_stream_id") or chat_id)

    def _confirm_stream_delivery(self, stream_key: str) -> None:
        self._confirmed_streams[stream_key] = None
        self._confirmed_streams.move_to_end(stream_key)
        while len(self._confirmed_streams) > self._MAX_CONFIRMED_STREAMS:
            self._confirmed_streams.popitem(last=False)

    def consume_stream_delivery(self, metadata: dict[str, Any]) -> bool:
        """Confirm the final card reached Feishu before suppressing plain text."""
        stream_id = str(metadata.get("_stream_id") or "")
        if stream_id and stream_id in self._confirmed_streams:
            self._confirmed_streams.pop(stream_id)
            return True
        return False

    @staticmethod
    def _register_optional_event(builder: Any, method_name: str, handler: Any) -> Any:
        """Register an event handler only when the SDK supports it."""
        method = getattr(builder, method_name, None)
        return method(handler) if callable(method) else builder

    async def start(self) -> None:
        """Start the Feishu bot with WebSocket long connection."""
        if not FEISHU_AVAILABLE:
            logger.error("Feishu SDK not installed. Run: pip install lark-oapi")
            self.set_setup_state(
                "unavailable",
                message="Required channel dependency is not installed on this server.",
            )
            return

        if not self.config.app_id or not self.config.app_secret:
            logger.error("Feishu app_id and app_secret not configured")
            self.set_setup_state(
                "action_required",
                message=(
                    "Required fields are missing. Complete the channel configuration "
                    "and save again."
                ),
            )
            return

        import lark_oapi as lark
        from lark_oapi.core.const import FEISHU_DOMAIN, LARK_DOMAIN

        from deeptutor.partners.channels.lark_http import install_keep_alive

        # Every sync call would otherwise open a new connection (DNS + TCP +
        # TLS ≈ 2s per call on a remote host), which the serial outbound lane
        # pays per message. Verified before it is installed.
        if not install_keep_alive():
            logger.warning(
                "Feishu keep-alive HTTP transport unavailable; every API call "
                "will pay a fresh connection"
            )

        ws_module = lark.ws.client

        self._running = True
        self._loop = asyncio.get_running_loop()
        sdk_domain = LARK_DOMAIN if self.config.domain == "lark" else FEISHU_DOMAIN

        # Create Lark client for sending messages
        self._client = (
            lark.Client.builder()
            .app_id(self.config.app_id)
            .app_secret(self.config.app_secret)
            .domain(sdk_domain)
            .log_level(lark.LogLevel.INFO)
            .build()
        )
        builder = lark.EventDispatcherHandler.builder(
            self.config.encrypt_key or "",
            self.config.verification_token or "",
        ).register_p2_im_message_receive_v1(self._on_message_sync)
        builder = self._register_optional_event(
            builder, "register_p2_im_message_reaction_created_v1", self._on_reaction_created
        )
        builder = self._register_optional_event(
            builder, "register_p2_im_message_message_read_v1", self._on_message_read
        )
        builder = self._register_optional_event(
            builder,
            "register_p2_im_chat_access_event_bot_p2p_chat_entered_v1",
            self._on_bot_p2p_chat_entered,
        )
        builder = self._register_optional_event(
            builder, "register_p2_card_action_trigger", self._on_card_action_sync
        )
        event_handler = builder.build()

        # The supported SDK's WS client drops CARD frames before its callback
        # dispatcher runs. Route those frames while preserving the SDK's normal
        # EVENT path and response envelope.
        ws_client_cls = _card_aware_ws_client(lark.ws.Client, ws_module)
        ws_kwargs: dict[str, Any] = {
            "event_handler": event_handler,
            "log_level": lark.LogLevel.INFO,
            "domain": sdk_domain,
        }
        # extra_ua_tags was added after the minimum supported SDK version.
        if "extra_ua_tags" in inspect.signature(lark.ws.Client.__init__).parameters:
            ws_kwargs["extra_ua_tags"] = ["channel"]
        self._ws_client = ws_client_cls(
            self.config.app_id,
            self.config.app_secret,
            **ws_kwargs,
        )

        # lark-oapi reads its module-level loop in start() and in its receive
        # tasks. Replacing it with a raw loop makes concurrent channels race.
        def run_ws():
            ws_loop = asyncio.new_event_loop()
            asyncio.set_event_loop(ws_loop)
            self._ws_loop = ws_loop
            with _lark_loop_install_lock:
                if not isinstance(ws_module.loop, _LarkWorkerLoop):
                    ws_module.loop = _LarkWorkerLoop(ws_module.loop)
            _lark_worker_loop.loop = ws_loop
            ws_client = self._ws_client
            try:
                while self._running:
                    try:
                        self.set_setup_state("connecting")
                        ws_client.start()
                    except asyncio.CancelledError:
                        break
                    except Exception as e:
                        logger.warning("Feishu WebSocket error: {}", e)
                        self.set_setup_state(
                            "error",
                            message="Channel connection failed; the listener will retry.",
                        )
                    if self._running:
                        time.sleep(5)
            finally:
                # ``start()`` leaves ping/receive tasks pending; close them and
                # the socket before the loop dies so Feishu sees this listener
                # go away instead of keeping a zombie connection.
                try:
                    ws_loop.run_until_complete(_shutdown_ws_client(ws_client, ws_loop))
                except Exception as e:  # noqa: BLE001 - teardown is best effort
                    logger.debug("Error shutting down Feishu WebSocket: {}", e)
                self._ws_loop = None
                del _lark_worker_loop.loop
                ws_loop.close()

        self._ws_thread = threading.Thread(target=run_ws, daemon=True)
        self._ws_thread.start()

        logger.info("Feishu bot started with WebSocket long connection")
        logger.info("No public IP required - using WebSocket to receive events")
        self.set_setup_state("running")

        # Keep running until stopped
        while self._running:
            await asyncio.sleep(1)

    def _request_ws_shutdown(self) -> None:
        """Ask the listener thread's WebSocket client to drop its connection.

        Safe to call from any thread; the SDK's ``start()`` returns once its
        tasks are cancelled, which lets ``run_ws`` finish and close the socket.
        """
        ws_loop = self._ws_loop
        ws_client = self._ws_client
        if ws_loop is None or ws_client is None or ws_loop.is_closed():
            return
        try:
            ws_loop.call_soon_threadsafe(
                lambda: ws_loop.create_task(_shutdown_ws_client(ws_client, ws_loop))
            )
        except RuntimeError:
            return

    async def stop(self) -> None:
        """
        Stop the Feishu bot and release its WebSocket long connection.

        Notice: lark.ws.Client does not expose stop; the listener loop is ended
        by cancelling the SDK's pending tasks and closing its connection, so a
        reload does not leave a second listener subscribed to the same app.

        Reference: https://github.com/larksuite/oapi-sdk-python/blob/v2_main/lark_oapi/ws/client.py#L86
        """
        self._running = False
        self._request_ws_shutdown()
        thread = self._ws_thread
        if thread is not None and thread.is_alive():
            loop = asyncio.get_running_loop()
            await loop.run_in_executor(None, thread.join, self._WS_SHUTDOWN_TIMEOUT)
            if thread.is_alive():
                logger.warning(
                    "Feishu WebSocket listener still running after {}s",
                    self._WS_SHUTDOWN_TIMEOUT,
                )
        self._ws_thread = None
        self._ws_client = None
        self._confirmed_streams.clear()
        cleanup_tasks = [
            *self._reaction_cleanup_tasks.values(),
            *self._reaction_expiry_tasks.values(),
        ]
        for task in cleanup_tasks:
            task.cancel()
        if cleanup_tasks:
            await asyncio.gather(*cleanup_tasks, return_exceptions=True)
        self._reaction_cleanup_tasks.clear()
        self._reaction_expiry_tasks.clear()
        self._working_reactions.clear()
        with self._model_picker_lock:
            self._model_pickers.clear()
        logger.info("Feishu bot stopped")

    def _is_bot_mentioned(self, message: Any) -> bool:
        """Check if the bot is @mentioned in the message."""
        raw_content = message.content or ""
        if "@_all" in raw_content:
            return True

        for mention in getattr(message, "mentions", None) or []:
            mid = getattr(mention, "id", None)
            if not mid:
                continue
            # Bot mentions have no user_id (None or "") but a valid open_id
            if not getattr(mid, "user_id", None) and (
                getattr(mid, "open_id", None) or ""
            ).startswith("ou_"):
                return True
        return False

    def _is_group_message_for_bot(self, message: Any) -> bool:
        """Allow group messages when policy is open or bot is @mentioned.

        With ``group_image_messages`` opted in, image-only messages also
        count as addressed to the bot: they carry no text, so there is
        nothing to @mention with (#1244).
        """
        if self.config.group_policy == "open":
            return True
        if self._is_bot_mentioned(message):
            return True
        return bool(
            getattr(self.config, "group_image_messages", False)
            and getattr(message, "message_type", None) == "image"
        )

    def _add_reaction_sync(self, message_id: str, emoji_type: str) -> str | None:
        """Sync helper for adding reaction (runs in thread pool)."""
        from lark_oapi.api.im.v1 import (
            CreateMessageReactionRequest,
            CreateMessageReactionRequestBody,
            Emoji,
        )

        try:
            request = (
                CreateMessageReactionRequest.builder()
                .message_id(message_id)
                .request_body(
                    CreateMessageReactionRequestBody.builder()
                    .reaction_type(Emoji.builder().emoji_type(emoji_type).build())
                    .build()
                )
                .build()
            )

            response = self._client.im.v1.message_reaction.create(request)

            if not response.success():
                logger.warning(
                    "Failed to add reaction: code={}, msg={}", response.code, response.msg
                )
            else:
                logger.debug("Added {} reaction to message {}", emoji_type, message_id)
                reaction_id = getattr(getattr(response, "data", None), "reaction_id", None)
                return reaction_id if isinstance(reaction_id, str) and reaction_id else None
        except Exception as e:
            logger.warning("Error adding reaction: {}", e)
        return None

    def _prune_working_reactions(self) -> list[tuple[str, tuple[str, float]]]:
        """Bound receipts for turns that never produce a deliverable answer."""
        now = time.monotonic()
        expired: list[tuple[str, tuple[str, float]]] = []
        while self._working_reactions:
            _, (_, created_at) = next(iter(self._working_reactions.items()))
            if (
                len(self._working_reactions) <= self._MAX_WORKING_REACTIONS
                and now - created_at < self._WORKING_REACTION_TTL
            ):
                break
            message_id, receipt = self._working_reactions.popitem(last=False)
            expiry_task = self._reaction_expiry_tasks.pop(message_id, None)
            if expiry_task:
                expiry_task.cancel()
            expired.append((message_id, receipt))
        return expired

    def _remove_reaction_sync(self, message_id: str, reaction_id: str) -> bool:
        from lark_oapi.api.im.v1 import DeleteMessageReactionRequest

        try:
            request = (
                DeleteMessageReactionRequest.builder()
                .message_id(message_id)
                .reaction_id(reaction_id)
                .build()
            )
            response = self._client.im.v1.message_reaction.delete(request)
            if response.success():
                return True
            logger.warning(
                "Failed to remove Feishu working reaction: code={}, msg={}",
                response.code,
                response.msg,
            )
        except Exception as e:
            logger.warning("Error removing Feishu working reaction: {}", e)
        return False

    async def _delete_reaction(self, message_id: str, reaction_id: str) -> bool:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, self._remove_reaction_sync, message_id, reaction_id)

    def _clear_reaction_receipt(self, message_id: str, receipt: tuple[str, float]) -> None:
        if self._working_reactions.get(message_id) != receipt:
            return
        self._working_reactions.pop(message_id, None)
        expiry_task = self._reaction_expiry_tasks.pop(message_id, None)
        if expiry_task and expiry_task is not asyncio.current_task():
            expiry_task.cancel()

    def _schedule_reaction_expiry(self, message_id: str, receipt: tuple[str, float]) -> None:
        async def expire() -> None:
            try:
                await asyncio.sleep(self._WORKING_REACTION_TTL)
                if self._working_reactions.get(message_id) == receipt:
                    await self._finish_reaction(message_id)
            finally:
                if self._reaction_expiry_tasks.get(message_id) is asyncio.current_task():
                    self._reaction_expiry_tasks.pop(message_id, None)

        self._reaction_expiry_tasks[message_id] = asyncio.create_task(expire())

    def _schedule_reaction_cleanup(self, message_id: str, receipt: tuple[str, float]) -> None:
        key = (message_id, receipt[0])
        if key in self._reaction_cleanup_tasks:
            return

        async def retry() -> None:
            try:
                for delay in self._REACTION_LATE_RETRY_DELAYS:
                    if delay:
                        await asyncio.sleep(delay)
                    if not self._client:
                        return
                    if await self._delete_reaction(*key):
                        self._clear_reaction_receipt(message_id, receipt)
                        return
            finally:
                self._reaction_cleanup_tasks.pop(key, None)

        self._reaction_cleanup_tasks[key] = asyncio.create_task(retry())

    async def _finish_reaction(self, message_id: str) -> None:
        receipt = self._working_reactions.get(message_id)
        if not receipt or not self._client:
            return
        reaction_id, _ = receipt
        for delay in (0, *self._REACTION_DELETE_RETRY_DELAYS):
            if delay:
                await asyncio.sleep(delay)
            if await self._delete_reaction(message_id, reaction_id):
                self._clear_reaction_receipt(message_id, receipt)
                return
        self._schedule_reaction_cleanup(message_id, receipt)

    async def _add_reaction(self, message_id: str, emoji_type: str = "THUMBSUP") -> None:
        """
        Add a reaction emoji to a message (non-blocking).

        Common emoji types: THUMBSUP, OK, EYES, DONE, OnIt, HEART
        """
        if not self._client:
            return

        loop = asyncio.get_running_loop()
        reaction_id = await loop.run_in_executor(
            None, self._add_reaction_sync, message_id, emoji_type
        )
        if reaction_id:
            previous = self._working_reactions.get(message_id)
            if previous:
                previous_expiry = self._reaction_expiry_tasks.pop(message_id, None)
                if previous_expiry:
                    previous_expiry.cancel()
                self._schedule_reaction_cleanup(message_id, previous)
            receipt = (reaction_id, time.monotonic())
            self._working_reactions[message_id] = receipt
            self._schedule_reaction_expiry(message_id, receipt)
            for old_message_id, old_receipt in self._prune_working_reactions():
                self._schedule_reaction_cleanup(old_message_id, old_receipt)

    # Regex to match markdown tables (header + separator + data rows)
    _TABLE_RE = re.compile(
        r"((?:^[ \t]*\|.+\|[ \t]*\n)(?:^[ \t]*\|[-:\s|]+\|[ \t]*\n)(?:^[ \t]*\|.+\|[ \t]*\n?)+)",
        re.MULTILINE,
    )

    _HEADING_RE = re.compile(r"^(#{1,6})\s+(.+)$", re.MULTILINE)

    _CODE_BLOCK_RE = re.compile(r"(```[\s\S]*?```)", re.MULTILINE)

    @staticmethod
    def _parse_md_table(table_text: str) -> dict | None:
        """Parse a markdown table into a Feishu table element."""
        lines = [_line.strip() for _line in table_text.strip().split("\n") if _line.strip()]
        if len(lines) < 3:
            return None

        headers = split_markdown_table_row(lines[0])
        rows = [split_markdown_table_row(_line) for _line in lines[2:]]
        columns = [
            {"tag": "column", "name": f"c{i}", "display_name": h, "width": "auto"}
            for i, h in enumerate(headers)
        ]
        return {
            "tag": "table",
            "page_size": len(rows) + 1,
            "columns": columns,
            "rows": [
                {f"c{i}": r[i] if i < len(r) else "" for i in range(len(headers))} for r in rows
            ],
        }

    def _build_card_elements(self, content: str) -> list[dict]:
        """Split content into div/markdown + table elements for Feishu card."""
        elements, last_end = [], 0
        for m in self._TABLE_RE.finditer(content):
            before = content[last_end : m.start()]
            if before.strip():
                elements.extend(self._split_headings(before))
            elements.append(
                self._parse_md_table(m.group(1)) or {"tag": "markdown", "content": m.group(1)}
            )
            last_end = m.end()
        remaining = content[last_end:]
        if remaining.strip():
            elements.extend(self._split_headings(remaining))
        return elements or [{"tag": "markdown", "content": content}]

    @staticmethod
    def _split_elements_by_table_limit(
        elements: list[dict], max_tables: int = 1
    ) -> list[list[dict]]:
        """Split card elements into groups with at most *max_tables* table elements each.

        Feishu cards have a hard limit of one table per card (API error 11310).
        When the rendered content contains multiple markdown tables each table is
        placed in a separate card message so every table reaches the user.
        """
        if not elements:
            return [[]]
        groups: list[list[dict]] = []
        current: list[dict] = []
        table_count = 0
        for el in elements:
            if el.get("tag") == "table":
                if table_count >= max_tables:
                    if current:
                        groups.append(current)
                    current = []
                    table_count = 0
                current.append(el)
                table_count += 1
            else:
                current.append(el)
        if current:
            groups.append(current)
        return groups or [[]]

    def _split_headings(self, content: str) -> list[dict]:
        """Split content by headings, converting headings to div elements."""
        protected = content
        code_blocks: list[str] = []
        for m in self._CODE_BLOCK_RE.finditer(content):
            code_blocks.append(m.group(1))
            protected = protected.replace(m.group(1), f"\x00CODE{len(code_blocks) - 1}\x00", 1)

        elements: list[dict[str, Any]] = []
        last_end = 0
        for m in self._HEADING_RE.finditer(protected):
            before = protected[last_end : m.start()].strip()
            if before:
                elements.append({"tag": "markdown", "content": before})
            text = m.group(2).strip()
            elements.append(
                {
                    "tag": "div",
                    "text": {
                        "tag": "lark_md",
                        "content": f"**{text}**",
                    },
                }
            )
            last_end = m.end()
        remaining = protected[last_end:].strip()
        if remaining:
            elements.append({"tag": "markdown", "content": remaining})

        for i, cb in enumerate(code_blocks):
            for el in elements:
                if el.get("tag") == "markdown":
                    el["content"] = el["content"].replace(f"\x00CODE{i}\x00", cb)

        return elements or [{"tag": "markdown", "content": content}]

    # ── Smart format detection ──────────────────────────────────────────
    # Patterns that indicate "complex" markdown needing card rendering
    _COMPLEX_MD_RE = re.compile(
        r"```"  # fenced code block
        r"|^\|.+\|.*\n\s*\|[-:\s|]+\|"  # markdown table (header + separator)
        r"|^#{1,6}\s+",  # headings
        re.MULTILINE,
    )

    # Simple markdown patterns (bold, italic, strikethrough)
    _SIMPLE_MD_RE = re.compile(
        r"\*\*.+?\*\*"  # **bold**
        r"|__.+?__"  # __bold__
        r"|(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)"  # *italic* (single *)
        r"|~~.+?~~",  # ~~strikethrough~~
        re.DOTALL,
    )

    # Markdown link: [text](url)
    _MD_LINK_RE = re.compile(r"\[([^\]]+)\]\((https?://[^\)]+)\)")

    # Unordered list items
    _LIST_RE = re.compile(r"^[\s]*[-*+]\s+", re.MULTILINE)

    # Ordered list items
    _OLIST_RE = re.compile(r"^[\s]*\d+\.\s+", re.MULTILINE)

    # Max length for plain text format
    _TEXT_MAX_LEN = 200

    # Max length for post (rich text) format; beyond this, use card
    _POST_MAX_LEN = 2000

    @classmethod
    def _detect_msg_format(cls, content: str) -> str:
        """Determine the optimal Feishu message format for *content*.

        Returns one of:
        - ``"text"``        – plain text, short and no markdown
        - ``"post"``        – rich text (links only, moderate length)
        - ``"interactive"`` – card with full markdown rendering
        """
        stripped = content.strip()

        # Complex markdown (code blocks, tables, headings) → always card
        if cls._COMPLEX_MD_RE.search(stripped):
            return "interactive"

        # Long content → card (better readability with card layout)
        if len(stripped) > cls._POST_MAX_LEN:
            return "interactive"

        # Has bold/italic/strikethrough → card (post format can't render these)
        if cls._SIMPLE_MD_RE.search(stripped):
            return "interactive"

        # Has list items → card (post format can't render list bullets well)
        if cls._LIST_RE.search(stripped) or cls._OLIST_RE.search(stripped):
            return "interactive"

        # Has links → post format (supports <a> tags)
        if cls._MD_LINK_RE.search(stripped):
            return "post"

        # Short plain text → text format
        if len(stripped) <= cls._TEXT_MAX_LEN:
            return "text"

        # Medium plain text without any formatting → post format
        return "post"

    @classmethod
    def _markdown_to_post(cls, content: str) -> str:
        """Convert markdown content to Feishu post message JSON.

        Handles links ``[text](url)`` as ``a`` tags; everything else as ``text`` tags.
        Each line becomes a paragraph (row) in the post body.
        """
        lines = content.strip().split("\n")
        paragraphs: list[list[dict]] = []

        for line in lines:
            elements: list[dict] = []
            last_end = 0

            for m in cls._MD_LINK_RE.finditer(line):
                # Text before this link
                before = line[last_end : m.start()]
                if before:
                    elements.append({"tag": "text", "text": before})
                elements.append(
                    {
                        "tag": "a",
                        "text": m.group(1),
                        "href": m.group(2),
                    }
                )
                last_end = m.end()

            # Remaining text after last link
            remaining = line[last_end:]
            if remaining:
                elements.append({"tag": "text", "text": remaining})

            # Empty line → empty paragraph for spacing
            if not elements:
                elements.append({"tag": "text", "text": ""})

            paragraphs.append(elements)

        post_body = {
            "zh_cn": {
                "content": paragraphs,
            }
        }
        return json.dumps(post_body, ensure_ascii=False)

    _IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".ico", ".tiff", ".tif"}
    _AUDIO_EXTS = {".opus"}
    _VIDEO_EXTS = {".mp4", ".mov", ".avi"}
    _FILE_TYPE_MAP = {
        ".opus": "opus",
        ".mp4": "mp4",
        ".pdf": "pdf",
        ".doc": "doc",
        ".docx": "doc",
        ".xls": "xls",
        ".xlsx": "xls",
        ".ppt": "ppt",
        ".pptx": "ppt",
    }

    def _upload_image_sync(self, file_path: str) -> str | None:
        """Upload an image to Feishu and return the image_key."""
        from lark_oapi.api.im.v1 import CreateImageRequest, CreateImageRequestBody

        try:
            with open(file_path, "rb") as f:
                request = (
                    CreateImageRequest.builder()
                    .request_body(
                        CreateImageRequestBody.builder().image_type("message").image(f).build()
                    )
                    .build()
                )
                response = self._client.im.v1.image.create(request)
                if response.success():
                    image_key = response.data.image_key
                    logger.debug("Uploaded image {}: {}", os.path.basename(file_path), image_key)
                    return image_key
                else:
                    logger.error(
                        "Failed to upload image: code={}, msg={}", response.code, response.msg
                    )
                    return None
        except Exception as e:
            logger.error("Error uploading image {}: {}", file_path, e)
            return None

    def _upload_file_sync(self, file_path: str) -> str | None:
        """Upload a file to Feishu and return the file_key."""
        from lark_oapi.api.im.v1 import CreateFileRequest, CreateFileRequestBody

        ext = os.path.splitext(file_path)[1].lower()
        file_type = self._FILE_TYPE_MAP.get(ext, "stream")
        file_name = os.path.basename(file_path)
        try:
            with open(file_path, "rb") as f:
                request = (
                    CreateFileRequest.builder()
                    .request_body(
                        CreateFileRequestBody.builder()
                        .file_type(file_type)
                        .file_name(file_name)
                        .file(f)
                        .build()
                    )
                    .build()
                )
                response = self._client.im.v1.file.create(request)
                if response.success():
                    file_key = response.data.file_key
                    logger.debug("Uploaded file {}: {}", file_name, file_key)
                    return file_key
                else:
                    logger.error(
                        "Failed to upload file: code={}, msg={}", response.code, response.msg
                    )
                    return None
        except Exception as e:
            logger.error("Error uploading file {}: {}", file_path, e)
            return None

    def _download_image_sync(
        self, message_id: str, image_key: str
    ) -> tuple[bytes | None, str | None]:
        """Download an image from Feishu message by message_id and image_key."""
        from lark_oapi.api.im.v1 import GetMessageResourceRequest

        try:
            request = (
                GetMessageResourceRequest.builder()
                .message_id(message_id)
                .file_key(image_key)
                .type("image")
                .build()
            )
            response = self._client.im.v1.message_resource.get(request)
            if response.success():
                file_data = response.file
                # GetMessageResourceRequest returns BytesIO, need to read bytes
                if hasattr(file_data, "read"):
                    file_data = file_data.read()
                return file_data, response.file_name
            else:
                logger.error(
                    "Failed to download image: code={}, msg={}", response.code, response.msg
                )
                return None, None
        except Exception as e:
            logger.error("Error downloading image {}: {}", image_key, e)
            return None, None

    def _download_file_sync(
        self, message_id: str, file_key: str, resource_type: str = "file"
    ) -> tuple[bytes | None, str | None]:
        """Download a file/audio/media from a Feishu message by message_id and file_key."""
        from lark_oapi.api.im.v1 import GetMessageResourceRequest

        # Feishu API only accepts 'image' or 'file' as type parameter
        # Convert 'audio' to 'file' for API compatibility
        if resource_type == "audio":
            resource_type = "file"

        try:
            request = (
                GetMessageResourceRequest.builder()
                .message_id(message_id)
                .file_key(file_key)
                .type(resource_type)
                .build()
            )
            response = self._client.im.v1.message_resource.get(request)
            if response.success():
                file_data = response.file
                if hasattr(file_data, "read"):
                    file_data = file_data.read()
                return file_data, response.file_name
            else:
                logger.error(
                    "Failed to download {}: code={}, msg={}",
                    resource_type,
                    response.code,
                    response.msg,
                )
                return None, None
        except Exception:
            logger.exception("Error downloading {} {}", resource_type, file_key)
            return None, None

    async def _download_and_save_media(
        self, msg_type: str, content_json: dict, message_id: str | None = None
    ) -> tuple[str | None, str]:
        """
        Download media from Feishu and save to local disk.

        Returns:
            (file_path, content_text) - file_path is None if download failed
        """
        loop = asyncio.get_running_loop()
        media_dir = self.media_dir()

        data, filename = None, None

        if msg_type == "image":
            image_key = content_json.get("image_key")
            if image_key and message_id:
                data, filename = await loop.run_in_executor(
                    None, self._download_image_sync, message_id, image_key
                )
                if not filename:
                    filename = f"{image_key[:16]}.jpg"

        elif msg_type in ("audio", "file", "media"):
            file_key = content_json.get("file_key")
            if file_key and message_id:
                data, filename = await loop.run_in_executor(
                    None, self._download_file_sync, message_id, file_key, msg_type
                )
                if not filename:
                    filename = file_key[:16]
                if msg_type == "audio" and not filename.endswith(".opus"):
                    filename = f"{filename}.opus"

        if data and filename:
            file_path = media_dir / filename
            file_path.write_bytes(data)
            logger.debug("Downloaded {} to {}", msg_type, file_path)
            return str(file_path), f"[{msg_type}: {filename}]"

        return None, f"[{msg_type}: download failed]"

    @staticmethod
    def _is_group_chat(receive_id: str) -> bool:
        """Group chats are addressed by ``oc_`` chat id; p2p chats by ``ou_`` open id."""
        return str(receive_id).startswith("oc_")

    def _thread_reply_enabled(self, receive_id: str) -> bool:
        """Whether this outbound message belongs inside a Feishu thread."""
        enabled = bool(getattr(self.config, "reply_in_thread", True))
        return enabled and self._is_group_chat(receive_id)

    # ── thinking notice ─────────────────────────────────────────────

    def _post_notice_sync(self, receive_id: str, content: str) -> str | None:
        """Post the "thinking…" notice and return its message id.

        Kept separate from ``_send_message_sync`` so the retraction has an id
        to work with without widening that method's contract.
        """
        from lark_oapi.api.im.v1 import CreateMessageRequest, CreateMessageRequestBody

        try:
            request = (
                CreateMessageRequest.builder()
                .receive_id_type("chat_id" if self._is_group_chat(receive_id) else "open_id")
                .request_body(
                    CreateMessageRequestBody.builder()
                    .receive_id(receive_id)
                    .msg_type("text")
                    .content(json.dumps({"text": content}, ensure_ascii=False))
                    .build()
                )
                .build()
            )
            response = self._client.im.v1.message.create(request)
            if not response.success():
                logger.debug(
                    "Feishu thinking notice rejected: code={}, msg={}",
                    response.code,
                    response.msg,
                )
                return None
            message_id = getattr(getattr(response, "data", None), "message_id", None)
            return message_id if isinstance(message_id, str) and message_id else "posted"
        except Exception as e:
            logger.debug("Error posting Feishu thinking notice: {}", e)
            return None

    def _delete_message_sync(self, message_id: str) -> bool:
        from lark_oapi.api.im.v1 import DeleteMessageRequest

        try:
            request = DeleteMessageRequest.builder().message_id(message_id).build()
            response = self._client.im.v1.message.delete(request)
            if response.success():
                return True
            logger.debug(
                "Failed to retract Feishu notice {}: code={}, msg={}",
                message_id,
                response.code,
                response.msg,
            )
        except Exception as e:
            logger.debug("Error retracting Feishu notice {}: {}", message_id, e)
        return False

    def _remember_thinking_notice(self, chat_id: str, message_id: str) -> None:
        self._thinking_notices[chat_id] = message_id
        self._thinking_notices.move_to_end(chat_id)
        while len(self._thinking_notices) > self._MAX_THINKING_NOTICES:
            self._thinking_notices.popitem(last=False)

    async def _post_thinking_notice(self, chat_id: str, content: str) -> None:
        """Show the reader that the turn is alive before any answer text exists."""
        if not bool(getattr(self.config, "thinking_notice", True)) or not self._client:
            return
        loop = asyncio.get_running_loop()
        message_id = await loop.run_in_executor(None, self._post_notice_sync, chat_id, content)
        if message_id:
            self._remember_thinking_notice(chat_id, message_id)

    async def _retract_thinking_notice(self, chat_id: str) -> None:
        """Remove the notice once real output exists (best effort)."""
        message_id = self._thinking_notices.pop(chat_id, None)
        if not message_id or not self._client:
            return
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, self._delete_message_sync, message_id)

    def _is_companion_partner(self) -> bool:
        """Return True when this channel belongs to a Study Companion partner."""
        if not self.partner_id:
            return False
        try:
            from deeptutor.services.partners.manager import get_partner_manager

            mgr = get_partner_manager()
            instance = mgr.get_partner(self.partner_id)
            cfg = instance.config if instance is not None else mgr.load_config(self.partner_id)
            return bool(getattr(cfg, "is_companion", False))
        except Exception:
            return False

    def _send_message_sync(
        self,
        receive_id_type: str,
        receive_id: str,
        msg_type: str,
        content: str,
        reply_to_message_id: str | None = None,
        *,
        reply_in_thread: bool | None = None,
        error_sink: dict[str, Any] | None = None,
        dedup_uuid: str | None = None,
    ) -> bool:
        """Send a message as a real Feishu reply when its source is known."""
        from lark_oapi.api.im.v1 import (
            CreateMessageRequest,
            CreateMessageRequestBody,
            ReplyMessageRequest,
            ReplyMessageRequestBody,
        )

        use_thread = (
            self._thread_reply_enabled(receive_id)
            if reply_in_thread is None
            else bool(reply_in_thread)
        )

        try:
            if reply_to_message_id:
                request = (
                    ReplyMessageRequest.builder()
                    .message_id(reply_to_message_id)
                    .request_body(
                        ReplyMessageRequestBody.builder()
                        .msg_type(msg_type)
                        .content(content)
                        .reply_in_thread(use_thread)
                        .build()
                    )
                    .build()
                )
                response = self._client.im.v1.message.reply(request)
                if response.success():
                    logger.debug(
                        "Feishu {} reply sent to {} (message_id={})",
                        msg_type,
                        receive_id,
                        reply_to_message_id,
                    )
                    return True
                # A rejected reply may be an expired source message or an
                # unsupported type in a thread. Preserve the answer via the
                # original create path; a transport exception is different,
                # because its send outcome is unknown and a fallback may duplicate.
                logger.warning(
                    "Feishu {} reply rejected (message_id={}, code={}, msg={}); "
                    "falling back to a standalone message",
                    msg_type,
                    reply_to_message_id,
                    response.code,
                    response.msg,
                )
            body_builder = (
                CreateMessageRequestBody.builder()
                .receive_id(receive_id)
                .msg_type(msg_type)
                .content(content)
            )
            cleaned_uuid = str(dedup_uuid or "").strip()
            if cleaned_uuid:
                body_builder = body_builder.uuid(cleaned_uuid[:50])
            request = (
                CreateMessageRequest.builder()
                .receive_id_type(receive_id_type)
                .request_body(body_builder.build())
                .build()
            )
            response = self._client.im.v1.message.create(request)
            if not response.success():
                logger.error(
                    "Failed to send Feishu {} message: code={}, msg={}, log_id={}",
                    msg_type,
                    response.code,
                    response.msg,
                    response.get_log_id(),
                )
                if error_sink is not None:
                    code = getattr(response, "code", None)
                    msg = str(getattr(response, "msg", "") or "")
                    error_sink["error_code"] = (
                        "provider_5xx"
                        if isinstance(code, int) and 500 <= code < 600
                        else "feishu_api_rejected"
                    )
                    error_sink["error_message"] = f"Feishu API error (code={code}): {msg}".strip()
                    error_sink["retryable"] = isinstance(code, int) and 500 <= code < 600
                return False
            if error_sink is not None:
                error_sink["receipt"] = str(
                    getattr(getattr(response, "data", None), "message_id", "") or ""
                )
            logger.debug("Feishu {} message sent to {}", msg_type, receive_id)
            return True
        except Exception as e:
            logger.error("Error sending Feishu {} message: {}", msg_type, e)
            if error_sink is not None:
                err_text = str(e)
                is_network = isinstance(e, (TimeoutError, ConnectionError, OSError)) or (
                    "timeout" in err_text.lower() or "timed out" in err_text.lower()
                )
                error_sink["error_code"] = (
                    "network_timeout" if is_network else "feishu_api_rejected"
                )
                error_sink["error_message"] = err_text or type(e).__name__
                error_sink["retryable"] = is_network
            return False

    # ── CardKit streaming (send_delta) ───────────────────────────────

    def _streaming_config(self) -> dict[str, Any] | None:
        """Client-side typewriter pace for streamed text, or ``None`` for defaults.

        Feishu prints streamed markdown character by character; without an
        explicit ``streaming_config`` the pace is 1 char per 70 ms, which no
        model-generated answer can be rendered at. Clients older than 7.23
        ignore these parameters and keep their own defaults.
        """
        frequency = int(getattr(self.config, "stream_print_frequency_ms", 0) or 0)
        step = int(getattr(self.config, "stream_print_step", 0) or 0)
        if frequency <= 0 or step <= 0:
            return None
        strategy = str(getattr(self.config, "stream_print_strategy", "fast") or "fast")
        return {
            "print_frequency_ms": {"default": frequency},
            "print_step": {"default": step},
            "print_strategy": strategy if strategy in {"fast", "delay"} else "fast",
        }

    def _create_streaming_card_sync(
        self,
        receive_id_type: str,
        chat_id: str,
        reply_to_message_id: str | None = None,
        initial_text: str = "",
    ) -> str | None:
        """Create a CardKit streaming card, send it to chat, return card_id.

        ``initial_text`` rides along in the card JSON so the first chunk of the
        reply is visible with the card itself: creating an empty entity and then
        pushing the same text costs one extra round trip (~0.5–2s depending on
        the connection), and the reader waits for it.
        """
        from lark_oapi.api.cardkit.v1 import CreateCardRequest, CreateCardRequestBody

        card_config: dict[str, Any] = {
            "wide_screen_mode": True,
            "update_multi": True,
            "streaming_mode": True,
        }
        streaming_config = self._streaming_config()
        if streaming_config is not None:
            card_config["streaming_config"] = streaming_config
        card_json = {
            "schema": "2.0",
            "config": card_config,
            "body": {
                "elements": [
                    {
                        "tag": "markdown",
                        "content": initial_text,
                        "element_id": _STREAM_ELEMENT_ID,
                    }
                ]
            },
        }
        try:
            request = (
                CreateCardRequest.builder()
                .request_body(
                    CreateCardRequestBody.builder()
                    .type("card_json")
                    .data(json.dumps(card_json, ensure_ascii=False))
                    .build()
                )
                .build()
            )
            response = self._client.cardkit.v1.card.create(request)
            if not response.success():
                logger.warning(
                    "Failed to create Feishu streaming card: code={}, msg={}",
                    response.code,
                    response.msg,
                )
                return None
            card_id = getattr(response.data, "card_id", None)
            if card_id:
                card_content = json.dumps(
                    {"type": "card", "data": {"card_id": card_id}}, ensure_ascii=False
                )
                if self._send_message_sync(
                    receive_id_type, chat_id, "interactive", card_content, reply_to_message_id
                ):
                    return card_id
                logger.warning(
                    "Created Feishu streaming card {} but failed to send it to {}",
                    card_id,
                    chat_id,
                )
            return None
        except Exception as e:
            logger.warning("Error creating Feishu streaming card: {}", e)
            return None

    def _stream_update_text_sync(self, card_id: str, content: str, sequence: int) -> bool:
        """Stream-update the markdown element on a CardKit card (typewriter effect)."""
        from lark_oapi.api.cardkit.v1 import (
            ContentCardElementRequest,
            ContentCardElementRequestBody,
        )

        try:
            request = (
                ContentCardElementRequest.builder()
                .card_id(card_id)
                .element_id(_STREAM_ELEMENT_ID)
                .request_body(
                    ContentCardElementRequestBody.builder()
                    .content(content)
                    .sequence(sequence)
                    .build()
                )
                .build()
            )
            response = self._client.cardkit.v1.card_element.content(request)
            if not response.success():
                logger.warning(
                    "Failed to stream-update Feishu card {}: code={}, msg={}",
                    card_id,
                    response.code,
                    response.msg,
                )
                return False
            return True
        except Exception as e:
            logger.warning("Error stream-updating Feishu card {}: {}", card_id, e)
            return False

    def _close_streaming_mode_sync(self, card_id: str, sequence: int) -> bool:
        """Turn off CardKit streaming_mode after the final content update.

        Per Feishu docs, streaming cards keep a generating-style summary in
        the session list until streaming_mode is set to false via card
        settings. Sequence must strictly exceed the previous card operation.
        """
        from lark_oapi.api.cardkit.v1 import SettingsCardRequest, SettingsCardRequestBody

        settings_payload = json.dumps({"config": {"streaming_mode": False}}, ensure_ascii=False)
        try:
            request = (
                SettingsCardRequest.builder()
                .card_id(card_id)
                .request_body(
                    SettingsCardRequestBody.builder()
                    .settings(settings_payload)
                    .sequence(sequence)
                    .uuid(str(uuid.uuid4()))
                    .build()
                )
                .build()
            )
            response = self._client.cardkit.v1.card.settings(request)
            if not response.success():
                logger.warning(
                    "Failed to close streaming on Feishu card {}: code={}, msg={}",
                    card_id,
                    response.code,
                    response.msg,
                )
                return False
            return True
        except Exception as e:
            logger.warning("Error closing streaming on Feishu card {}: {}", card_id, e)
            return False

    async def send_delta(
        self, chat_id: str, delta: str, metadata: dict[str, Any] | None = None
    ) -> None:
        """Progressive streaming via CardKit: create card on first delta, stream-update after.

        Buffers are keyed by ``_stream_id`` so each loop round gets its own
        card (narration rounds freeze in place; the finish round becomes the
        reply). On ``_stream_end`` the final text lands via a last stream
        update, then streaming_mode closes; if that fails (e.g. Feishu timed
        the card out) the text falls back to a regular interactive card.
        """
        if not self._client:
            return
        meta = metadata or {}
        stream_key = self._stream_key(chat_id, meta)
        loop = asyncio.get_running_loop()
        rid_type = "chat_id" if self._is_group_chat(chat_id) else "open_id"
        inbound_message_id = str(meta.get("message_id") or "").strip() or None

        if meta.get("_stream_end"):
            buf = self._stream_bufs.pop(stream_key, None)
            if not buf or not buf.text.strip():
                return
            reply_to_message_id = buf.reply_to_message_id or inbound_message_id
            final_text = buf.text
            formula_image_keys: list[str] = []
            prepared_temp_files: list[str] = []
            try:
                if self._is_companion_partner():
                    prepared = await prepare_im_math_message(buf.text)
                    prepared_temp_files = prepared.temp_files
                    final_text = prepared.content
                    if prepared.formula_media:
                        all_uploaded = True
                        for formula_img in prepared.formula_media:
                            key = await loop.run_in_executor(
                                None, self._upload_image_sync, formula_img
                            )
                            if key:
                                formula_image_keys.append(key)
                            else:
                                all_uploaded = False
                        if not all_uploaded:
                            formula_image_keys = []
                            final_text = prepared.fallback_content or buf.text
                if buf.card_id:
                    buf.sequence += 1
                    ok = await loop.run_in_executor(
                        None,
                        self._stream_update_text_sync,
                        buf.card_id,
                        final_text,
                        buf.sequence,
                    )
                    if ok:
                        buf.sequence += 1
                        closed = await loop.run_in_executor(
                            None,
                            self._close_streaming_mode_sync,
                            buf.card_id,
                            buf.sequence,
                        )
                        if not closed:
                            # The final content update already succeeded. A new
                            # card here would duplicate an answer the user can see.
                            logger.warning(
                                "Feishu streaming card {} displayed its final text but could not close",
                                buf.card_id,
                            )
                        for key in formula_image_keys:
                            await loop.run_in_executor(
                                None,
                                self._send_message_sync,
                                rid_type,
                                chat_id,
                                "image",
                                json.dumps({"image_key": key}, ensure_ascii=False),
                                reply_to_message_id,
                            )
                        if meta.get("_stream_final"):
                            self._confirm_stream_delivery(stream_key)
                            if reply_to_message_id:
                                await self._finish_reaction(reply_to_message_id)
                        logger.info(
                            "Feishu streaming card {} closed for {}: {} chars, {} updates, "
                            "{:.1f}s after the first delta",
                            buf.card_id,
                            stream_key,
                            len(final_text),
                            buf.updates,
                            time.monotonic() - buf.started_at,
                        )
                        return
                    logger.warning(
                        "Feishu streaming card {} final update failed, falling back to regular card",
                        buf.card_id,
                    )
                delivered = True
                await self._retract_thinking_notice(chat_id)
                for chunk in self._split_elements_by_table_limit(
                    self._build_card_elements(final_text)
                ):
                    card = json.dumps(
                        {"config": {"wide_screen_mode": True}, "elements": chunk},
                        ensure_ascii=False,
                    )
                    sent = await loop.run_in_executor(
                        None,
                        self._send_message_sync,
                        rid_type,
                        chat_id,
                        "interactive",
                        card,
                        reply_to_message_id,
                    )
                    delivered = delivered and sent
                for key in formula_image_keys:
                    await loop.run_in_executor(
                        None,
                        self._send_message_sync,
                        rid_type,
                        chat_id,
                        "image",
                        json.dumps({"image_key": key}, ensure_ascii=False),
                        reply_to_message_id,
                    )
                if delivered and meta.get("_stream_final"):
                    self._confirm_stream_delivery(stream_key)
                    if reply_to_message_id:
                        await self._finish_reaction(reply_to_message_id)
                return
            finally:
                if prepared_temp_files:
                    cleanup_temp_files(prepared_temp_files)

        buf = self._stream_bufs.get(stream_key)
        if buf is None:
            buf = _FeishuStreamBuf(
                stream_id=meta.get("_stream_id"),
                reply_to_message_id=inbound_message_id,
            )
            self._stream_bufs[stream_key] = buf
        buf.text += delta
        if not buf.text.strip():
            return

        now = time.monotonic()
        if buf.card_id is None:
            if buf.stream_disabled:
                # Live streaming gave up on this segment; ``_stream_end``
                # delivers the buffered text as a regular card instead.
                return
            if buf.create_failures and (now - buf.last_edit) < self._STREAM_CREATE_RETRY_INTERVAL:
                return
            card_id = await loop.run_in_executor(
                None,
                self._create_streaming_card_sync,
                rid_type,
                chat_id,
                buf.reply_to_message_id,
                buf.text,
            )
            if card_id:
                buf.card_id = card_id
                # The card was created carrying this text, so the sequence is
                # already at the first content push.
                buf.sequence = 1
                buf.create_failures = 0
                buf.updates += 1
                buf.last_edit = now
                # Real output is on screen now — drop the "thinking…" notice.
                await self._retract_thinking_notice(chat_id)
                logger.info(
                    "Feishu streaming card {} live for {} after {:.1f}s ({} chars queued)",
                    card_id,
                    stream_key,
                    now - buf.started_at,
                    len(buf.text),
                )
            else:
                buf.create_failures += 1
                buf.last_edit = now
                if buf.create_failures >= self._MAX_STREAM_CREATE_FAILURES:
                    buf.stream_disabled = True
                    logger.warning(
                        "Feishu live streaming disabled for {} after {} card-creation "
                        "failures; the reply will be delivered as a regular card",
                        stream_key,
                        buf.create_failures,
                    )
        elif (now - buf.last_edit) >= self._STREAM_EDIT_INTERVAL:
            buf.sequence += 1
            await loop.run_in_executor(
                None, self._stream_update_text_sync, buf.card_id, buf.text, buf.sequence
            )
            buf.updates += 1
            buf.last_edit = now

    def _prune_model_pickers(self) -> None:
        """Called while the picker lock is held."""
        now = time.monotonic()
        for picker_id, picker in list(self._model_pickers.items()):
            if now - picker.created_at >= self._MODEL_PICKER_TTL:
                del self._model_pickers[picker_id]
        while len(self._model_pickers) > self._MAX_MODEL_PICKERS:
            self._model_pickers.popitem(last=False)

    @staticmethod
    def _model_label(option: dict[str, Any]) -> str:
        provider = str(option.get("provider_label") or option.get("profile_name") or "LLM")
        model = str(option.get("model_name") or option.get("model") or "model")
        return f"{provider} · {model}"

    @staticmethod
    def _provider_label(provider: dict[str, Any]) -> str:
        return str(
            provider.get("profile_name")
            or provider.get("provider_label")
            or provider.get("profile_id")
            or "LLM"
        )

    @staticmethod
    def _provider_option_indices(picker: _ModelPicker, provider_index: int) -> list[int]:
        profile_id = picker.providers[provider_index]["profile_id"]
        return [
            index
            for index, option in enumerate(picker.options)
            if option.get("profile_id") == profile_id
        ]

    def _provider_picker_card(self, picker_id: str, picker: _ModelPicker) -> dict[str, Any]:
        elements: list[dict[str, Any]] = [
            {"tag": "div", "text": {"tag": "plain_text", "content": "Choose a provider"}}
        ]
        for index, provider in enumerate(picker.providers):
            current = picker.current.get("profile_id") == provider.get("profile_id")
            elements.append(
                {
                    "tag": "action",
                    "actions": [
                        {
                            "tag": "button",
                            "text": {
                                "tag": "plain_text",
                                "content": f"{'✓ ' if current else ''}{self._provider_label(provider)}"[
                                    :90
                                ],
                            },
                            "type": "primary" if current else "default",
                            "value": {
                                "picker_id": picker_id,
                                "action": "pick_provider",
                                "index": index,
                            },
                        }
                    ],
                }
            )
        return {
            "config": {"wide_screen_mode": True},
            "header": {"title": {"tag": "plain_text", "content": "Switch model"}},
            "elements": elements,
        }

    def _model_picker_card(
        self,
        picker_id: str,
        picker: _ModelPicker,
        provider_index: int,
        page: int,
        *,
        status: str = "",
    ) -> dict[str, Any]:
        option_indices = self._provider_option_indices(picker, provider_index)
        total_pages = max(
            1, (len(option_indices) + self._MODEL_PAGE_SIZE - 1) // self._MODEL_PAGE_SIZE
        )
        page = max(0, min(page, total_pages - 1))
        start = page * self._MODEL_PAGE_SIZE
        provider = picker.providers[provider_index]
        name_counts: dict[str, int] = {}
        for index in option_indices:
            option = picker.options[index]
            name = str(option.get("model_name") or option.get("model") or "model").casefold()
            name_counts[name] = name_counts.get(name, 0) + 1
        elements: list[dict[str, Any]] = []
        if status:
            elements.append({"tag": "div", "text": {"tag": "plain_text", "content": status}})
        elements.append(
            {
                "tag": "div",
                "text": {
                    "tag": "plain_text",
                    "content": (
                        f"{self._provider_label(provider)} · Choose a model · "
                        f"Page {page + 1} of {total_pages}"
                    ),
                },
            }
        )
        for local_index, index in enumerate(
            option_indices[start : start + self._MODEL_PAGE_SIZE], start=start
        ):
            option = picker.options[index]
            current = picker.current.get("profile_id") == option.get(
                "profile_id"
            ) and picker.current.get("model_id") == option.get("model_id")
            model_name = str(option.get("model_name") or option.get("model") or "model")
            if name_counts[model_name.casefold()] > 1:
                model_name += f" ({option['model']})"
            label = f"{'✓ ' if current else ''}{local_index + 1}. {model_name}"
            elements.append(
                {
                    "tag": "action",
                    "actions": [
                        {
                            "tag": "button",
                            "text": {"tag": "plain_text", "content": label[:90]},
                            "type": "primary" if current else "default",
                            "value": {
                                "picker_id": picker_id,
                                "action": "select",
                                "provider_index": provider_index,
                                "index": index,
                            },
                        }
                    ],
                }
            )
        navigation = []
        for label, target in (("◀ Previous", page - 1), ("Next ▶", page + 1)):
            if 0 <= target < total_pages:
                navigation.append(
                    {
                        "tag": "button",
                        "text": {"tag": "plain_text", "content": label},
                        "type": "default",
                        "value": {
                            "picker_id": picker_id,
                            "action": "page",
                            "provider_index": provider_index,
                            "page": target,
                        },
                    }
                )
        navigation.append(
            {
                "tag": "button",
                "text": {"tag": "plain_text", "content": "◀ Providers"},
                "type": "default",
                "value": {"picker_id": picker_id, "action": "providers"},
            }
        )
        elements.append({"tag": "action", "actions": navigation})
        return {
            "config": {"wide_screen_mode": True},
            "header": {"title": {"tag": "plain_text", "content": "Switch model"}},
            "elements": elements,
        }

    @staticmethod
    def _model_status_card(content: str) -> dict[str, Any]:
        return {
            "config": {"wide_screen_mode": True},
            "header": {"title": {"tag": "plain_text", "content": "Switch model"}},
            "elements": [{"tag": "div", "text": {"tag": "plain_text", "content": content}}],
        }

    def _patch_model_card_sync(self, message_id: str, card: dict[str, Any]) -> bool:
        """Replace the clicked card after the command finishes."""
        from lark_oapi.api.im.v1 import PatchMessageRequest, PatchMessageRequestBody

        try:
            request = (
                PatchMessageRequest.builder()
                .message_id(message_id)
                .request_body(
                    PatchMessageRequestBody.builder()
                    .content(json.dumps(card, ensure_ascii=False))
                    .build()
                )
                .build()
            )
            response = self._client.im.v1.message.patch(request)
            if response.success():
                return True
            logger.warning(
                "Failed to patch Feishu model picker {}: code={}, msg={}",
                message_id,
                response.code,
                response.msg,
            )
        except Exception as exc:
            logger.warning("Error patching Feishu model picker {}: {}", message_id, exc)
        return False

    async def _queue_model_choice(
        self,
        *,
        sender_id: str,
        message_id: str,
        picker_id: str,
        option: dict[str, Any],
    ) -> None:
        """Enter the normal Partner command runner after the callback has returned."""
        command = (
            "/model "
            f"{shlex.quote(str(option['profile_id']))} "
            f"{shlex.quote(str(option['model_id']))}"
        )
        await self._handle_message(
            sender_id=sender_id,
            chat_id=sender_id,
            content=command,
            metadata={
                "chat_type": "p2p",
                "_feishu_model_picker_message_id": message_id,
                "_feishu_model_picker_id": picker_id,
            },
        )

    def _on_card_action_sync(self, data: Any) -> Any:
        """Return page/status cards within Feishu's callback deadline."""
        from lark_oapi.event.callback.model.p2_card_action_trigger import (
            CallBackCard,
            CallBackToast,
            P2CardActionTriggerResponse,
        )

        def card_response(card: dict[str, Any]) -> Any:
            response = P2CardActionTriggerResponse()
            response.card = CallBackCard()
            response.card.type = "raw"
            response.card.data = card
            return response

        def error_response(message: str) -> Any:
            response = P2CardActionTriggerResponse()
            response.toast = CallBackToast()
            response.toast.type = "error"
            response.toast.content = message
            return response

        event = getattr(data, "event", None)
        value = getattr(getattr(event, "action", None), "value", None)
        operator = getattr(event, "operator", None)
        context = getattr(event, "context", None)
        if not isinstance(value, dict):
            return error_response("Invalid model picker action.")
        picker_id = value.get("picker_id")
        sender_id = str(getattr(operator, "open_id", "") or "")
        message_id = str(getattr(context, "open_message_id", "") or "")
        if not isinstance(picker_id, str) or not sender_id or not message_id:
            return error_response("Invalid model picker action.")
        with self._model_picker_lock:
            self._prune_model_pickers()
            picker = self._model_pickers.get(picker_id)
            if picker is None or picker.sender_id != sender_id or not self.is_allowed(sender_id):
                return error_response("This model picker expired. Send /model again.")
            if picker.pending:
                return error_response("A model switch is already in progress.")
            action = value.get("action")
            if action == "providers":
                return card_response(self._provider_picker_card(picker_id, picker))
            if action == "pick_provider":
                provider_index = value.get("index")
                if (
                    type(provider_index) is not int
                    or not 0 <= provider_index < len(picker.providers)
                    or not self._provider_option_indices(picker, provider_index)
                ):
                    return error_response("Invalid model provider.")
                return card_response(self._model_picker_card(picker_id, picker, provider_index, 0))
            provider_index = value.get("provider_index")
            if type(provider_index) is not int or not 0 <= provider_index < len(picker.providers):
                return error_response("Invalid model provider.")
            option_indices = self._provider_option_indices(picker, provider_index)
            if action == "page":
                page = value.get("page")
                if type(page) is not int or not 0 <= page * self._MODEL_PAGE_SIZE < len(
                    option_indices
                ):
                    return error_response("Invalid model picker page.")
                return card_response(
                    self._model_picker_card(picker_id, picker, provider_index, page)
                )
            if action != "select":
                return error_response("Invalid model picker action.")
            index = value.get("index")
            if type(index) is not int or index not in option_indices:
                return error_response("Invalid model choice.")
            loop = self._loop
            if loop is None or not loop.is_running():
                return error_response("The bot is reconnecting. Send /model again.")
            option = picker.options[index]
            current = next(
                (
                    row
                    for row in picker.options
                    if row.get("profile_id") == picker.current.get("profile_id")
                    and row.get("model_id") == picker.current.get("model_id")
                ),
                None,
            )
            previous = self._model_label(current) if current else "default"
            pending_page = option_indices.index(index) // self._MODEL_PAGE_SIZE
            pending_card = self._model_picker_card(
                picker_id,
                picker,
                provider_index,
                pending_page,
                status=f"⏳ Switching model: {previous} → {self._model_label(option)}…",
            )
            picker.pending = True
            picker.pending_index = index
            try:
                queued = asyncio.run_coroutine_threadsafe(
                    self._queue_model_choice(
                        sender_id=sender_id,
                        message_id=message_id,
                        picker_id=picker_id,
                        option=option,
                    ),
                    loop,
                )
            except RuntimeError:
                picker.pending = False
                picker.pending_index = None
                return error_response("The bot is reconnecting. Send /model again.")

            def release_failed_queue(future: Any) -> None:
                if not future.cancelled() and future.exception() is None:
                    return
                with self._model_picker_lock:
                    live = self._model_pickers.get(picker_id)
                    if live is picker and live.pending_index == index:
                        live.pending = False
                        live.pending_index = None

        # A completed future runs its callback immediately in this thread.
        # Register it after releasing the picker lock so a fast queue failure
        # can clear the pending state without deadlocking the card callback.
        queued.add_done_callback(release_failed_queue)
        return card_response(pending_card)

    async def send(self, msg: OutboundMessage) -> None:
        """Send a message through Feishu, including media (images/files) if present."""
        metadata = msg.metadata or {}
        strict_delivery = bool(metadata.get("_strict_delivery"))
        if not self._client:
            logger.warning("Feishu client not initialized")
            if strict_delivery:
                raise ChannelDeliveryError(
                    "channel_not_running",
                    "Feishu client not initialized",
                    retryable=False,
                    channel="feishu",
                )
            return

        try:
            receive_id_type = "chat_id" if self._is_group_chat(msg.chat_id) else "open_id"
            loop = asyncio.get_running_loop()
            origin_message_id = str(metadata.get("message_id") or "").strip() or None
            reply_to_message_id = str(msg.reply_to or origin_message_id or "").strip() or None

            if metadata.get("_thinking_notice"):
                await self._post_thinking_notice(msg.chat_id, msg.content)
                return
            if not metadata.get("_progress"):
                # The answer (or any final output) supersedes the placeholder.
                await self._retract_thinking_notice(msg.chat_id)

            picker_message_id = str(metadata.get("_feishu_model_picker_message_id") or "")
            if picker_message_id:
                completed = bool(metadata.get("_feishu_model_switch_success"))
                content = msg.content if completed else f"⚠️ {msg.content}"
                card = self._model_status_card(content)
                picker_id = str(metadata.get("_feishu_model_picker_id") or "")
                with self._model_picker_lock:
                    picker = self._model_pickers.get(picker_id)
                    if (
                        picker is not None
                        and picker.sender_id == msg.chat_id
                        and picker.pending_index is not None
                    ):
                        index = picker.pending_index
                        option = picker.options[index]
                        if completed:
                            picker.current = {
                                "profile_id": str(option["profile_id"]),
                                "model_id": str(option["model_id"]),
                            }
                        picker.pending = False
                        picker.pending_index = None
                        provider_index = next(
                            (
                                i
                                for i, provider in enumerate(picker.providers)
                                if provider["profile_id"] == option["profile_id"]
                            ),
                            None,
                        )
                        if provider_index is not None:
                            option_indices = self._provider_option_indices(picker, provider_index)
                            page = option_indices.index(index) // self._MODEL_PAGE_SIZE
                            card = self._model_picker_card(
                                picker_id, picker, provider_index, page, status=content
                            )
                patched = await loop.run_in_executor(
                    None, self._patch_model_card_sync, picker_message_id, card
                )
                if not patched:
                    await loop.run_in_executor(
                        None,
                        self._send_message_sync,
                        "open_id",
                        msg.chat_id,
                        "text",
                        json.dumps({"text": content}, ensure_ascii=False),
                    )
                return

            raw_options = metadata.get("_feishu_model_options")
            picker_options = (
                [
                    option
                    for option in raw_options
                    if isinstance(option, dict)
                    and option.get("profile_id")
                    and option.get("model_id")
                    and option.get("model")
                ]
                if isinstance(raw_options, list)
                else []
            )
            if picker_options and msg.chat_id.startswith("ou_"):
                listed_providers = {
                    str(row.get("profile_id")): row
                    for row in (metadata.get("_feishu_model_providers") or [])
                    if isinstance(row, dict) and row.get("profile_id")
                }
                providers: list[dict[str, Any]] = []
                seen_profiles: set[str] = set()
                for option in picker_options:
                    profile_id = str(option["profile_id"])
                    if profile_id in seen_profiles:
                        continue
                    seen_profiles.add(profile_id)
                    listed = listed_providers.get(profile_id) or {}
                    providers.append(
                        {
                            "profile_id": profile_id,
                            "profile_name": listed.get("profile_name")
                            or option.get("profile_name"),
                            "provider_label": listed.get("provider_label")
                            or option.get("provider_label"),
                        }
                    )
                picker_id = uuid.uuid4().hex[:16]
                picker = _ModelPicker(
                    sender_id=msg.chat_id,
                    providers=providers,
                    options=picker_options,
                    current=dict(metadata.get("_feishu_model_current") or {}),
                    created_at=time.monotonic(),
                )
                with self._model_picker_lock:
                    self._model_pickers[picker_id] = picker
                    self._prune_model_pickers()
                sent = await loop.run_in_executor(
                    None,
                    self._send_message_sync,
                    "open_id",
                    msg.chat_id,
                    "interactive",
                    json.dumps(self._provider_picker_card(picker_id, picker), ensure_ascii=False),
                    reply_to_message_id,
                )
                if sent:
                    if origin_message_id:
                        await self._finish_reaction(origin_message_id)
                    return
                with self._model_picker_lock:
                    self._model_pickers.pop(picker_id, None)

            delivered = True
            sent_any = False
            send_error: dict[str, Any] = {}
            math_temp_files: list[str] = []
            outbound_content = msg.content
            fallback_content = msg.content
            regular_media = list(msg.media or [])
            formula_media: list[str] = []
            base_dedup_id = str(metadata.get("companion_message_id") or "").strip()
            part_counter = 0
            parts = metadata.get("_outbox_parts") if strict_delivery else None

            if (
                self._is_companion_partner()
                and not metadata.get("_progress")
                and outbound_content
                and outbound_content.strip()
            ):
                prepared = await prepare_im_math_message(outbound_content, media=regular_media)
                outbound_content = prepared.content
                fallback_content = prepared.fallback_content or outbound_content
                formula_media = list(prepared.formula_media)
                math_temp_files = prepared.temp_files

            async def send_payload(msg_type: str, content: str) -> None:
                nonlocal delivered, sent_any, part_counter
                sent_any = True
                part_counter += 1
                part_uuid = f"{base_dedup_id[:44]}-p{part_counter}" if base_dedup_id else None
                if parts is not None:
                    if reply_to_message_id:
                        raise ChannelDeliveryError(
                            "unverified_request", "Expected message creation"
                        )
                    part_uuid = parts.begin(part_counter, msg_type, content)
                    if not part_uuid:
                        return
                    send_error.clear()
                if strict_delivery:
                    sent = await loop.run_in_executor(
                        None,
                        lambda: self._send_message_sync(
                            receive_id_type,
                            msg.chat_id,
                            msg_type,
                            content,
                            reply_to_message_id,
                            error_sink=send_error,
                            dedup_uuid=part_uuid,
                        ),
                    )
                else:
                    sent = await loop.run_in_executor(
                        None,
                        lambda: self._send_message_sync(
                            receive_id_type,
                            msg.chat_id,
                            msg_type,
                            content,
                            reply_to_message_id,
                            dedup_uuid=part_uuid,
                        ),
                    )
                if parts is not None:
                    receipt = send_error.get("receipt") if sent else None
                    if not receipt:
                        raise ChannelDeliveryError(
                            send_error.get("error_code") or "missing_receipt",
                            send_error.get("error_message") or "No message receipt",
                            retryable=bool(send_error.get("retryable")),
                            channel="feishu",
                        )
                    parts.confirm(part_counter, receipt)
                delivered = delivered and sent

            try:
                # Pre-upload formula card images so any upload failure cleanly falls
                # back to pure Tier 1 Unicode text without leaving `[见公式图]` dangling.
                uploaded_formula_keys: list[str] = []
                if formula_media:
                    all_formula_uploaded = True
                    for formula_path in formula_media:
                        if not os.path.isfile(formula_path):
                            all_formula_uploaded = False
                            break
                        key = await loop.run_in_executor(
                            None, self._upload_image_sync, formula_path
                        )
                        if key:
                            uploaded_formula_keys.append(key)
                        else:
                            all_formula_uploaded = False
                            break
                    if not all_formula_uploaded:
                        uploaded_formula_keys = []
                        outbound_content = fallback_content

                for file_path in regular_media:
                    if not os.path.isfile(file_path):
                        logger.warning("Media file not found: {}", file_path)
                        delivered = False
                        continue
                    ext = os.path.splitext(file_path)[1].lower()
                    if ext in self._IMAGE_EXTS:
                        key = await loop.run_in_executor(None, self._upload_image_sync, file_path)
                        if key:
                            await send_payload(
                                "image",
                                json.dumps({"image_key": key}, ensure_ascii=False),
                            )
                        else:
                            delivered = False
                    else:
                        key = await loop.run_in_executor(None, self._upload_file_sync, file_path)
                        if key:
                            # Use msg_type "media" for audio/video so users can play inline;
                            # "file" for everything else (documents, archives, etc.)
                            if ext in self._AUDIO_EXTS or ext in self._VIDEO_EXTS:
                                media_type = "media"
                            else:
                                media_type = "file"
                            await send_payload(
                                media_type,
                                json.dumps({"file_key": key}, ensure_ascii=False),
                            )
                        else:
                            delivered = False

                if outbound_content and outbound_content.strip():
                    fmt = self._detect_msg_format(outbound_content)

                    if fmt == "text":
                        # Short plain text – send as simple text message
                        text_body = json.dumps(
                            {"text": outbound_content.strip()}, ensure_ascii=False
                        )
                        await send_payload("text", text_body)

                    elif fmt == "post":
                        # Medium content with links – send as rich-text post
                        post_body = self._markdown_to_post(outbound_content)
                        await send_payload("post", post_body)

                    else:
                        # Complex / long content – send as interactive card
                        elements = self._build_card_elements(outbound_content)
                        for chunk in self._split_elements_by_table_limit(elements):
                            card = {"config": {"wide_screen_mode": True}, "elements": chunk}
                            await send_payload(
                                "interactive",
                                json.dumps(card, ensure_ascii=False),
                            )

                # Send formula card image(s) AFTER the text referencing `[见公式图]`.
                for key in uploaded_formula_keys:
                    await send_payload(
                        "image",
                        json.dumps({"image_key": key}, ensure_ascii=False),
                    )
            finally:
                if math_temp_files:
                    cleanup_temp_files(math_temp_files)

            if sent_any and delivered and origin_message_id and not metadata.get("_progress"):
                await self._finish_reaction(origin_message_id)

            if strict_delivery and (not delivered or not sent_any):
                raise ChannelDeliveryError(
                    str(send_error.get("error_code") or "feishu_api_rejected"),
                    str(send_error.get("error_message") or "Feishu message delivery failed"),
                    retryable=bool(send_error.get("retryable", False)),
                    channel="feishu",
                )

        except ChannelDeliveryError:
            raise
        except Exception as e:
            logger.error("Error sending Feishu message: {}", e)
            if strict_delivery:
                err_text = str(e)
                is_network = isinstance(e, (TimeoutError, ConnectionError, OSError)) or (
                    "timeout" in err_text.lower() or "timed out" in err_text.lower()
                )
                raise ChannelDeliveryError(
                    "network_timeout" if is_network else "feishu_api_rejected",
                    err_text or type(e).__name__,
                    retryable=is_network,
                    channel="feishu",
                ) from e

    def _on_message_sync(self, data: Any) -> None:
        """
        Sync handler for incoming messages (called from WebSocket thread).
        Schedules async handling in the main event loop.
        """
        if self._loop and self._loop.is_running():
            asyncio.run_coroutine_threadsafe(self._on_message(data), self._loop)

    async def _on_message(self, data: Any) -> None:
        """Handle incoming message from Feishu."""
        try:
            event = data.event
            message = event.message
            sender = event.sender

            # Deduplication check
            message_id = message.message_id
            if message_id in self._processed_message_ids:
                return
            self._processed_message_ids[message_id] = None

            # Trim cache
            while len(self._processed_message_ids) > 1000:
                self._processed_message_ids.popitem(last=False)

            # Skip bot messages
            if sender.sender_type == "bot":
                return

            sender_id = sender.sender_id.open_id if sender.sender_id else "unknown"
            chat_id = message.chat_id
            chat_type = message.chat_type
            msg_type = message.message_type

            if chat_type == "group" and not self._is_group_message_for_bot(message):
                logger.debug("Feishu: skipping group message (not mentioned)")
                return
            if not self.is_allowed(sender_id):
                return

            # Parse content
            content_parts = []
            media_paths = []

            try:
                content_json = json.loads(message.content) if message.content else {}
            except json.JSONDecodeError:
                content_json = {}

            if msg_type == "text":
                text = content_json.get("text", "")
                if text:
                    content_parts.append(text)

            elif msg_type == "post":
                text, image_keys = _extract_post_content(content_json)
                if text:
                    content_parts.append(text)
                # Download images embedded in post
                for img_key in image_keys:
                    file_path, content_text = await self._download_and_save_media(
                        "image", {"image_key": img_key}, message_id
                    )
                    if file_path:
                        media_paths.append(file_path)
                    content_parts.append(content_text)

            elif msg_type in ("image", "audio", "file", "media"):
                file_path, content_text = await self._download_and_save_media(
                    msg_type, content_json, message_id
                )
                if file_path:
                    media_paths.append(file_path)

                if msg_type == "audio" and file_path:
                    transcription = await self.transcribe_audio(file_path)
                    if transcription:
                        content_text = f"[transcription: {transcription}]"

                content_parts.append(content_text)

            elif msg_type in (
                "share_chat",
                "share_user",
                "interactive",
                "share_calendar_event",
                "system",
                "merge_forward",
            ):
                # Handle share cards and interactive messages
                text = _extract_share_card_content(content_json, msg_type)
                if text:
                    content_parts.append(text)

            else:
                content_parts.append(MSG_TYPE_MAP.get(msg_type, f"[{msg_type}]"))

            content = "\n".join(content_parts) if content_parts else ""

            if not content and not media_paths:
                return

            # Only acknowledge a message that can reach the partner runner;
            # unsupported empty events have no final reply to clear the badge.
            await self._add_reaction(message_id, self.config.react_emoji)

            # Auto-capture private-chat open_id for companion proactive delivery
            # when configured manually without QR onboarding. Guarded to companions
            # AND to senders who correspond to the owner or a single explicit allow_from id.
            if chat_type == "p2p" and sender_id and sender_id != "unknown" and self.partner_id:
                try:
                    from deeptutor.services.partners.links import linked_user_id
                    from deeptutor.services.partners.manager import get_partner_manager

                    mgr = get_partner_manager()
                    instance = mgr.get_partner(self.partner_id)
                    cfg = (
                        instance.config
                        if instance is not None
                        else mgr.load_config(self.partner_id)
                    )
                    if cfg is not None and bool(getattr(cfg, "is_companion", False)):
                        allow_list = [
                            str(item or "").strip()
                            for item in (getattr(self.config, "allow_from", None) or [])
                            if str(item or "").strip()
                        ]
                        explicit_ids = [item for item in allow_list if item != "*"]
                        owner_id = str(getattr(cfg, "owner_id", "") or "").strip()
                        linked_uid = linked_user_id(self.partner_id, "feishu", sender_id)
                        should_capture = False
                        if len(explicit_ids) == 1 and explicit_ids[0] == sender_id:
                            should_capture = True
                        elif owner_id and linked_uid and linked_uid == owner_id:
                            should_capture = True
                        elif not explicit_ids and owner_id in {"", "local-admin"}:
                            # Single-user mode with wildcard allow_from: first DM from local admin.
                            should_capture = True
                        if should_capture:
                            mgr.set_channel_recipient(
                                self.partner_id,
                                "feishu",
                                sender_id,
                                only_if_missing=True,
                            )
                except Exception:
                    logger.debug(
                        "Skipped auto-capturing Feishu recipient for partner {}",
                        self.partner_id,
                    )

            # Forward to message bus
            reply_to = chat_id if chat_type == "group" else sender_id
            await self._handle_message(
                sender_id=sender_id,
                chat_id=reply_to,
                content=content,
                media=media_paths,
                metadata={
                    "message_id": message_id,
                    "parent_id": getattr(message, "parent_id", None) or "",
                    "chat_type": chat_type,
                    "msg_type": msg_type,
                },
            )

        except Exception as e:
            logger.error("Error processing Feishu message: {}", e)

    def _on_reaction_created(self, data: Any) -> None:
        """Ignore reaction events so they do not generate SDK noise."""
        pass

    def _on_message_read(self, data: Any) -> None:
        """Ignore read events so they do not generate SDK noise."""
        pass

    def _on_bot_p2p_chat_entered(self, data: Any) -> None:
        """Ignore p2p-enter events when a user opens a bot chat."""
        logger.debug("Bot entered p2p chat (user opened chat window)")
        pass
