"""WeChat reminders for the parent.

* Every evening at ``daily_at`` (21:00 Asia/Shanghai by default) each learner's
  day goes out: a summary if she studied, a reminder if she did not. Started
  late (the computer was asleep at nine)? It is sent when the server comes up,
  until midnight. ``notices`` in the admin CoCo database makes it once a day.
* A redemption is announced the moment she exchanges points.

Messages go to the WeChat Official Account test account set up in
``wechat_mp.json`` (see :mod:`deeptutor.coco.wechat_mp`). Until it is, they go
through a running DeepTutor Partner's channel (personal WeChat by default),
straight onto its outbound bus: no LLM turn, the text is ours. That bot cannot
push once the parent has been silent for about a day, and a refused push is
not reported back.
Settings: ``workspace/coco/notify.json`` in the admin account, all optional::

    {"enabled": true, "partner_id": "coco", "channel": "weixin",
     "chat_id": "", "daily_at": "21:00"}

An empty ``chat_id`` means the one WeChat user who has talked to the bot.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, fields
from datetime import datetime
from datetime import time as clock
import json
import logging
from pathlib import Path
import time
from typing import Any

from deeptutor.coco.accounts import learner_accounts, learner_databases
from deeptutor.coco.daily import Notice, daily_notice
from deeptutor.coco.store import DAY_ZONE, CocoStore, db_path
from deeptutor.coco.wechat_mp import SETTINGS_NAME as MP_SETTINGS_NAME
from deeptutor.coco.wechat_mp import load_mp_settings, send_mp
from deeptutor.multi_user.paths import get_admin_path_service

logger = logging.getLogger(__name__)

SETTINGS_NAME = "notify.json"
DAILY_KIND = "daily"
CHECK_EVERY_S = 60
RETRY_AFTER_S = 600


@dataclass(frozen=True)
class NotifySettings:
    enabled: bool = True
    partner_id: str = "coco"
    channel: str = "weixin"
    chat_id: str = ""
    daily_at: str = "21:00"

    @property
    def daily_time(self) -> clock:
        try:
            return clock.fromisoformat(self.daily_at)
        except ValueError:
            return clock(21, 0)


Sender = Callable[[NotifySettings, Notice], Awaitable[bool]]


def _admin_dir() -> Path:
    return db_path(get_admin_path_service()).parent


def load_settings(path: Path | None = None) -> NotifySettings:
    path = path or _admin_dir() / SETTINGS_NAME
    try:
        raw = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except (OSError, ValueError):
        logger.warning("CoCo notify settings unreadable, using defaults: %s", path)
        raw = {}
    known = {field.name: field.type for field in fields(NotifySettings)}
    values: dict[str, Any] = {
        key: value
        for key, value in (raw if isinstance(raw, dict) else {}).items()
        if key in known and isinstance(value, bool if key == "enabled" else str)
    }
    return NotifySettings(**values)


def _only_chat(settings: NotifySettings) -> str:
    """The single user who has talked to the bot (the parent), if exactly one."""
    from deeptutor.partners.config.paths import get_partner_channel_dir

    state = get_partner_channel_dir(settings.partner_id, settings.channel) / "account.json"
    try:
        users = list(json.loads(state.read_text(encoding="utf-8")).get("context_tokens") or {})
    except (OSError, ValueError, AttributeError):
        return ""
    if len(users) != 1:
        logger.warning("CoCo notify: %d WeChat users found; set chat_id in notify.json", len(users))
        return ""
    return str(users[0])


async def send_via_partner(settings: NotifySettings, text: str) -> bool:
    """Put ``text`` on the partner's outbound bus; False if it cannot be sent now."""
    try:
        from deeptutor.partners.bus.events import OutboundMessage
        from deeptutor.services.partners import get_partner_manager
    except ImportError:
        logger.warning("CoCo notify: partners module is not installed")
        return False
    instance = get_partner_manager().get_partner(settings.partner_id)
    if instance is None or not instance.running or instance.runner is None:
        logger.warning("CoCo notify: partner %r is not running", settings.partner_id)
        return False
    chat_id = settings.chat_id or _only_chat(settings)
    if not chat_id:
        return False
    await instance.runner.bus.publish_outbound(
        OutboundMessage(channel=settings.channel, chat_id=chat_id, content=text)
    )
    return True


async def send_notice(settings: NotifySettings, notice: Notice) -> bool:
    """The Official Account test account once it is set up, else the Partner bot.

    The test account reports whether WeChat accepted each message, so a
    failed evening summary is retried. The Partner bot only queues it.
    """
    mp = load_mp_settings(_admin_dir() / MP_SETTINGS_NAME)
    if mp is not None:
        return await send_mp(mp, notice.text, notice.fields)
    return await send_via_partner(settings, notice.text)


async def send_daily(now: float, settings: NotifySettings, send: Sender) -> bool:
    """Send today's message for every learner not yet told. False if one failed."""
    local = datetime.fromtimestamp(now, DAY_ZONE)
    if not settings.enabled or local.time() < settings.daily_time:
        return True
    notices = CocoStore(db_path(get_admin_path_service()))
    all_sent = True
    for user_id, _username in learner_accounts():
        key = f"{local.date().isoformat()}:{user_id}"
        if not await asyncio.to_thread(notices.claim_notice, DAILY_KIND, key, now):
            continue
        try:
            found = learner_databases(user_id)
            if found is None:
                continue
            name, databases = found
            notice = await asyncio.to_thread(daily_notice, name, databases, local.date(), DAY_ZONE)
            sent = await send(settings, notice)
        except Exception:  # one learner's broken data must not stop the others
            logger.exception("CoCo daily summary failed for %s", user_id)
            sent = False
        if not sent:
            all_sent = False
            await asyncio.to_thread(notices.release_notice, DAILY_KIND, key)
    return all_sent


async def _daily_loop(send: Sender) -> None:
    retry_at = 0.0
    while True:
        now = time.time()
        if now >= retry_at:
            try:
                ok = await send_daily(now, load_settings(), send)
            except Exception:
                logger.exception("CoCo daily reminder check failed")
                ok = False
            retry_at = 0.0 if ok else now + RETRY_AFTER_S
        await asyncio.sleep(CHECK_EVERY_S)


_tasks: set[asyncio.Task[Any]] = set()


def _keep(task: asyncio.Task[Any]) -> None:
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


def notify_soon(text: str, send: Sender = send_notice) -> None:
    """Fire-and-forget a message (e.g. a redemption); failures are only logged."""

    async def deliver() -> None:
        try:
            settings = load_settings()
            if settings.enabled and not await send(settings, Notice(text)):
                logger.warning("CoCo notice not sent")
        except Exception:
            logger.exception("CoCo notice failed")

    try:
        _keep(asyncio.get_running_loop().create_task(deliver()))
    except RuntimeError:  # no event loop (CLI/tests): nothing to notify through
        logger.debug("CoCo notice skipped: no running event loop")


async def start_service(application_container: Any) -> None:
    _keep(asyncio.get_running_loop().create_task(_daily_loop(send_notice)))


async def stop_service(application_container: Any) -> None:
    for task in list(_tasks):
        task.cancel()
    await asyncio.gather(*_tasks, return_exceptions=True)
