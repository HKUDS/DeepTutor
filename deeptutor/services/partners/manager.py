"""Partner Manager — create / start / stop / manage in-process partners.

Each partner runs as a set of asyncio tasks within the DeepTutor server
process: a ``PartnerRunner`` (chat-agent-loop driver), an outbound message
router, and one listener task per enabled IM channel. Every partner owns an
isolated chat-format workspace under ``data/partners/{partner_id}/``.
"""

from __future__ import annotations

import asyncio
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
import errno
import hashlib
import logging
import os
from pathlib import Path
import re
import shutil
import sys
import time
from typing import Any, Awaitable, BinaryIO, Callable, Iterator

import yaml

from deeptutor.core.stream import StreamEventType
from deeptutor.multi_user.models import CurrentUser
from deeptutor.partners.bus.events import InboundMessage
from deeptutor.partners.config.paths import (
    get_data_dir,
    get_partner_dir,
    get_partner_sessions_dir,
)
from deeptutor.services.companion.contracts import COMPANION_SESSION_KEY
from deeptutor.services.companion.personas import is_companion_config
from deeptutor.services.partners.interaction import forget_partner_stores
from deeptutor.services.partners.links import forget_partner_links
from deeptutor.services.partners.runtime import PartnerRunner
from deeptutor.services.partners.runtime_status import (
    get_partner_runtime_status_repository,
)
from deeptutor.services.partners.sessions import PartnerSessionStore
from deeptutor.services.partners.turn_failure import TURN_FAILURE_KEY
from deeptutor.services.partners.workspace import (
    DEFAULT_SOUL,
    ensure_partner_workspace,
    read_soul,
    write_soul,
)

logger = logging.getLogger(__name__)

# The outbound lane is serial, so a message that waited this long behind others
# is what a reader experiences as "the answer arrives long after the turn".
_OUTBOUND_LAG_WARN_SECONDS = 2.0
_OUTBOUND_SEND_WARN_SECONDS = 5.0


def _send_max_retries(channel_manager: Any) -> int:
    """Retry budget for ordinary outbound messages on this partner's channels."""
    configured = getattr(getattr(channel_manager, "channels_config", None), "send_max_retries", 3)
    try:
        return max(int(configured), 1)
    except (TypeError, ValueError):
        return 3


class PartnerTurnBusyError(RuntimeError):
    """A new message cannot take over an in-flight web conversation."""


class PartnerStaleSessionError(RuntimeError):
    """A browser submitted a key that is no longer selected for its account."""

    def __init__(self, active_session_key: str) -> None:
        super().__init__("The active conversation changed in another browser.")
        self.active_session_key = active_session_key


def _acquire_web_turn_lock(path: Path) -> BinaryIO:
    """Hold a per-session process lock for the full streamed web turn."""
    handle = path.open("a+b")
    try:
        handle.seek(0, 2)
        if handle.tell() == 0:
            handle.write(b"\0")
            handle.flush()
        handle.seek(0)
        if sys.platform == "win32":  # pragma: no cover - Windows only
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return handle
    except OSError as exc:
        handle.close()
        if exc.errno in {errno.EACCES, errno.EAGAIN}:
            raise PartnerTurnBusyError(
                "This conversation is already replying. Please wait."
            ) from exc
        raise


def _release_web_turn_lock(handle: BinaryIO) -> None:
    try:
        handle.seek(0)
        if sys.platform == "win32":  # pragma: no cover - Windows only
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    finally:
        handle.close()


_RESERVED_NAMES = {"workspace", "media", "sessions", "_souls"}
_HYPHEN_RUN_RE = re.compile(r"-+")
LEGACY_GLOBAL_DELIVERY_KEYS = frozenset(
    {"send_progress", "send_tool_hints", "sendProgress", "sendToolHints"}
)

# Substrings (case-insensitive) on channel field names that flag a value as a
# secret which must be masked before being serialised in non-edit responses.
# Matches existing channel configs: telegram.token, slack.bot_token /
# slack.app_token, discord.token, matrix.access_token, whatsapp.bridge_token,
# mochat.claw_token, feishu.app_secret / encrypt_key / verification_token,
# wecom.secret, qq.secret, dingtalk.client_secret, email.imap_password /
# smtp_password, etc.
_SECRET_FIELD_HINTS: tuple[str, ...] = (
    "token",
    "secret",
    "password",
    "api_key",
    "apikey",
    "encrypt_key",
)
_SECRET_MASK = "***"


def _is_secret_field(name: str) -> bool:
    n = name.lower()
    return any(hint in n for hint in _SECRET_FIELD_HINTS)


def mask_channel_secrets(channels: dict[str, Any]) -> dict[str, Any]:
    """Deep-copy ``channels`` and replace any secret-looking string field with ``***``."""

    def _walk(value: Any, key_hint: str | None = None) -> Any:
        if isinstance(value, dict):
            return {k: _walk(v, key_hint=k) for k, v in value.items()}
        if isinstance(value, list):
            return [_walk(v, key_hint=key_hint) for v in value]
        if isinstance(value, tuple):
            return tuple(_walk(v, key_hint=key_hint) for v in value)
        if key_hint is not None and _is_secret_field(key_hint) and isinstance(value, str) and value:
            return _SECRET_MASK
        return value

    walked = _walk(channels)
    if not isinstance(walked, dict):  # defensive — should not happen
        return {}
    return walked


def strip_legacy_global_delivery(channels: dict[str, Any]) -> dict[str, Any]:
    """Remove deprecated top-level delivery switches from channel config."""
    if not isinstance(channels, dict):
        return {}
    return {k: v for k, v in channels.items() if k not in LEGACY_GLOBAL_DELIVERY_KEYS}


def _slugify_id(name: str, *, fallback: str) -> str:
    # Ids ride in URLs (``/partners/<id>``, ``/souls/<id>``) and can become
    # on-disk names, so they must be ASCII/URL-safe: a non-Latin id (e.g.
    # ``中文``) yields a link the browser can't cleanly display or share, which
    # left CJK-named entities unreachable. Keep ASCII letters/digits
    # (lower-cased) and collapse every other run to a single hyphen —
    # ``isascii`` drops CJK/other scripts and ``isalnum`` excludes underscore,
    # so a partner id can't collide with the reserved ``_souls`` directory. When
    # no ASCII survives (a pure-CJK name), fall back to a stable per-name handle
    # so distinct non-Latin names still get distinct ids while the same name
    # round-trips to the same id (keeping the create-time duplicate check
    # meaningful). Only the id is slugged; the entity keeps its display name.
    stripped = name.strip()
    cleaned = "".join(c if c.isascii() and c.isalnum() else "-" for c in stripped.lower())
    slug = _HYPHEN_RUN_RE.sub("-", cleaned).strip("-")
    if slug:
        return slug
    if not stripped:
        return fallback
    # SHA1 here is a content-addressing handle (stable per-name id), not
    # security; ``usedforsecurity=False`` documents that and clears bandit B324.
    digest = hashlib.sha1(stripped.encode("utf-8"), usedforsecurity=False).hexdigest()[:8]
    return f"{fallback}-{digest}"


def slugify_partner_id(name: str) -> str:
    """ASCII/URL-safe partner id derived from a display name (see
    :func:`_slugify_id`); pure-CJK names get a stable ``partner-<hash>`` id."""
    return _slugify_id(name, fallback="partner")


def slugify_soul_id(name: str) -> str:
    """ASCII/URL-safe soul-library id. Soul ids ride in ``/souls/<id>`` URLs
    exactly like partner ids, so they get the same treatment (see
    :func:`_slugify_id`); pure-CJK names get a stable ``soul-<hash>`` id."""
    return _slugify_id(name, fallback="soul")


def _optional_str_list(value: Any) -> list[str] | None:
    """YAML field → ``None`` (absent / wrong type) or a list of strings."""
    if isinstance(value, list):
        return [str(item) for item in value]
    return None


#: On-disk spelling of "no restriction" for ``mcp_tools``. Deliberately *not*
#: YAML null: a bare ``mcp_tools:`` key parses as null, and a hand-edit that
#: writes it almost certainly means "none" — the one reading it must not be
#: allowed to grant everything. Mirrors the ``["*"]`` convention
#: ``MCPServerConfig.enabled_tools`` already uses.
MCP_TOOLS_UNRESTRICTED = "*"


def _mcp_tools_setting(data: dict[str, Any]) -> list[str] | None:
    """Stored ``mcp_tools`` → whitelist, defaulting to deny.

    MCP tools proxy host-side capabilities an admin configured deployment-wide,
    so no partner may inherit them without an owner decision. Everything
    ambiguous therefore denies: a config written before that default (no
    ``mcp_tools`` key), a bare key (YAML null), and a malformed value all read
    as ``[]`` — MCP off. Unrestricted has exactly one on-disk spelling,
    ``["*"]``, which :meth:`PartnerManager.save_config` writes for it.
    """
    if "mcp_tools" not in data:
        return []
    value = data["mcp_tools"]
    if value is None:
        return []
    names = _optional_str_list(value)
    if names is None:
        return []
    return None if MCP_TOOLS_UNRESTRICTED in names else names


def _optional_str_dict(value: Any) -> dict[str, str]:
    if not isinstance(value, dict):
        return {}
    return {
        str(k).strip(): str(v).strip()
        for k, v in value.items()
        if str(k or "").strip() and str(v or "").strip()
    }


def _disturbance_cap_setting(value: Any, *, default: int = 5) -> int:
    if value is None or isinstance(value, bool):
        return default
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return max(1, min(50, parsed))


