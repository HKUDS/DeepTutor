"""Push CoCo notices through a WeChat Official Account test account.

A 公众平台测试号 can send template messages to anyone who follows it, at any
time — unlike the personal-WeChat Partner bot, whose pushes are refused once
the parent has not written to it for about a day. Settings live in the admin
account's ``workspace/coco/wechat_mp.json``::

    {"appid": "wx…", "appsecret": "…", "template_id": "…",
     "daily_template_id": "…", "openids": ["o…", "o…"]}

WeChat shows only the first line of a template value, so a message cannot be
one multi-line value. ``template_id`` is a one-line template whose content is
``内容：{{content.DATA}}`` (a value without a ``名称：`` label is not shown at
all); other messages go there squeezed onto one line. ``daily_template_id``
(optional) is the evening summary's template, one labelled line per field::

    孩子：{{who.DATA}}
    视频：{{video.DATA}}
    练习：{{practice.DATA}}
    错题：{{wrong.DATA}}
    提问：{{ask.DATA}}
    积分：{{points.DATA}}

Until appid, appsecret, template_id and an openid are filled in, the file is
ignored and notices fall back to the Partner bot.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
import json
import logging
from pathlib import Path
import time
from typing import Any

import httpx

logger = logging.getLogger(__name__)

SETTINGS_NAME = "wechat_mp.json"
API = "https://api.weixin.qq.com/cgi-bin"
TIMEOUT_S = 15.0
#: Refresh the access token this long before WeChat says it expires.
TOKEN_MARGIN_S = 300
#: errcodes meaning the access token is no longer valid.
TOKEN_INVALID = frozenset({40001, 40014, 42001})


@dataclass(frozen=True)
class MpSettings:
    appid: str
    appsecret: str
    template_id: str
    openids: tuple[str, ...]
    daily_template_id: str = ""


def _text(raw: dict[str, Any], key: str) -> str:
    value = raw.get(key)
    return value.strip() if isinstance(value, str) else ""


def load_mp_settings(path: Path) -> MpSettings | None:
    """The settings, or None while the file is missing or not filled in."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
    except (OSError, ValueError):
        logger.warning("CoCo WeChat MP settings unreadable: %s", path)
        return None
    if not isinstance(raw, dict):
        return None
    openids = raw.get("openids")
    ids = tuple(
        o.strip()
        for o in (openids if isinstance(openids, list) else [])
        if isinstance(o, str) and o.strip()
    )
    settings = MpSettings(
        _text(raw, "appid"),
        _text(raw, "appsecret"),
        _text(raw, "template_id"),
        ids,
        _text(raw, "daily_template_id"),
    )
    if not (settings.appid and settings.appsecret and settings.template_id and settings.openids):
        return None
    return settings


class MpError(RuntimeError):
    """WeChat refused a call; ``code`` is its errcode."""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(f"errcode={code}: {message}")
        self.code = code


# appid -> (access token, expires at)
_tokens: dict[str, tuple[str, float]] = {}


def _checked(response: httpx.Response) -> dict[str, Any]:
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, dict):
        raise MpError(-1, "unexpected response")
    code = data.get("errcode", 0)
    if code:
        raise MpError(int(code), str(data.get("errmsg", "")))
    return data


async def _token(
    client: httpx.AsyncClient, settings: MpSettings, now: float, *, fresh: bool
) -> str:
    cached = _tokens.get(settings.appid)
    if cached and not fresh and now < cached[1]:
        return cached[0]
    data = _checked(
        await client.get(
            f"{API}/token",
            params={
                "grant_type": "client_credential",
                "appid": settings.appid,
                "secret": settings.appsecret,
            },
        )
    )
    token = str(data["access_token"])
    expires = float(data.get("expires_in", 7200))
    _tokens[settings.appid] = (token, now + max(expires - TOKEN_MARGIN_S, 60))
    return token


def one_line(text: str) -> str:
    """WeChat drops everything after a line break in a template value."""
    return " ".join(line.strip() for line in text.splitlines() if line.strip())


def template_payload(
    settings: MpSettings, text: str, fields: Sequence[tuple[str, str]] = ()
) -> tuple[str, dict[str, dict[str, str]]]:
    """(template id, data): the labelled template when there is one for these
    fields, else the one-line 「内容」 template."""
    if fields and settings.daily_template_id:
        return settings.daily_template_id, {key: {"value": one_line(v)} for key, v in fields}
    return settings.template_id, {"content": {"value": one_line(text)}}


async def _send_one(
    client: httpx.AsyncClient,
    settings: MpSettings,
    openid: str,
    payload: tuple[str, dict[str, dict[str, str]]],
    now: float,
) -> None:
    template_id, data = payload
    body = {"touser": openid, "template_id": template_id, "data": data}
    for fresh in (False, True):
        token = await _token(client, settings, now, fresh=fresh)
        try:
            _checked(
                await client.post(
                    f"{API}/message/template/send",
                    params={"access_token": token},
                    content=json.dumps(body, ensure_ascii=False).encode("utf-8"),
                    headers={"Content-Type": "application/json; charset=utf-8"},
                )
            )
            return
        except MpError as error:
            if fresh or error.code not in TOKEN_INVALID:
                raise


async def send_mp(
    settings: MpSettings,
    text: str,
    fields: Sequence[tuple[str, str]] = (),
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    clock: Callable[[], float] = time.time,
) -> bool:
    """Send to every follower listed; True if at least one got it."""
    payload = template_payload(settings, text, fields)
    delivered = 0
    async with httpx.AsyncClient(timeout=TIMEOUT_S, transport=transport) as client:
        for openid in settings.openids:
            try:
                await _send_one(client, settings, openid, payload, clock())
                delivered += 1
            except (MpError, httpx.HTTPError, KeyError, ValueError) as error:
                # HTTP errors quote the token URL, whose query holds the secret.
                reason = error if isinstance(error, MpError) else type(error).__name__
                logger.warning("CoCo WeChat MP send to %s… failed: %s", openid[:6], reason)
    return delivered > 0
