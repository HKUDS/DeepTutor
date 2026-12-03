"""「先想一想」card: something for the learner to think about while the tutor thinks.

On a hard question the tutor model thinks for 15–30 s before its first word,
and a ten-year-old waiting with nothing to do drifts off. A small, fast task
model looks at what she just sent and, only when the question is worth it,
writes one short prompt — something to look at or watch out for — that the
chat shows while the real answer is being prepared.

The card never asks for a reply and never gives the answer away; the tutor's
answer is generated independently and does not refer to it.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
from dataclasses import dataclass
import json
import logging
import re
import time

from deeptutor.coco.images import shrink_image

logger = logging.getLogger(__name__)

TIMEOUT_SECONDS = 10.0
MAX_CARD_CHARS = 60
MIN_INTERVAL_SECONDS = 3.0
# Short replies without a picture ("4", "对", "好的") are answers to a hint,
# never a new hard question: skip the model call entirely.
MIN_TEXT_CHARS = 6

SYSTEM_PROMPT = """你在给一个小学四年级的孩子当数学辅导的「助教」。她刚给 AI 老师发了一条消息，老师要想十几秒才回答。
你的任务：判断要不要在等待时给她一张「先想一想」卡片；要的话，写卡片上的一句话。

只有下面几种情况才出卡片（show=true）：
- 她发来一道新题（通常带图片），或者说「这题不会」；
- 她说卡住了、看不懂、还是不会；
- 她问「为什么……」这类要讲道理的问题。

下面这些情况不出卡片（show=false）：回答老师的提问（比如只写一个数、「对」「是3个」）、打招呼、说谢谢、让老师总结、闲聊、和学习无关的话。

卡片怎么写：
- 一句话，不超过 30 个字，简体中文，四年级孩子听得懂。
- 只引导她「看」和「想」：先数一数、找一找、看清题目给了什么、要求什么，或者提醒一个容易忽略的地方。
- 绝对不给答案、不给解法步骤、不写算式结果，也不要说「老师马上回答」之类的话。
- 不要求她回复；写成她可以自己在心里想的问题或提醒。
- kind 写「想一想」或「注意」。

只输出 JSON：{"show": true或false, "kind": "想一想", "text": "……"}"""


@dataclass(frozen=True)
class ThinkCard:
    show: bool
    kind: str = "想一想"
    text: str = ""


NO_CARD = ThinkCard(show=False)
_last_request: dict[str, float] = {}


def worth_asking(text: str, has_image: bool) -> bool:
    """Cheap pre-filter before spending a model call."""
    return has_image or len(text.strip()) >= MIN_TEXT_CHARS


def throttled(user_id: str, now: float | None = None) -> bool:
    """One card request per user every few seconds (double sends, retries)."""
    now = time.monotonic() if now is None else now
    last = _last_request.get(user_id)
    if last is not None and now - last < MIN_INTERVAL_SECONDS:
        return True
    _last_request[user_id] = now
    return False


def split_data_url(image: str) -> tuple[str, str] | None:
    """(base64, mime) from a data URL or bare base64; None when it is not an image."""
    mime = "image/png"
    data = image.strip()
    if data.startswith("data:"):
        header, _, data = data.partition(",")
        mime = header[len("data:") :].split(";")[0] or mime
    if not mime.startswith("image/"):
        return None
    try:
        base64.b64decode(data[:64] + "=" * (-len(data[:64]) % 4), validate=True)
    except (binascii.Error, ValueError):
        return None
    return data, mime


def parse_card(raw: str) -> ThinkCard:
    """Read the model's JSON; anything malformed means no card."""
    match = re.search(r"\{.*\}", raw or "", re.S)
    if not match:
        return NO_CARD
    try:
        data = json.loads(match.group(0))
    except ValueError:
        return NO_CARD
    text = str(data.get("text") or "").strip()
    if data.get("show") is not True or not text:
        return NO_CARD
    kind = "注意" if str(data.get("kind") or "").strip() == "注意" else "想一想"
    if len(text) > MAX_CARD_CHARS:
        text = text[: MAX_CARD_CHARS - 1] + "…"
    return ThinkCard(show=True, kind=kind, text=text)


def build_prompt(text: str, previous: str) -> str:
    parts = []
    if previous.strip():
        parts.append(f"老师上一条回复（节选）：\n{previous.strip()[-600:]}")
    parts.append(f"她刚发来的消息：\n{text.strip() or '（只发了一张图片）'}")
    return "\n\n".join(parts)


async def make_card(text: str, previous: str = "", image: str | None = None) -> ThinkCard:
    """Ask the task model for a card; any failure or timeout means no card."""
    picture = split_data_url(image) if image else None
    if not worth_asking(text, picture is not None):
        return NO_CARD
    from deeptutor.services.llm import complete
    from deeptutor.services.model_selection.tasks import TaskKind, task_llm_scope

    kwargs: dict[str, object] = {}
    if picture is not None:
        data, mime = shrink_image(*picture)
        kwargs = {"image_data": data, "image_mime_type": mime}
    try:
        # Closest existing kind: a short hint shown beside the chat composer.
        with task_llm_scope(TaskKind.CHAT_ASK_HINT):
            raw = await asyncio.wait_for(
                complete(
                    prompt=build_prompt(text, previous),
                    system_prompt=SYSTEM_PROMPT,
                    temperature=0.3,
                    # Room for the model's own brief thinking before the JSON.
                    max_tokens=2000,
                    max_retries=0,
                    **kwargs,
                ),
                timeout=TIMEOUT_SECONDS,
            )
    except Exception as exc:  # a missing card must never disturb the chat
        logger.info("Think card skipped: %s", type(exc).__name__)
        return NO_CARD
    return parse_card(raw)