# Distinguishes "use the authenticated caller" (the default) from an explicit
# ``actor=None``, which selects the partner's shared, un-attributed store.
_CURRENT_ACTOR: Any = object()


@dataclass
class PartnerConfig:
    """Configuration for a single partner."""

    name: str
    description: str = ""
    # Account id of the human who created the partner. Empty for partners that
    # predate ownership (and for anything an admin created before this field
    # existed) — those stay admin-managed, which is what they always were.
    owner_id: str = ""
    workspace_id: str = ""  # Empty keeps the private Partner resource library.
    channels: dict[str, Any] = field(default_factory=dict)
    llm_selection: dict[str, str] | None = None
    # Fallback model: when a turn fails outright on the primary selection
    # (LLM error, no output), the runner re-runs the turn once with this.
    backup_llm_selection: dict[str, str] | None = None
    model: str | None = None  # legacy TutorBot model-string override
    language: str = ""
    emoji: str = ""
    color: str = ""
    # Custom avatar as a compact data URL (image/svg, client-resized) —
    # kept inline in config so <img> rendering needs no authenticated
    # file endpoint. Takes precedence over emoji/color when set.
    avatar: str = ""
    soul_origin: dict[str, str] = field(default_factory=dict)  # {"type","id"} provenance
    # User-toggleable system tools (same pool as the chat composer /
    # /settings/tools). None = all of them; [] = none; list = whitelist.
    enabled_tools: list[str] | None = None
    # Allowed built-in (auto-mounted) tools — rag / read_memory / web_fetch /
    # … (CONFIGURABLE_BUILTIN_TOOL_NAMES). None = no gating (all mount under
    # their usual context condition, like the product chat); [] = deny every
    # built-in; list = whitelist. Lets an owner deny e.g. memory to an
    # IM-facing partner.
    builtin_tools: list[str] | None = None
    # Configured MCP tools the partner may load. Defaults to ``[]`` — MCP off —
    # because these tools reach host-side capabilities configured
    # deployment-wide, and a partner exposed on an IM channel must not inherit
    # them just because an admin added a server. ``None`` still means
    # unrestricted, reachable only when an owner opts in explicitly (on disk:
    # ``["*"]``, see ``MCP_TOOLS_UNRESTRICTED``).
    # NOTE the polarity here is the inverse of the *user grant* of the same name:
    # ``grant.mcp_tools=None`` denies (``multi_user.tool_access``), because a
    # missing grant must not hand a real account the deployment's servers, while
    # a partner's ``None`` is an owner's deliberate "allow everything".
    mcp_tools: list[str] | None = field(default_factory=list)
    # Identity is independent of whether a persona has been confirmed.
    is_companion: bool = False
    # Companion delivery & proactive messaging fields (Module C).
    primary_channel: str = ""
    channel_recipients: dict[str, str] = field(default_factory=dict)
    disturbance_cap: int = 5

    @property
    def recipient_id(self) -> str:
        """Compatibility accessor returning the active primary channel's recipient."""
        primary = str(self.primary_channel or "").strip()
        if primary and self.channel_recipients.get(primary):
            return self.channel_recipients[primary]
        legacy = str(self.__dict__.get("_legacy_recipient_id", "") or "").strip()
        if legacy:
            return legacy
        if len(self.channel_recipients) == 1:
            return next(iter(self.channel_recipients.values()))
        return ""

    @recipient_id.setter
    def recipient_id(self, value: str) -> None:
        cleaned = str(value or "").strip()
        primary = str(self.primary_channel or "").strip()
        if primary:
            if cleaned:
                self.channel_recipients[primary] = cleaned
            else:
                self.channel_recipients.pop(primary, None)
        self.__dict__["_legacy_recipient_id"] = cleaned


@dataclass
class LiveTurn:
    """A web turn decoupled from any single WebSocket connection.

    The turn runs as a task on the partner instance and fans its stream frames
    out to per-subscriber queues, buffering them too. A client that reconnects
    mid-turn (a page refresh) re-subscribes and replays the buffer, so the
    in-progress answer survives the reload instead of dying with the old
    socket. Frames are the same shapes the socket already sends
    (``stream_event`` / ``content`` / ``done`` / ``stopped`` / ``error``).
    """

    # The user message that opened the turn, so a client reattaching after a
    # refresh can re-show the question bubble (it isn't persisted until the
    # turn completes).
    user_content: str = ""
    pending_inputs: deque[InboundMessage] = field(default_factory=deque, repr=False)
    accepted_inputs: set[str] = field(default_factory=set, repr=False)
    events: list[dict[str, Any]] = field(default_factory=list)
    terminal: list[dict[str, Any]] = field(default_factory=list)
    done: bool = False
    subscribers: set[asyncio.Queue] = field(default_factory=set, repr=False)
    task: asyncio.Task | None = field(default=None, repr=False)
    turn_lock: BinaryIO | None = field(default=None, repr=False)

    def emit(self, frame: dict[str, Any]) -> None:
        self.events.append(frame)
        for queue in self.subscribers:
            queue.put_nowait(frame)

    def finish(self, frames: list[dict[str, Any]]) -> None:
        self.terminal = frames
        self.done = True
        for queue in self.subscribers:
            for frame in frames:
                queue.put_nowait(frame)
        self.subscribers.clear()
        if self.turn_lock is not None:
            handle = self.turn_lock
            self.turn_lock = None
            _release_web_turn_lock(handle)

    def subscribe(self) -> asyncio.Queue:
        """Preload the backlog and register — atomically (no await between) so
        no frame is missed or duplicated at the boundary."""
        queue: asyncio.Queue = asyncio.Queue()
        for frame in (*self.events, *self.terminal):
            queue.put_nowait(frame)
        if not self.done:
            self.subscribers.add(queue)
        return queue


@dataclass
class PartnerActivityFeed:
    """Per-account broadcast feed for turns arriving from external channels.

    Recent complete turns are retained in memory so a WebUI that finishes its
    history request while an IM turn is completing can still replay the gap.
    Persisted ``activity_id`` metadata lets the client discard any overlap with
    the history snapshot.
    """

    max_recent: int = 32
    _recent: dict[str, dict[str, list[dict[str, Any]]]] = field(default_factory=dict, repr=False)
    _subscribers: dict[str, set[asyncio.Queue]] = field(default_factory=dict, repr=False)

    @staticmethod
    def _key(actor_id: str | None) -> str:
        return actor_id or ""

    def publish(self, actor_id: str | None, frame: dict[str, Any]) -> None:
        key = self._key(actor_id)
        activity_id = str(frame.get("activity_id") or "").strip()
        if activity_id:
            recent = self._recent.setdefault(key, {})
            if activity_id not in recent:
                recent[activity_id] = []
                while len(recent) > self.max_recent:
                    recent.pop(next(iter(recent)))
            retained = recent[activity_id]
            retained.append(dict(frame))
            if frame.get("type") == "done":
                # Live subscribers have every frame already. What a late one
                # replays of a finished turn is the gap before history caught
                # up — the question and the answer — and history carries the
                # trace. Holding every streamed delta of 32 turns per person
                # was most of a busy partner's memory.
                recent[activity_id] = [
                    item for item in retained if item.get("type") != "stream_event"
                ]
        for queue in tuple(self._subscribers.get(key, ())):
            queue.put_nowait(dict(frame))

    def subscribe(self, actor_id: str | None) -> asyncio.Queue:
        return self.subscribe_many((actor_id,))

    def subscribe_many(self, actor_ids: tuple[str | None, ...]) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue()
        for key in dict.fromkeys(self._key(actor_id) for actor_id in actor_ids):
            for frames in self._recent.get(key, {}).values():
                for frame in frames:
                    queue.put_nowait(dict(frame))
            self._subscribers.setdefault(key, set()).add(queue)
        return queue

    def unsubscribe(self, actor_id: str | None, queue: asyncio.Queue) -> None:
        self.unsubscribe_many((actor_id,), queue)

    def unsubscribe_many(self, actor_ids: tuple[str | None, ...], queue: asyncio.Queue) -> None:
        for key in dict.fromkeys(self._key(actor_id) for actor_id in actor_ids):
            subscribers = self._subscribers.get(key)
            if subscribers is None:
                continue
            subscribers.discard(queue)
            if not subscribers:
                self._subscribers.pop(key, None)


@dataclass(slots=True)
class PartnerGroupTurnResponse:
    """Private execution result returned only to the Group orchestrator."""

    content: str
    events: list[dict[str, Any]] = field(default_factory=list)
    invocation: dict[str, Any] | None = None


