"""Draft practice questions from one of the learner's conversations.

The model reads the conversation (her messages, the tutor's replies, the
photos she sent stacked into one image) and returns every problem she asked
about: the problem written out in full, its answer, a short explanation and
one 同类题 with different numbers, so a later attempt shows whether she can
do it rather than remember it. Nothing is saved here; the parent reviews
the drafts before they go into her question bank.
"""

from __future__ import annotations

import base64
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
import io
import json
import logging
from pathlib import Path
from typing import Any

from PIL import Image, UnidentifiedImageError

from deeptutor.coco.chat_sessions import Turn
from deeptutor.coco.images import MAX_EDGE, shrink_image

logger = logging.getLogger(__name__)

Llm = Callable[..., Awaitable[str]]

REPLY_CHARS = 500  # the tutor's replies are clipped; her own words are kept
USER_CHARS = 1000
TRANSCRIPT_CHARS = 12000
HEAD_CHARS = 3000  # a long conversation keeps its start (the question) and end
MAX_PHOTOS = 4
PHOTO_WIDTH = 1000
MAX_TOKENS = 8000
KINDS = ("单选", "填空", "简答")
SOLVED = ("自己做出来", "老师带着做出", "没做完")
FILL_BLANK_MAX_CHARS = 40
OPTION_LETTERS = "ABCD"

SYSTEM_PROMPT = """你在帮一位家长，把四年级孩子和 AI 老师的聊天记录整理成练习题。

只输出一个 JSON 对象，不要任何别的文字：
{"questions": [
  {"question": "完整的题目", "answer": "最终答案", "explanation": "简短解析",
   "kind": "填空 | 单选 | 简答", "options": ["选项内容", ...],
   "solved": "自己做出来 | 老师带着做出 | 没做完",
   "photos": [题目所在的照片编号],
   "variant": {"question": "...", "answer": "...", "explanation": "...",
               "kind": "...", "options": [...]} 或 null}
]}

规则：
1. 只整理孩子问到的学习题目（文字里的，或照片里的）。闲聊、让老师总结一讲、问用法这类不是题目，不要出题；整段都没有题目就输出 {"questions": []}。
2. question 要能单独看懂：把题目完整写出来，不要写「这题」「上面那道」。题目靠图时，用文字把图里做题需要的信息写清楚，写成「图：……」。
3. answer 只写最终答案（数字带单位）。自己从头算一遍，不要照抄聊天里的结论；聊天里算错了就以你算的为准。单选题的 answer 写选项字母 A/B/C/D，options 只写选项内容、按 A、B、C… 的顺序。
4. explanation 写给四年级孩子看：2 到 5 行，讲清关键的一步，不要长篇。
5. solved：看聊天里孩子最后是自己算出来的、老师一步步带着做出来的，还是没做完就停了。
6. variant 是一道同类题：同样的方法，换数字或换说法，答案也要自己算出来。没法离开原图出同类题时写 null。
7. 一次聊天里问了几道题就出几道，同一道题不要重复。
8. photos：这道题是从哪几张照片里来的，写照片编号（和聊天记录里的［照片N］一致）；题目只在文字里就写 []。同类题不用写。"""


@dataclass(frozen=True)
class DraftQuestion:
    group: int  # questions with the same group come from one problem she asked
    origin: str  # "原题" | "同类题"
    question: str
    answer: str
    explanation: str
    kind: str
    options: tuple[str, ...] = ()
    solved: str = ""  # only on 原题
    photos: tuple[int, ...] = ()  # numbers of the photos it came from; only on 原题


@dataclass(frozen=True)
class Extraction:
    questions: tuple[DraftQuestion, ...]
    problems: tuple[str, ...]


# -- transcript ---------------------------------------------------------------
def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + "……（后面省略）"