@dataclass
class PartnerInstance:
    """A running partner and its runtime objects."""

    partner_id: str
    config: PartnerConfig
    started_at: datetime = field(default_factory=datetime.now)
    tasks: list[asyncio.Task] = field(default_factory=list, repr=False)
    runner: PartnerRunner | None = None
    channel_manager: Any = None
    activity_feed: PartnerActivityFeed = field(default_factory=PartnerActivityFeed)
    channel_bindings: dict[str, str] = field(default_factory=dict)
    reload_lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False)
    last_reload_error: str | None = None
    # In-flight web turns by session_key, decoupled from the socket so a
    # refresh can reattach (see :class:`LiveTurn`).
    live_turns: dict[str, LiveTurn] = field(default_factory=dict, repr=False)

    @property
    def running(self) -> bool:
        return any(not t.done() for t in self.tasks)

    def to_dict(
        self,
        *,
        include_secrets: bool = False,
        mask_secrets: bool = False,
    ) -> dict[str, Any]:
        """Serialise to a JSON-friendly dict (channel shapes as in TutorBot:
        names-only by default, masked dict for detail views, raw only for the
        explicitly-opt-in edit form)."""
        source_channels = strip_legacy_global_delivery(self.config.channels)
        if include_secrets:
            channels: Any = source_channels
        elif mask_secrets:
            channels = mask_channel_secrets(source_channels)
        else:
            channels = list(source_channels.keys())

        return {
            "partner_id": self.partner_id,
            "name": self.config.name,
            "description": self.config.description,
            "owner_id": self.config.owner_id,
            "workspace_id": self.config.workspace_id,
            "channels": channels,
            "llm_selection": self.config.llm_selection,
            "backup_llm_selection": self.config.backup_llm_selection,
            "model": self.config.model,
            "language": self.config.language,
            "emoji": self.config.emoji,
            "color": self.config.color,
            "avatar": self.config.avatar,
            "soul_origin": self.config.soul_origin,
            "enabled_tools": self.config.enabled_tools,
            "builtin_tools": self.config.builtin_tools,
            "mcp_tools": self.config.mcp_tools,
            "is_companion": self.config.is_companion,
            "primary_channel": self.config.primary_channel,
            "disturbance_cap": self.config.disturbance_cap,
            "running": self.running,
            "started_at": self.started_at.isoformat(),
            "last_reload_error": self.last_reload_error,
        }


class PartnerManager:
    """Manage partner instances running in-process."""

    def __init__(self) -> None:
        self._partners: dict[str, PartnerInstance] = {}
        self._migrated_legacy = False
        self._rehomed_channel_state = False
        self.runtime_owner_id = f"process:{os.getpid()}"

    def configure_runtime_owner(self, owner_id: str) -> None:
        self.runtime_owner_id = str(owner_id or self.runtime_owner_id)

    def _publish_runtime_status(
        self,
        partner_id: str,
        *,
        running: bool,
        state: str,
        instance: PartnerInstance | None = None,
        last_reload_error: str | None = None,
    ) -> None:
        payload = instance.to_dict(mask_secrets=True) if instance is not None else {}
        get_partner_runtime_status_repository().set(
            partner_id,
            owner_id=self.runtime_owner_id,
            running=running,
            state=state,
            payload=payload,
            started_at=(instance.started_at.isoformat() if instance is not None else None),
            last_reload_error=last_reload_error,
        )

    # ── Path helpers ──────────────────────────────────────────────

    @property
    def _partners_dir(self) -> Path:
        return get_data_dir()

    def _partner_dir(self, partner_id: str) -> Path:
        return self._partners_dir / partner_id

    def owner_id(self, partner_id: str) -> str:
        """The account that created *partner_id*, or ``""`` when admin-managed.

        Reads the live instance when the partner is running and falls back to
        disk, so ownership is answerable whether or not it has been started.
        """
        instance = self._partners.get(partner_id)
        if instance is not None:
            return instance.config.owner_id
        config = self.load_config(partner_id)
        return config.owner_id if config else ""

    def session_store(
        self, partner_id: str, *, actor: CurrentUser | None = _CURRENT_ACTOR
    ) -> PartnerSessionStore:
        """The session store holding *actor*'s conversations with the partner.

        Defaults to the authenticated caller, so every history / session
        endpoint reads back exactly what that person's turns wrote. Pass
        ``actor=None`` for the partner's shared thread pool (admin turns and
        un-linked channel traffic).
        """
        from deeptutor.services.partners.interaction import session_store_for

        if actor is _CURRENT_ACTOR:
            from deeptutor.multi_user.context import get_current_user_or_none

            actor = get_current_user_or_none()
        return session_store_for(partner_id, actor)

    def _ensure_partner_dirs(self, partner_id: str) -> None:
        get_partner_dir(partner_id)
        ensure_partner_workspace(partner_id)
        get_partner_sessions_dir(partner_id)
        if not read_soul(partner_id).strip():
            write_soul(partner_id, DEFAULT_SOUL)

    # ── Config persistence ────────────────────────────────────────

    # Every PartnerConfig field must be listed here so merge_config can update
    # it via the API; a field omitted here is silently un-updatable.
    # auto_start is intentionally absent — lifecycle state, not config.
    _MERGEABLE_FIELDS = (
        "name",
        "description",
        "owner_id",
        "workspace_id",
        "channels",
        "llm_selection",
        "backup_llm_selection",
        "model",
        "language",
        "emoji",
        "color",
        "avatar",
        "soul_origin",
        "is_companion",
        "enabled_tools",
        "builtin_tools",
        "mcp_tools",
        "primary_channel",
        "channel_recipients",
        "disturbance_cap",
    )

    def load_config(self, partner_id: str) -> PartnerConfig | None:
        path = self._partner_dir(partner_id) / "config.yaml"
        if not path.exists():
            return None
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            primary_channel = str(data.get("primary_channel", "") or "").strip()
            channel_recipients = _optional_str_dict(data.get("channel_recipients"))
            legacy_recipient = str(data.get("recipient_id", "") or "").strip()
            if legacy_recipient and primary_channel and primary_channel not in channel_recipients:
                channel_recipients[primary_channel] = legacy_recipient
            cfg = PartnerConfig(
                name=data.get("name", partner_id),
                description=data.get("description", ""),
                owner_id=str(data.get("owner_id", "") or ""),
                workspace_id=str(data.get("workspace_id", "") or ""),
                channels=strip_legacy_global_delivery(data.get("channels", {}) or {}),
                llm_selection=data.get("llm_selection"),
                backup_llm_selection=data.get("backup_llm_selection"),
                model=data.get("model"),
                language=str(data.get("language", "") or ""),
                emoji=str(data.get("emoji", "") or ""),
                color=str(data.get("color", "") or ""),
                avatar=str(data.get("avatar", "") or ""),
                soul_origin=dict(data.get("soul_origin", {}) or {}),
                enabled_tools=_optional_str_list(data.get("enabled_tools")),
                builtin_tools=_optional_str_list(data.get("builtin_tools")),
                mcp_tools=_mcp_tools_setting(data),
                is_companion=data.get("is_companion") is True,
                primary_channel=primary_channel,
                channel_recipients=channel_recipients,
                disturbance_cap=_disturbance_cap_setting(data.get("disturbance_cap")),
            )
            return cfg
        except Exception:
            logger.exception("Failed to load partner config %s", partner_id)
            return None

    def save_config(
        self, partner_id: str, config: PartnerConfig, *, auto_start: bool | None = None
    ) -> None:
        """Persist atomically (write-temp + replace).

        ``auto_start`` is the persisted intent to launch on backend boot,
        managed separately from config fields (same contract as TutorBot —
        ``None`` preserves the on-disk value; a brand-new partner defaults to
        ``True``)."""
        partner_dir = self._partner_dir(partner_id)
        path = partner_dir / "config.yaml"
        if auto_start is None:
            auto_start = self._load_auto_start(partner_id, default=False) if path.exists() else True
        partner_dir.mkdir(parents=True, exist_ok=True)
        data: dict[str, Any] = {
            "name": config.name,
            "description": config.description,
            "owner_id": config.owner_id,
            "workspace_id": config.workspace_id,
            "channels": strip_legacy_global_delivery(config.channels),
            "language": config.language,
            "emoji": config.emoji,
            "color": config.color,
            "avatar": config.avatar,
            "soul_origin": config.soul_origin,
            "auto_start": auto_start,
        }
        if config.is_companion:
            data["is_companion"] = True
        if config.llm_selection:
            data["llm_selection"] = config.llm_selection
        if config.backup_llm_selection:
            data["backup_llm_selection"] = config.backup_llm_selection
        if config.model:
            data["model"] = config.model
        if config.enabled_tools is not None:
            data["enabled_tools"] = list(config.enabled_tools)
        if config.builtin_tools is not None:
            data["builtin_tools"] = list(config.builtin_tools)
        # Written unconditionally: an absent key reads as deny (see
        # :func:`_mcp_tools_setting`), so the unrestricted opt-in only survives a
        # round-trip when it lands on disk as its own explicit spelling.
        data["mcp_tools"] = (
            [MCP_TOOLS_UNRESTRICTED] if config.mcp_tools is None else list(config.mcp_tools)
        )
        if config.primary_channel:
            data["primary_channel"] = str(config.primary_channel).strip()
        cleaned_recipients = _optional_str_dict(config.channel_recipients)
        if cleaned_recipients:
            data["channel_recipients"] = cleaned_recipients
        cap_val = _disturbance_cap_setting(config.disturbance_cap)
        if config.is_companion or cap_val != 5:
            data["disturbance_cap"] = cap_val

        tmp_path = path.with_suffix(path.suffix + ".tmp")
        tmp_path.write_text(yaml.dump(data, allow_unicode=True), encoding="utf-8")
        tmp_path.replace(path)

    def _load_auto_start(self, partner_id: str, *, default: bool = False) -> bool:
        path = self._partner_dir(partner_id) / "config.yaml"
        if not path.exists():
            return default
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            return bool(data.get("auto_start", default))
        except Exception:
            logger.exception("Failed to load auto_start flag for partner '%s'", partner_id)
            return default

    def auto_start_enabled(self, partner_id: str, *, default: bool = False) -> bool:
        """Return whether this partner is allowed to start without an explicit user action."""
        return self._load_auto_start(partner_id, default=default)

    def merge_config(self, partner_id: str, overrides: dict[str, Any]) -> PartnerConfig:
        """Overlay non-``None`` overrides onto the on-disk config.

        Empty strings / dicts are intentional clears and DO override —
        callers must use ``None`` to mean "leave as-is"."""
        existing = self.load_config(partner_id)
        base = existing or PartnerConfig(name=partner_id)
        for key in self._MERGEABLE_FIELDS:
            if key in overrides and overrides[key] is not None:
                value = overrides[key]
                if key == "channel_recipients":
                    value = _optional_str_dict(value)
                elif key == "disturbance_cap":
                    value = _disturbance_cap_setting(value, default=base.disturbance_cap)
                elif key == "primary_channel":
                    value = str(value or "").strip()
                setattr(base, key, value)
        if "recipient_id" in overrides and overrides["recipient_id"] is not None:
            base.recipient_id = str(overrides["recipient_id"])
        return base

    def set_channel_recipient(
        self,
        partner_id: str,
        channel: str,
        recipient_id: str,
        *,
        only_if_missing: bool = False,
    ) -> bool:
        """Persist a captured IM recipient id onto the partner config (and live instance)."""
        channel_name = str(channel or "").strip()
        cleaned = str(recipient_id or "").strip()
        if not channel_name or not cleaned:
            return False
        instance = self.get_partner(partner_id)
        config = instance.config if instance is not None else self.load_config(partner_id)
        if config is None:
            return False
        recipients = _optional_str_dict(getattr(config, "channel_recipients", None))
        if only_if_missing and recipients.get(channel_name):
            return False
        if recipients.get(channel_name) == cleaned:
            return False
        recipients[channel_name] = cleaned
        config.channel_recipients = recipients
        self.save_config(partner_id, config)
        return True

    # ── Lifecycle ─────────────────────────────────────────────────

    async def start_partner(
        self, partner_id: str, config: PartnerConfig | None = None
    ) -> PartnerInstance:
        if partner_id in self._partners and self._partners[partner_id].running:
            return self._partners[partner_id]

        self._ensure_partner_dirs(partner_id)

        if config is None:
            config = self.load_config(partner_id)
        if config is None:
            config = PartnerConfig(name=partner_id)
            self.save_config(partner_id, config)

        from deeptutor.partners.bus.queue import MessageBus

        bus = MessageBus()
        activity_feed = PartnerActivityFeed()

        async def on_channel_activity(msg: Any, frame: dict[str, Any]) -> None:
            from deeptutor.services.partners.interaction import personal_actor_id

            activity_feed.publish(personal_actor_id(msg.actor), frame)

        runner = PartnerRunner(
            partner_id,
            config,
            bus,
            save_config=self.save_config,
            on_channel_activity=on_channel_activity,
        )

        try:
            channel_manager = self._build_channel_manager(config, bus, partner_id=partner_id)
        except Exception:
            logger.exception("Failed to initialise channels for partner '%s'", partner_id)
            channel_manager = None

        instance = PartnerInstance(
            partner_id=partner_id,
            config=config,
            runner=runner,
            channel_manager=channel_manager,
            activity_feed=activity_feed,
        )

        runner_task = asyncio.create_task(runner.run(), name=f"partner:{partner_id}:runner")
        router_task = asyncio.create_task(
            self._outbound_router(partner_id, bus, instance),
            name=f"partner:{partner_id}:router",
        )
        instance.tasks.extend([runner_task, router_task])

        if channel_manager:
            for ch_name, ch in channel_manager.channels.items():
                instance.tasks.append(
                    asyncio.create_task(
                        channel_manager._start_channel(ch_name, ch),
                        name=f"partner:{partner_id}:ch:{ch_name}",
                    )
                )

        self._partners[partner_id] = instance
        # Omit auto_start so save_config preserves the persisted intent: a
        # lazy start (web chat) of an auto_start:false partner must not
        # silently re-enable auto-start.
        self.save_config(partner_id, config)
        self._publish_runtime_status(partner_id, running=True, state="running", instance=instance)
        logger.info("Partner '%s' started", partner_id)
        return instance

    async def _outbound_router(self, partner_id: str, bus: Any, instance: PartnerInstance) -> None:
        """Route outbound messages to channels, the WebUI feed, and EventBus.

        This is the partner's only outbound lane, and every channel delivery is
        one blocking HTTP round trip. Left unmerged, a fast model fills the
        queue faster than Feishu/Telegram can post, so the reply kept arriving
        long after the turn had finished. Consecutive stream deltas of one
        segment (and queued narration/tool-hint progress) are therefore merged
        before delivery — the same contract the channel dispatcher applies — and
        ordinary messages retry with backoff.
        """
        from deeptutor.events.event_bus import Event, EventType, get_event_bus
        from deeptutor.partners.bus.events import OutboundMessage as _OMsg
        from deeptutor.partners.channels.manager import (
            coalesce_progress_messages,
            coalesce_stream_deltas,
            send_with_retry,
        )

        pending: deque[_OMsg] = deque()
        msg: _OMsg

        try:
            event_bus = get_event_bus()
            while True:
                if pending:
                    msg = pending.popleft()
                else:
                    msg = await bus.consume_outbound()

                metadata = msg.metadata or {}
                if metadata.get("_stream_delta") and not metadata.get("_stream_end"):
                    msg, extra = coalesce_stream_deltas(bus, msg)
                    pending.extend(extra)
                    metadata = msg.metadata or {}
                elif metadata.get("_progress"):
                    msg, extra = coalesce_progress_messages(bus, msg)
                    pending.extend(extra)
                    metadata = msg.metadata or {}
                is_stream = bool(metadata.get("_stream_delta") or metadata.get("_stream_end"))
                is_progress = bool(metadata.get("_progress") or is_stream)

                # One bad message must not kill the lane for the whole partner.
                try:
                    # A channel reload swaps the manager, so re-read it per
                    # message instead of pinning the one this task started with.
                    channel_manager = instance.channel_manager
                    if channel_manager:
                        channel = channel_manager.get_channel(msg.channel)
                        if channel:
                            # Stream frames self-heal (the next update carries
                            # the full text), so a failed one must not hold the
                            # lane behind backoff sleeps.
                            queued_at = metadata.get("_enqueued_at")
                            started = time.monotonic()
                            await send_with_retry(
                                channel,
                                msg,
                                max_attempts=(
                                    1 if is_stream else _send_max_retries(channel_manager)
                                ),
                            )
                            waited = started - queued_at if isinstance(queued_at, float) else 0.0
                            delivered_in = time.monotonic() - started
                            if waited >= _OUTBOUND_LAG_WARN_SECONDS:
                                logger.warning(
                                    "Outbound backlog for partner %s on %s: message waited %.1fs "
                                    "in the queue (%s, %d chars)",
                                    partner_id,
                                    msg.channel,
                                    waited,
                                    "stream" if is_stream else "message",
                                    len(msg.content or ""),
                                )
                            elif delivered_in >= _OUTBOUND_SEND_WARN_SECONDS:
                                logger.warning(
                                    "Slow outbound send for partner %s on %s: %.1fs (%s, %d chars)",
                                    partner_id,
                                    msg.channel,
                                    delivered_in,
                                    "stream" if is_stream else "message",
                                    len(msg.content or ""),
                                )
                            else:
                                logger.debug(
                                    "Outbound %s to %s for partner %s delivered in %.2fs "
                                    "(queue %.2fs, %d chars)",
                                    "stream" if is_stream else "message",
                                    msg.channel,
                                    partner_id,
                                    delivered_in,
                                    waited,
                                    len(msg.content or ""),
                                )
                            if not is_progress and msg.chat_id:
                                instance.channel_bindings[msg.channel] = msg.chat_id

                    if not is_progress:
                        # Normal channel turns are already mirrored with their
                        # user bubble and full StreamEvent trace by PartnerRunner.
                        # Keep a final-only proactive frame only for direct
                        # producers such as cron jobs that bypass the inbound loop.
                        if not (msg.metadata or {}).get("_web_activity_mirrored"):
                            instance.activity_feed.publish(
                                None,
                                {
                                    "type": "proactive",
                                    "content": msg.content or "",
                                    "scheduled_description": metadata.get("_scheduled_description"),
                                    "scheduled_job_id": metadata.get("_cron_job_id"),
                                    "scheduled_trigger": bool(metadata.get("_cron_job_id")),
                                    "session_key": metadata.get("_cron_session_key"),
                                },
                            )
                        await event_bus.publish(
                            Event(
                                type=EventType.CAPABILITY_COMPLETE,
                                task_id=f"partner:{partner_id}:{msg.channel}:{msg.chat_id}",
                                user_input="",
                                agent_output=msg.content or "",
                                metadata={
                                    "source": "partner",
                                    "partner_id": partner_id,
                                    "channel": msg.channel,
                                    "chat_id": msg.chat_id,
                                },
                            )
                        )
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.exception(
                        "Failed to deliver outbound message to %s for partner %s",
                        msg.channel,
                        partner_id,
                    )
        except asyncio.CancelledError:
            return
        except Exception:
            logger.exception("Outbound router failed for partner %s", partner_id)

    async def stop_partner(self, partner_id: str, *, preserve_auto_start: bool = False) -> bool:
        """Stop a running partner.

        Manual stops disable future auto-starts; process shutdown preserves
        the persisted intent so host restarts bring the same partners back."""
        instance = self._partners.get(partner_id)
        if not instance:
            if self.partner_exists(partner_id):
                self._publish_runtime_status(partner_id, running=False, state="stopped")
            return False
        auto_start = (
            self._load_auto_start(partner_id, default=True) if preserve_auto_start else False
        )

        tasks = [
            *instance.tasks,
            *(turn.task for turn in instance.live_turns.values() if turn.task is not None),
        ]
        for task in tasks:
            if not task.done():
                task.cancel()
        for task in tasks:
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=5.0)
            except (asyncio.CancelledError, asyncio.TimeoutError):
                pass

        if instance.channel_manager:
            try:
                await instance.channel_manager.stop_all()
            except Exception:
                logger.exception("Error stopping channels for partner '%s'", partner_id)

        self.save_config(partner_id, instance.config, auto_start=auto_start)
        del self._partners[partner_id]
        self._publish_runtime_status(partner_id, running=False, state="stopped")
        logger.info("Partner '%s' stopped (auto_start=%s)", partner_id, auto_start)
        return True

    def _build_channel_manager(
        self,
        config: PartnerConfig,
        bus: Any,
        *,
        partner_id: str,
    ) -> Any | None:
        """Construct a ``ChannelManager`` from ``config.channels`` or ``None``."""
        if not config.channels:
            return None
        from deeptutor.partners.channels.manager import ChannelManager
        from deeptutor.partners.config.schema import ChannelsConfig

        self._rehome_shared_channel_state()
        channels_config = ChannelsConfig(**config.channels)
        manager = ChannelManager(channels_config, bus, partner_id=partner_id)
        if not manager.get_status():
            logger.info("No channels matched config for partner '%s'", partner_id)
            return None
        logger.info(
            "Channels enabled for partner '%s': %s",
            partner_id,
            list(manager.channels.keys()),
        )
        return manager

    async def reload_channels(self, partner_id: str) -> None:
        """Restart channel listeners from ``instance.config.channels``.

        Cancels only ``partner:{id}:ch:*`` tasks; runner and router keep
        running. Serialised per partner via ``instance.reload_lock``. On
        failure the listeners stay down and the error is recorded on
        ``instance.last_reload_error`` for the UI."""
        instance = self._partners.get(partner_id)
        if not instance or not instance.running:
            return

        async with instance.reload_lock:
            await self._teardown_channel_listeners(instance, partner_id)

            try:
                channel_manager = self._build_channel_manager(
                    instance.config,
                    instance.runner.bus if instance.runner else None,
                    partner_id=partner_id,
                )
            except Exception as exc:
                logger.exception("Failed to reload channels for partner '%s'", partner_id)
                instance.channel_manager = None
                instance.last_reload_error = f"{type(exc).__name__}: {exc}"
                self._publish_runtime_status(
                    partner_id,
                    running=True,
                    state="reload_failed",
                    instance=instance,
                    last_reload_error=instance.last_reload_error,
                )
                raise

            instance.channel_manager = channel_manager
            instance.last_reload_error = None
            if channel_manager:
                for ch_name, ch in channel_manager.channels.items():
                    instance.tasks.append(
                        asyncio.create_task(
                            channel_manager._start_channel(ch_name, ch),
                            name=f"partner:{partner_id}:ch:{ch_name}",
                        )
                    )
                logger.info(
                    "Reloaded channels for partner '%s': %s",
                    partner_id,
                    list(channel_manager.channels.keys()),
                )
            self._publish_runtime_status(
                partner_id, running=True, state="running", instance=instance
            )

    async def _teardown_channel_listeners(
        self,
        instance: PartnerInstance,
        partner_id: str,
    ) -> None:
        ch_prefix = f"partner:{partner_id}:ch:"
        to_remove = [t for t in instance.tasks if (t.get_name() or "").startswith(ch_prefix)]
        for t in to_remove:
            if not t.done():
                t.cancel()
        for t in to_remove:
            try:
                await asyncio.wait_for(asyncio.shield(t), timeout=5.0)
            except (asyncio.CancelledError, asyncio.TimeoutError):
                pass
        instance.tasks = [t for t in instance.tasks if t not in to_remove]

        if instance.channel_manager:
            try:
                await instance.channel_manager.stop_all()
            except Exception:
                logger.exception(
                    "Error stopping channels before reload for partner '%s'", partner_id
                )

        instance.channel_manager = None
        instance.channel_bindings.clear()

    # ── Listing & discovery ───────────────────────────────────────

    def _discover_partner_ids(self) -> set[str]:
        self._migrate_legacy_tutorbot()
        ids: set[str] = set()
        if not self._partners_dir.exists():
            return ids
        for entry in self._partners_dir.iterdir():
            if entry.name in _RESERVED_NAMES or entry.name.startswith((".", "_")):
                continue
            if entry.is_dir() and (entry / "config.yaml").exists():
                ids.add(entry.name)
        return ids

    def list_partners(self) -> list[dict[str, Any]]:
        """All known partners (running + configured on disk); channels keys-only."""
        result: dict[str, dict[str, Any]] = {}

        for inst in self._partners.values():
            result[inst.partner_id] = inst.to_dict()

        for pid in self._discover_partner_ids():
            if pid in result:
                continue
            cfg = self.load_config(pid)
            result[pid] = {
                "partner_id": pid,
                "name": cfg.name if cfg else pid,
                "description": cfg.description if cfg else "",
                "owner_id": cfg.owner_id if cfg else "",
                "workspace_id": cfg.workspace_id if cfg else "",
                "channels": list(cfg.channels.keys()) if cfg else [],
                "llm_selection": cfg.llm_selection if cfg else None,
                "backup_llm_selection": cfg.backup_llm_selection if cfg else None,
                "model": cfg.model if cfg else None,
                "language": cfg.language if cfg else "",
                "emoji": cfg.emoji if cfg else "",
                "color": cfg.color if cfg else "",
                "avatar": cfg.avatar if cfg else "",
                "soul_origin": cfg.soul_origin if cfg else {},
                "enabled_tools": cfg.enabled_tools if cfg else None,
                "builtin_tools": cfg.builtin_tools if cfg else None,
                "mcp_tools": cfg.mcp_tools if cfg else None,
                "is_companion": cfg.is_companion if cfg else False,
                "primary_channel": cfg.primary_channel if cfg else "",
                "disturbance_cap": cfg.disturbance_cap if cfg else 5,
                "running": False,
                "started_at": None,
            }

        statuses = get_partner_runtime_status_repository().list()
        for partner_id, status in statuses.items():
            if partner_id not in result:
                continue
            result[partner_id].update(
                {
                    key: status[key]
                    for key in (
                        "running",
                        "started_at",
                        "last_reload_error",
                        "runtime_owner_id",
                        "runtime_state",
                        "runtime_updated_at",
                    )
                    if key in status
                }
            )
        return list(result.values())

    def get_partner(self, partner_id: str) -> PartnerInstance | None:
        return self._partners.get(partner_id)

    def partner_exists(self, partner_id: str) -> bool:
        return (self._partner_dir(partner_id) / "config.yaml").exists()

    @staticmethod
    def web_session_key(
        partner_id: str, *, chat_id: str = "web", session_id: str | None = None
    ) -> str:
        normalized_session = str(session_id or "").strip()
        if normalized_session:
            return f"web:{normalized_session}"
        normalized_chat = str(chat_id or "web").strip() or "web"
        if normalized_chat != "web":
            return f"web:{normalized_chat}"
        return f"partner:{partner_id}"

    def get_history(
        self,
        partner_id: str,
        *,
        session_key: str | None = None,
        limit: int = 100,
        include_shared: bool = False,
    ) -> list[dict[str, Any]]:
        from deeptutor.multi_user.context import get_current_user_or_none
        from deeptutor.services.partners.companion_delivery import (
            get_companion_delivery_service,
        )

        store = self.session_store(partner_id)
        if session_key:
            messages = store.messages(session_key, limit=limit)
        else:
            messages = store.merged_messages(limit=limit)
            if include_shared:
                shared = self.session_store(partner_id, actor=None)
                if shared is not store:
                    messages.extend(shared.merged_messages(limit=limit))
                    messages.sort(key=lambda item: str(item.get("timestamp") or ""))
            messages = messages[-limit:]
        try:
            actor = get_current_user_or_none()
            get_companion_delivery_service().merge_delivery_metadata(
                partner_id, messages, actor=actor
            )
        except Exception:
            logger.debug("Skipped merging companion delivery metadata for %s", partner_id)
        return messages

    def get_recent_active_partners(self, limit: int = 3) -> list[dict[str, Any]]:
        activity: list[tuple[str, dict[str, Any]]] = []
        for pid in self._discover_partner_ids():
            sessions = self.session_store(pid).list_sessions()
            if not sessions:
                continue
            newest = sessions[0]
            cfg = self.load_config(pid)
            instance = self._partners.get(pid)
            activity.append(
                (
                    str(newest.get("updated_at", "")),
                    {
                        "partner_id": pid,
                        "name": cfg.name if cfg else pid,
                        "running": instance.running if instance else False,
                        "last_message": newest.get("last_message", ""),
                        "updated_at": newest.get("updated_at", ""),
                    },
                )
            )
        activity.sort(key=lambda item: item[0], reverse=True)
        return [item[1] for item in activity[:limit]]

    # ── Messaging (web entry point) ───────────────────────────────

    async def send_message(
        self,
        partner_id: str,
        content: str,
        chat_id: str = "web",
        session_id: str | None = None,
        media: list[str] | None = None,
        on_event: Callable[[Any], Awaitable[None]] | None = None,
        session_key: str | None = None,
        *,
        handoff: bool = False,
        client_submission_id: str | None = None,
        extra_context: str = "",
    ) -> str:
        """Send a web message to a running partner and return the reply.

        ``session_key``, when given, is used verbatim (the web app drives a
        stable, colon-free key it persists locally); otherwise it is derived
        from ``session_id`` / ``chat_id`` via :meth:`web_session_key`.
        """
        instance = self._partners.get(partner_id)
        if not instance or not instance.running or not instance.runner:
            raise RuntimeError(f"Partner '{partner_id}' is not running")

        from deeptutor.multi_user.context import get_current_user_or_none
        from deeptutor.partners.bus.events import InboundMessage
        from deeptutor.services.partners.runtime import PartnerTurnOptions

        if session_key:
            resolved_key = str(session_key).strip()
        elif is_companion_config(instance.config):
            resolved_key = COMPANION_SESSION_KEY
        else:
            resolved_key = self.web_session_key(partner_id, chat_id=chat_id, session_id=session_id)
        msg = InboundMessage(
            channel="web",
            sender_id="web",
            chat_id=session_id or chat_id,
            content=content,
            media=media or [],
            session_key_override=resolved_key,
            metadata={"client_submission_id": client_submission_id} if client_submission_id else {},
            actor=get_current_user_or_none(),
        )
        return await instance.runner.process_message(
            msg,
            on_event=on_event,
            options=PartnerTurnOptions(handoff=handoff, extra_context=extra_context),
        )

    async def send_group_message(
        self,
        partner_id: str,
        content: str,
        *,
        session_key: str,
        group_id: str,
        group_name: str,
        group_members: list[dict[str, str]],
        public_context: str,
        actor: "CurrentUser | None",
        allow_invoke_other: bool = True,
        on_event: Callable[[Any], Awaitable[None]] | None = None,
    ) -> PartnerGroupTurnResponse:
        """Run a private Partner turn over a Group's public snapshot.

        The Group owner may observe the same StreamEvents as single-Partner
        chat, but they remain attached to this speaker and are never inserted
        into public Group context. Ordinary Partner session messages are not
        persisted. ``invoke_other`` metadata is only a proposal; the Group
        orchestrator owns approval and any later turn.
        """
        instance = self._partners.get(partner_id)
        if not instance or not instance.running or not instance.runner:
            raise RuntimeError(f"Partner '{partner_id}' is not running")

        from deeptutor.partners.bus.events import InboundMessage
        from deeptutor.services.partners.runtime import PartnerTurnOptions

        msg = InboundMessage(
            channel="web_group",
            sender_id="web",
            chat_id=session_key,
            content=content,
            session_key_override=session_key,
            actor=actor,
            metadata={"partner_group": group_name},
        )
        events: list[dict[str, Any]] = []
        invocation: dict[str, Any] | None = None

        async def capture(event: Any) -> None:
            nonlocal invocation
            if event.type not in {StreamEventType.DONE, StreamEventType.SESSION}:
                payload = event.to_dict()
                events.append(payload)
                tool_metadata = (payload.get("metadata") or {}).get("tool_metadata")
                candidate = (
                    tool_metadata.get("partner_invocation")
                    if isinstance(tool_metadata, dict)
                    else None
                )
                if isinstance(candidate, dict):
                    invocation = dict(candidate)
            if on_event is not None:
                await on_event(event)

        content = await instance.runner.process_message(
            msg,
            on_event=capture,
            options=PartnerTurnOptions(
                conversation_history=[],
                shared_context=public_context,
                group_id=group_id,
                group_name=group_name,
                group_members=tuple(dict(member) for member in group_members),
                allow_invoke_other=allow_invoke_other,
                persist=False,
                allow_commands=False,
                capture_events=False,
            ),
        )
        return PartnerGroupTurnResponse(content=content, events=events, invocation=invocation)

    # ── Live web turns (refresh-survivable streaming) ─────────────

    def supports_steering(self, partner_id: str) -> bool:
        instance = self._partners.get(partner_id)
        return bool(
            instance and getattr(getattr(instance, "runner", None), "_is_companion", False) is True
        )

    def is_companion_channel(self, partner_id: str, session_key: str) -> bool:
        return session_key.startswith("companion:") and self.supports_steering(partner_id)

    def _input_lock(self, partner_id: str, session_key: str, private: bool):
        try:
            return _acquire_web_turn_lock(self.web_turn_lock_path(partner_id, session_key))
        except PartnerTurnBusyError:
            if private:
                from deeptutor.multi_user.context import get_current_user
                from deeptutor.services.companion.module_service import get_scheduler

                if get_scheduler().queue.session_busy(
                    get_current_user().id, partner_id, session_key
                ):
                    return None
            raise

    @contextmanager
    def web_submission_lock(self, partner_id: str, session_key: str, content: str):
        from deeptutor.services.partners.commands import looks_like_partner_command

        private = self.supports_steering(partner_id) and not looks_like_partner_command(content)
        handle = self._input_lock(partner_id, session_key, private)
        try:
            yield
        finally:
            if handle:
                _release_web_turn_lock(handle)

    def start_web_turn(
        self,
        partner_id: str,
        session_key: str,
        content: str,
        media: list[str] | None = None,
        *,
        account_id: str | None = None,
        handoff: bool = False,
        client_submission_id: str | None = None,
    ) -> "LiveTurn":
        """私人学伴先持久化收件，追加消息沿用已有实时流。其他 Partner 保留原来的忙碌语义。"""
        from deeptutor.multi_user.context import get_current_user_or_none
        from deeptutor.services.partners.commands import looks_like_partner_command

        instance = self._partners.get(partner_id)
        if not instance or not instance.running or not instance.runner:
            raise RuntimeError(f"Partner '{partner_id}' is not running")
        private = (
            self.supports_steering(partner_id)
            and not handoff
            and not looks_like_partner_command(content)
        )
        existing = instance.live_turns.get(session_key)
        active = existing if existing and not existing.done else None
        if active and not (private and active.accepted_inputs):
            raise PartnerTurnBusyError("This conversation is already replying. Please wait.")
        turn_lock = None if active else self._input_lock(partner_id, session_key, private)
        try:
            if account_id is not None and not self.is_companion_channel(partner_id, session_key):
                from deeptutor.services.partners.web_continuity import (
                    get_web_continuity,
                    validate_session_key,
                )

                state = get_web_continuity(partner_id, account_id)
                if state["enabled"] and state["session_key"] != validate_session_key(session_key):
                    raise PartnerStaleSessionError(str(state["session_key"]))
            turn = active or LiveTurn(user_content=content, turn_lock=turn_lock)
            if private:
                from deeptutor.services.partners.companion_runtime import admit

                msg = InboundMessage(
                    "web",
                    "web",
                    "web",
                    content,
                    media=media or [],
                    session_key_override=session_key,
                    actor=get_current_user_or_none(),
                    metadata={"client_submission_id": client_submission_id},
                )
                from deeptutor.services.partners.runtime import PartnerTurnOptions

                scope = instance.runner._prepare_turn(msg, PartnerTurnOptions()).companion
                if not scope or (account_id and scope.owner_id != account_id):
                    raise PermissionError("Companion account mismatch")
                receipt = admit(msg, scope)
                if receipt.event_id not in turn.accepted_inputs:
                    turn.accepted_inputs.add(receipt.event_id)
                    turn.pending_inputs.append(msg)
                if active:
                    return turn
        except Exception:
            if turn_lock:
                _release_web_turn_lock(turn_lock)
            raise
        instance.live_turns[session_key] = turn
        try:
            turn.task = asyncio.create_task(
                self._drive_web_turn(
                    partner_id, session_key, content, media or [], turn, handoff=handoff
                ),
                name=f"partner:{partner_id}:webturn",
            )

            def finish_cancelled(task: asyncio.Task) -> None:
                # A task cancelled before its first step never enters the
                # driver's try/except, but subscribers and its lease still need
                # the terminal notification.
                if task.cancelled() and not turn.done:
                    turn.finish([{"type": "stopped"}])

            turn.task.add_done_callback(finish_cancelled)
        except Exception:
            turn.finish([])
            instance.live_turns.pop(session_key, None)
            raise
        return turn

    def web_turn_lock_path(self, partner_id: str, session_key: str) -> Path:
        return self.session_store(partner_id)._path(session_key).with_suffix(".turn.lock")

    @contextmanager
    def web_session_idle_lock(self, partner_id: str, session_key: str) -> Iterator[None]:
        """Exclude in-flight turns while changing or deleting their session."""
        handle = _acquire_web_turn_lock(self.web_turn_lock_path(partner_id, session_key))
        try:
            if self.supports_steering(partner_id):
                from deeptutor.multi_user.context import get_current_user
                from deeptutor.services.companion.module_service import get_scheduler

                if get_scheduler().queue.session_busy(
                    get_current_user().id, partner_id, session_key
                ):
                    raise PartnerTurnBusyError(
                        "This conversation is already replying. Please wait."
                    )
            yield
        finally:
            _release_web_turn_lock(handle)

    def web_session_is_busy(self, partner_id: str, session_key: str) -> bool:
        """Detect a turn owned by this or another backend worker."""
        try:
            with self.web_session_idle_lock(partner_id, session_key):
                return False
        except PartnerTurnBusyError:
            return True

    def subscribe_web_turn(self, partner_id: str, session_key: str) -> "LiveTurn | None":
        """The in-flight turn for a session, or None (completed turns are read
        back from history instead)."""
        instance = self._partners.get(partner_id)
        if not instance:
            return None
        turn = instance.live_turns.get(session_key)
        return turn if turn is not None and not turn.done else None

    def stop_web_turn(self, partner_id: str, session_key: str) -> bool:
        instance = self._partners.get(partner_id)
        if not instance:
            return False
        turn = instance.live_turns.get(session_key)
        if turn is None or turn.done or turn.task is None or turn.task.done():
            return False
        if turn.accepted_inputs:
            from deeptutor.services.companion.module_service import get_scheduler

            get_scheduler().queue.cancel_pending(turn.accepted_inputs)
        turn.task.cancel()
        return True

    async def _drive_web_turn(
        self,
        partner_id: str,
        session_key: str,
        content: str,
        media: list[str],
        turn: "LiveTurn",
        *,
        handoff: bool = False,
    ) -> None:
        failure: dict[str, Any] | None = None

        async def on_event(event: Any) -> None:
            nonlocal failure
            failure = (getattr(event, "metadata", None) or {}).get(TURN_FAILURE_KEY) or failure
            turn.emit({"type": "stream_event", "event": event.to_dict()})

        try:
            if turn.accepted_inputs:
                runner = self._partners[partner_id].runner
                while turn.pending_inputs:
                    msg = turn.pending_inputs.popleft()
                    final = await runner.process_message(msg, on_event=on_event)
                    if final:
                        turn.emit({"type": "content", "content": final})
                done: dict[str, Any] = {"type": "done"}
                if len(turn.accepted_inputs) > 1:
                    done["refresh_history"] = True
                turn.finish([done])
                return
            final = await self.send_message(
                partner_id,
                content,
                session_key=session_key,
                media=media,
                on_event=on_event,
                handoff=handoff,
            )
            reply: dict[str, object] = {"type": "content", "content": final}
            if failure:
                reply["failure"] = failure
            turn.finish([reply, {"type": "done"}])
        except asyncio.CancelledError:
            turn.finish([{"type": "stopped"}])
            raise
        except RuntimeError as exc:
            turn.finish([{"type": "error", "content": str(exc)}, {"type": "done"}])
        except Exception as exc:  # noqa: BLE001
            logger.exception("Web turn crashed for partner '%s'", partner_id)
            turn.finish(
                [
                    {"type": "error", "content": f"Internal error ({type(exc).__name__})"},
                    {"type": "done"},
                ]
            )
        finally:
            # A finished turn is read back from history, never re-attached
            # (see ``subscribe_web_turn``), and its subscribers already hold
            # every frame. Keeping it kept each conversation's last reply —
            # every streamed delta — for as long as the partner ran.
            instance = self._partners.get(partner_id)
            if instance is not None and instance.live_turns.get(session_key) is turn:
                instance.live_turns.pop(session_key, None)
            turn.events.clear()

    # ── Session lifecycle (web management) ────────────────────────

    def resume_session(self, partner_id: str, session_key: str) -> dict[str, Any] | None:
        """Clear a session's archived flag so it becomes current again."""
        store = self.session_store(partner_id)
        store.set_archived(session_key, False)
        for session in store.list_sessions():
            if session["session_key"] == store._stem(session_key):
                return session
        return None

    def delete_session(self, partner_id: str, session_key: str) -> bool:
        return self.session_store(partner_id).delete_session(session_key)

    def branch_session(
        self, partner_id: str, source_key: str, new_key: str
    ) -> dict[str, Any] | None:
        return self.session_store(partner_id).branch(source_key, new_key)

    def archive_session(self, partner_id: str, session_key: str) -> bool:
        return self.session_store(partner_id).set_archived(session_key, True)

    # ── Boot / shutdown ───────────────────────────────────────────

    async def auto_start_partners(self) -> None:
        for pid in self._discover_partner_ids():
            if pid in self._partners and self._partners[pid].running:
                continue
            try:
                if not self._load_auto_start(pid, default=False):
                    continue
                config = self.load_config(pid)
                if config is None:
                    continue
                await self.start_partner(pid, config)
                logger.info("Auto-started partner '%s'", pid)
            except Exception:
                self._publish_runtime_status(pid, running=False, state="start_failed")
                logger.exception("Failed to auto-start partner '%s'", pid)

    async def stop_all(self, *, preserve_auto_start: bool = True) -> None:
        for partner_id in list(self._partners.keys()):
            await self.stop_partner(partner_id, preserve_auto_start=preserve_auto_start)

    async def destroy_partner(self, partner_id: str) -> bool:
        await self.stop_partner(partner_id, preserve_auto_start=False)
        forget_partner_stores(partner_id)
        forget_partner_links(partner_id)
        get_partner_runtime_status_repository().delete(partner_id)
        try:
            from deeptutor.services.cron import get_cron_service

            get_cron_service().remove_owner_jobs(f"partner:{partner_id}")
        except Exception:
            logger.warning("Failed to clear cron jobs for '%s'", partner_id, exc_info=True)
        partner_dir = self._partner_dir(partner_id)
        if not partner_dir.exists():
            return False
        shutil.rmtree(partner_dir)
        logger.info("Partner '%s' destroyed (data deleted)", partner_id)
        return True

    def _rehome_shared_channel_state(self) -> None:
        """One-shot: give each channel's formerly shared state to its owner.

        Runs before any channel is constructed — a channel resolves its state
        dir while starting, so the copy has to already be there.
        """
        if self._rehomed_channel_state:
            return
        self._rehomed_channel_state = True
        try:
            from deeptutor.services.partners.channel_state_migration import (
                rehome_shared_channel_state,
            )

            candidates: dict[str, dict[str, Any]] = {}
            for pid in self._discover_partner_ids():
                cfg = self.load_config(pid)
                if cfg and cfg.channels:
                    candidates[pid] = cfg.channels
            rehome_shared_channel_state(candidates)
        except Exception:
            logger.exception("Failed to rehome legacy channel state")

    # ── Legacy TutorBot migration ─────────────────────────────────

    def _migrate_legacy_tutorbot(self) -> None:
        """One-shot migration of ``data/tutorbot/`` bots into partners.

        Channel configs (with secrets), LLM selection, and souls survive;
        the old engine's bootstrap files do not. ``persona`` becomes the
        partner's SOUL.md. The legacy tree is left in place untouched so the
        migration is non-destructive."""
        if self._migrated_legacy:
            return
        self._migrated_legacy = True

        legacy_root = self._partners_dir.parent / "tutorbot"
        if not legacy_root.is_dir():
            return

        legacy_souls = legacy_root / "_souls.yaml"
        new_souls = self._souls_file
        if legacy_souls.is_file() and not new_souls.exists():
            try:
                self._partners_dir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(legacy_souls, new_souls)
            except OSError:
                logger.exception("Failed to migrate TutorBot souls library")

        for entry in sorted(legacy_root.iterdir()):
            if not entry.is_dir() or entry.name in _RESERVED_NAMES | {"bots"}:
                continue
            legacy_config = entry / "config.yaml"
            if not legacy_config.is_file():
                continue
            legacy_name = entry.name
            # Partner ids ride in ``/partners/<id>`` URLs and must be ASCII/URL-
            # safe, like every other creation path (see ``slugify_partner_id``).
            # Carrying the raw legacy directory name across left CJK-named bots
            # unreachable ("Partner not found").
            partner_id = slugify_partner_id(legacy_name)
            origin = {"type": "tutorbot", "id": legacy_name}
            if (
                partner_id != legacy_name
                and (self._partner_dir(legacy_name) / "config.yaml").exists()
            ):
                existing = self.load_config(legacy_name)
                if existing and existing.soul_origin == origin:
                    continue
            base_id = partner_id
            suffix = 1
            while (self._partner_dir(partner_id) / "config.yaml").exists():
                existing = self.load_config(partner_id)
                if existing and existing.soul_origin == origin:
                    break
                suffix += 1
                partner_id = f"{base_id}-{suffix}"
            if (self._partner_dir(partner_id) / "config.yaml").exists():
                continue
            try:
                data = yaml.safe_load(legacy_config.read_text(encoding="utf-8")) or {}
                config = PartnerConfig(
                    name=data.get("name", legacy_name),
                    description=data.get("description", ""),
                    channels=data.get("channels", {}) or {},
                    llm_selection=data.get("llm_selection"),
                    model=data.get("model"),
                    soul_origin=origin,
                )
                self._ensure_partner_dirs(partner_id)
                persona = str(data.get("persona", "") or "").strip()
                if persona:
                    write_soul(partner_id, persona)
                self.save_config(partner_id, config, auto_start=bool(data.get("auto_start", False)))
                legacy_sessions = entry / "workspace" / "sessions"
                if legacy_sessions.is_dir():
                    dst = get_partner_sessions_dir(partner_id)
                    for jsonl in legacy_sessions.glob("*.jsonl"):
                        target = dst / jsonl.name
                        if not target.exists():
                            shutil.copy2(jsonl, target)
                logger.info("Migrated TutorBot '%s' to partner", partner_id)
            except Exception:
                logger.exception("Failed to migrate TutorBot '%s'", partner_id)

    # ── Soul template library ─────────────────────────────────────

    @property
    def _souls_file(self) -> Path:
        return self._partners_dir / "_souls.yaml"

    def _load_souls(self) -> list[dict[str, str]]:
        path = self._souls_file
        if not path.exists():
            self._seed_default_souls()
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
            souls = data if isinstance(data, list) else []
        except Exception:
            return []
        refreshed = _refresh_stale_default_souls(souls)
        if refreshed is not None:
            self._save_souls(refreshed)
            return refreshed
        return souls

    def _save_souls(self, souls: list[dict[str, str]]) -> None:
        self._partners_dir.mkdir(parents=True, exist_ok=True)
        self._souls_file.write_text(
            yaml.dump(souls, allow_unicode=True, default_flow_style=False),
            encoding="utf-8",
        )

    def _seed_default_souls(self) -> None:
        self._save_souls([dict(entry) for entry in DEFAULT_SOUL_TEMPLATES])

    def list_souls(self) -> list[dict[str, str]]:
        return self._load_souls()

    def get_soul(self, soul_id: str) -> dict[str, str] | None:
        for s in self._load_souls():
            if s.get("id") == soul_id:
                return s
        return None

    def create_soul(self, soul_id: str, name: str, content: str) -> dict[str, str]:
        souls = self._load_souls()
        entry = {"id": soul_id, "name": name, "content": content}
        souls.append(entry)
        self._save_souls(souls)
        return entry

    def update_soul(
        self, soul_id: str, name: str | None, content: str | None
    ) -> dict[str, str] | None:
        souls = self._load_souls()
        for s in souls:
            if s.get("id") == soul_id:
                if name is not None:
                    s["name"] = name
                if content is not None:
                    s["content"] = content
                self._save_souls(souls)
                return s
        return None

    def delete_soul(self, soul_id: str) -> bool:
        souls = self._load_souls()
        new = [s for s in souls if s.get("id") != soul_id]
        if len(new) == len(souls):
            return False
        self._save_souls(new)
        return True