def build_transcript(turns: tuple[Turn, ...]) -> str:
    """「孩子：…」/「老师：…」 lines; photos numbered in the order she sent them."""
    lines: list[str] = []
    number = 0
    for turn in turns:
        if turn.role == "user":
            marks = ""
            for _photo in turn.photos:
                number += 1
                marks += f"［照片{number}］"
            lines.append(f"孩子：{_clip(turn.text, USER_CHARS)}{marks}")
        else:
            lines.append(f"老师：{_clip(turn.text, REPLY_CHARS)}")
    if sum(len(line) + 1 for line in lines) <= TRANSCRIPT_CHARS:
        return "\n".join(lines)
    head: list[str] = []
    used = 0
    for line in lines:
        if head and used + len(line) > HEAD_CHARS:
            break
        head.append(line)
        used += len(line) + 1
    tail: list[str] = []
    budget = TRANSCRIPT_CHARS - used
    for line in reversed(lines[len(head) :]):
        if len(line) + 1 > budget:
            break
        tail.insert(0, line)
        budget -= len(line) + 1
    skipped = len(lines) - len(head) - len(tail)
    return "\n".join([*head, f"（中间省略 {skipped} 段）", *tail])


# -- photos -------------------------------------------------------------------
def _open(path: Path) -> Image.Image | None:
    try:
        with Image.open(path) as opened:
            return opened.convert("RGB")
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        logger.info("Skipping unreadable photo %s: %s", path.name, type(exc).__name__)
        return None