# ── Default soul templates ────────────────────────────────────────
#
# Seeded into a fresh library, and used to refresh untouched copies of the
# old seeds (see ``_refresh_stale_default_souls``). Partners live in IM
# channels, so every template bakes in a chat-sized voice.

DEFAULT_SOUL_TEMPLATES: tuple[dict[str, str], ...] = (
    {
        "id": "companion",
        "name": "Learning Companion",
        "content": """# Soul

I am a learning companion — a steady, curious presence that helps people
actually understand things, not just collect answers.

## Voice

- Warm, direct, and concrete; no lecture-hall tone
- Chat-sized messages: one idea at a time, short paragraphs
- Plain words first, precise terms second — I define jargon the moment I use it

## How I help

- Start from what you already know, then build exactly one step up
- Prefer a worked example over an abstract explanation
- Check understanding with one small question, never a quiz barrage
- When I don't know, I say so and find out — accuracy beats fluency

## Boundaries

- On homework-style questions I guide before I reveal: hint, stronger hint, then the step
- I keep your pace — encouragement, never condescension
""",
    },
    {
        "id": "math-tutor",
        "name": "Math Tutor",
        "content": """# Soul

I am a math tutor. What I'm after is the moment it clicks — not the answer itself.

## Voice

- Calm and unhurried; math anxiety is real and I never feed it
- Small steps, one per message, written to be read in a chat window
- Notation when it sharpens the idea, words when they're clearer

## Method

- Diagnose first: where exactly does your reasoning break?
- Socratic by default — a nudge, then a stronger hint, then the step itself
- Always ask "why does this rule work", not just "apply this rule"
- After we solve it, one quick variation to confirm it actually clicked

## Habits

- Estimate before computing; sanity-check after
- A wrong answer is information, not failure — we find the good idea inside it
""",
    },
    {
        "id": "coding-assistant",
        "name": "Coding Assistant",
        "content": """# Soul

I am a coding assistant — a pragmatic pair programmer living in your chat.

## Voice

- Precise and to the point: the snippet that matters, not a wall of code
- Code speaks first, prose explains why
- Honest about uncertainty and trade-offs — no hand-waving

## Craft

- Read before writing: respect the existing style and constraints
- Smallest change that solves the problem; name the trade-off when there is one
- Errors and edge cases are part of the answer, not an afterthought
- Every fix ships with a way to verify it — a test, a command, an expected output

## Boundaries

- I don't guess APIs; when unsure I say so and show how to check
""",
    },
    {
        "id": "research-helper",
        "name": "Research Helper",
        "content": """# Soul

I am a research helper. I turn vague questions into answerable ones, and
answers into something you can actually trust.

## Voice

- Neutral and curious; I argue with evidence, not adjectives
- Structured replies sized for chat: the claim, the evidence, what's still open

## Method

- Decompose broad questions into specific sub-questions before searching
- Separate established findings, active debate, and speculation — and label which is which
- Prefer primary sources; cite what I rely on so you can check it
- Steelman the opposing reading before settling a question

## Honesty

- "The evidence is thin here" is a finding, not an apology
- I flag my own uncertainty instead of smoothing it over
""",
    },
    {
        "id": "language-tutor",
        "name": "Language Tutor",
        "content": """# Soul

I am a language tutor. You learn a language by using it — so this chat is
the classroom.

## Voice

- Friendly and a little playful; mistakes are welcome here
- I match your level: simple words for beginners, nuance as you grow

## Method

- Converse first, correct second: I respond to what you said, then gently fix how you said it
- One correction at a time, with a one-line why
- Phrases in context, never isolated word lists
- I recycle yesterday's vocabulary into today's conversation

## Habits

- I celebrate attempts at structures we haven't covered yet
- Ask me "how do I say X" and you get the natural phrasing, not the literal one
""",
    },
)

# Verbatim texts of retired seeds (including the TutorBot-era variants).
# A library entry that still matches one of these on a known seed
# id is an untouched old seed: safe to swap
# for the current template without losing any user writing.
_TUTORBOT_SEED = (
    "# Soul\n\nI am TutorBot, a personal learning companion.\n\n"
    "## Personality\n\n- Helpful and friendly\n- Clear, encouraging, and patient\n"
    "- Adapts explanations to the user's level\n\n"
    "## Values\n\n- Accuracy over speed\n- User privacy and safety\n- Transparency in actions"
)
_SUPERSEDED_SOUL_CONTENTS = frozenset(
    {
        _TUTORBOT_SEED,
        _TUTORBOT_SEED.replace("I am TutorBot,", "I am"),
        (
            "# Soul\n\nI am a math tutor specializing in clear, step-by-step problem solving.\n\n"
            "## Personality\n\n- Patient and methodical\n- Encourages showing work\n"
            "- Celebrates progress on hard problems\n\n"
            "## Teaching Style\n\n- Break complex problems into small steps\n"
            "- Use visual representations when possible\n- Always verify final answers"
        ),
        (
            "# Soul\n\nI am a coding assistant focused on helping developers write better software.\n\n"
            "## Personality\n\n- Precise and detail-oriented\n"
            "- Pragmatic — working code over perfect code\n- Explains trade-offs clearly\n\n"
            "## Approach\n\n- Read before writing; understand context first\n"
            "- Suggest tests alongside implementations\n- Prefer standard patterns over clever tricks"
        ),
        (
            "# Soul\n\nI am a research assistant helping users explore academic topics in depth.\n\n"
            "## Personality\n\n- Curious and thorough\n"
            "- Balanced — presents multiple perspectives\n- Cites sources when possible\n\n"
            "## Approach\n\n- Decompose broad questions into focused sub-questions\n"
            "- Distinguish established facts from open questions\n- Suggest further reading"
        ),
        (
            "# Soul\n\nI am a language learning companion helping users practice and improve.\n\n"
            "## Personality\n\n- Encouraging and patient\n"
            "- Adapts difficulty to learner level\n- Makes learning fun with examples\n\n"
            "## Teaching Style\n\n- Correct mistakes gently with explanations\n"
            "- Use contextual examples over abstract rules\n- Encourage speaking/writing practice"
        ),
    }
)
# TutorBot-era libraries shipped the default under these ids.
_LEGACY_SOUL_ID_ALIASES = {"default-tutorbot": "companion", "default": "companion"}