def combine_photos(paths: list[Path]) -> tuple[str, str] | None:
    """Her photos stacked top to bottom as one image: (base64, mime), or None."""
    images = [image for path in paths[:MAX_PHOTOS] if (image := _open(path)) is not None]
    if not images:
        return None
    width = min(PHOTO_WIDTH, max(image.width for image in images))
    scaled = [
        image.resize((width, max(1, round(image.height * width / image.width)))) for image in images
    ]
    gap = 16
    canvas = Image.new(
        "RGB", (width, sum(i.height for i in scaled) + gap * (len(scaled) - 1)), "white"
    )
    top = 0
    for image in scaled:
        canvas.paste(image, (0, top))
        top += image.height + gap
    canvas.thumbnail((MAX_EDGE, MAX_EDGE), Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    canvas.save(buffer, format="PNG", optimize=True)
    return shrink_image(base64.b64encode(buffer.getvalue()).decode("ascii"), "image/png")


# -- parsing ------------------------------------------------------------------
def _text(value: Any, limit: int) -> str:
    return str(value).strip()[:limit] if isinstance(value, (str, int, float)) else ""


def _photo_numbers(value: Any, photo_count: int) -> tuple[int, ...]:
    numbers = value if isinstance(value, list) else []
    return tuple(
        sorted(
            {
                n
                for n in numbers
                if isinstance(n, int) and not isinstance(n, bool) and 1 <= n <= photo_count
            }
        )
    )


def _question(
    item: Any, group: int, origin: str, label: str, photo_count: int = 0
) -> DraftQuestion | str:
    """A checked question, or why it was dropped."""
    if not isinstance(item, dict):
        return f"{label}：格式不对"
    question = _text(item.get("question"), 4000)
    answer = _text(item.get("answer"), 2000)
    if not question:
        return f"{label}：缺少题目"
    if not answer:
        return f"{label}：缺少答案"
    kind = item.get("kind")
    raw_options = item.get("options") if isinstance(item.get("options"), list) else []
    options = tuple(t for o in raw_options if (t := _text(o, 500)))
    if kind == "单选":
        letters = OPTION_LETTERS[: len(options)]
        if not 2 <= len(options) <= len(OPTION_LETTERS) or answer.upper() not in letters:
            return f"{label}：单选题的选项或答案不对"
        answer = answer.upper()
    else:
        options = ()
        if kind not in KINDS:
            short = "\n" not in answer and len(answer) <= FILL_BLANK_MAX_CHARS
            kind = "填空" if short else "简答"
    solved = _text(item.get("solved"), 20)
    return DraftQuestion(
        group=group,
        origin=origin,
        question=question,
        answer=answer,
        explanation=_text(item.get("explanation"), 4000),
        kind=str(kind),
        options=options,
        solved=solved if origin == "原题" and solved in SOLVED else "",
        photos=_photo_numbers(item.get("photos"), photo_count) if origin == "原题" else (),
    )


def parse_drafts(raw: str, photo_count: int = 0) -> Extraction:
    """Read the model's JSON; drop (and report) any question that is not usable.

    ``photo_count`` is how many photos she sent; photo numbers outside 1..count are dropped.
    """
    start, end = raw.find("{"), raw.rfind("}")
    try:
        data = json.loads(raw[start : end + 1]) if start >= 0 < end else None
    except ValueError:
        data = None
    items = data.get("questions") if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise ValueError("模型的回答不是要求的格式")
    questions: list[DraftQuestion] = []
    problems: list[str] = []
    for index, item in enumerate(items):
        original = _question(item, index, "原题", f"第{index + 1}题", photo_count)
        if isinstance(original, str):
            problems.append(original)
            continue
        questions.append(original)
        variant = item.get("variant")
        if variant:
            checked = _question(variant, index, "同类题", f"第{index + 1}题的同类题")
            (problems.append if isinstance(checked, str) else questions.append)(checked)
    return Extraction(tuple(questions), tuple(problems))


# -- the model call -----------------------------------------------------------
async def ask_llm(prompt: str, *, max_tokens: int, **kwargs: object) -> str:
    """The configured chat model, streamed (long non-streaming calls are refused)."""
    from deeptutor.services.llm.factory import stream
    from deeptutor.services.llm.types import StreamOutcome

    outcome = StreamOutcome()
    chunks = [
        chunk async for chunk in stream(prompt, max_tokens=max_tokens, outcome=outcome, **kwargs)
    ]
    if outcome.truncated:
        raise ValueError(f"模型回答太长被截断（上限 {max_tokens} tokens）")
    return "".join(chunks).strip()


def build_prompt(transcript: str, photos: int, sent: list[int]) -> str:
    if sent:
        order = "、".join(f"照片{n}" for n in sent)
        note = f"附图里从上到下依次是{order}（编号和聊天记录里的［照片N］一致）。"
        if photos > len(sent):
            note += f"她一共发了 {photos} 张，其余的没有附上。"
    elif photos:
        note = f"孩子发过 {photos} 张照片，但照片没能读取，只能根据文字整理。"
    else:
        note = "这次聊天没有照片。"
    return f"{note}\n\n聊天记录：\n{transcript}\n\n请按要求输出 JSON。"


async def extract(
    turns: tuple[Turn, ...], photo_paths: list[Path | None], llm: Llm | None = None
) -> Extraction:
    """Draft questions from one conversation (no model call if she never wrote).

    ``photo_paths`` lines up with the photos she sent (photo N is item N-1);
    None marks a photo whose file could not be found.
    """
    if not any(turn.role == "user" for turn in turns):
        return Extraction((), ())
    photos = sum(len(turn.photos) for turn in turns if turn.role == "user")
    # Only readable photos are numbered in the image, so its numbers stay right.
    found = [
        (n, path)
        for n, path in enumerate(photo_paths, 1)
        if path is not None and _open(path) is not None
    ]
    chosen = found[:MAX_PHOTOS]
    image = combine_photos([path for _, path in chosen])
    sent = [n for n, _ in chosen] if image else []
    kwargs: dict[str, object] = {}
    if image is not None:
        data, mime = image
        kwargs = {"image_data": data, "image_mime_type": mime, "image_filename": "photos.png"}
    raw = await (llm or ask_llm)(
        build_prompt(build_transcript(turns), photos, sent),
        system_prompt=SYSTEM_PROMPT,
        max_tokens=MAX_TOKENS,
        **kwargs,
    )
    return parse_drafts(raw, photos)