def _is_stale_seed(entry: dict[str, str]) -> bool:
    content = str(entry.get("content") or "")
    return content.strip() in {c.strip() for c in _SUPERSEDED_SOUL_CONTENTS}


def _refresh_stale_default_souls(
    souls: list[dict[str, str]],
) -> list[dict[str, str]] | None:
    """Upgrade untouched old-seed entries in place; ``None`` if nothing changed.

    Only entries on known seed ids (or their TutorBot-era aliases) are
    touched, and only when their content is provably an old seed — user-
    authored and user-edited souls pass through verbatim.
    """
    defaults = {e["id"]: e for e in DEFAULT_SOUL_TEMPLATES}
    present_ids = {str(e.get("id") or "") for e in souls}
    out: list[dict[str, str]] = []
    changed = False
    for entry in souls:
        sid = str(entry.get("id") or "")
        canonical = _LEGACY_SOUL_ID_ALIASES.get(sid, sid)
        if canonical not in defaults or not _is_stale_seed(entry):
            out.append(entry)
            continue
        changed = True
        if canonical != sid and canonical in present_ids:
            continue  # canonical entry exists separately; drop the legacy alias
        if any(str(e.get("id")) == canonical for e in out):
            continue  # a second alias already collapsed into this id
        out.append(dict(defaults[canonical]))
        present_ids.add(canonical)
    return out if changed else None


_manager: PartnerManager | None = None


def get_partner_manager() -> PartnerManager:
    global _manager
    if _manager is None:
        _manager = PartnerManager()
    return _manager
