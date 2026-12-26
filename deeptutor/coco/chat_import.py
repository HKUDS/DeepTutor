"""Put the questions the parent confirmed into the learner's question bank.

Goes through the bank's own import path (``normalize_question`` →
``stage_import`` → ``commit_import``), so the questions are validated and
de-duplicated exactly like an imported file. Every question is tagged
「聊天整理」 and listed under the material 「聊天整理-<day>」. Questions she
did not solve on her own can go in as 错题, which the bank schedules for
review the next day. Which conversations were organized is kept in
``workspace/coco/chat_practice.json`` so the page can mark them.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
import json
import logging
import os
from pathlib import Path
import time
from typing import Any
from urllib.parse import quote

from deeptutor.coco.chat_sessions import ATTACHMENT_PREFIX, Photo
from deeptutor.services.practice.importing import normalize_question
from deeptutor.services.practice.storage import PracticeStore

logger = logging.getLogger(__name__)

TAG = "聊天整理"
RECORD_NAME = "chat_practice.json"
MAX_QUESTIONS = 100


@dataclass(frozen=True)
class ChatQuestion:
    question: str
    answer: str
    explanation: str
    kind: str  # 单选 / 填空 / 简答
    options: tuple[str, ...]
    review: bool  # also schedule it as a 错题 for review
    source: str = ""  # title of the conversation it came from
    photos: tuple[Photo, ...] = ()  # her photos of the problem, shown with the question


def material_title(day: date) -> str:
    return f"聊天整理-{day.isoformat()}"


def record_path(coco_db: Path) -> Path:
    """Next to her CoCo database: ``workspace/coco/chat_practice.json``."""
    return coco_db.parent / RECORD_NAME


def load_organized(record: Path) -> dict[str, dict[str, float]]:
    """{conversation id: {"at": when, "questions": how many}}; damaged reads as empty."""
    try:
        data = json.loads(record.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        logger.warning("Ignoring unreadable %s: %s", record.name, type(exc).__name__)
        return {}
    return {k: v for k, v in data.items() if isinstance(v, dict)} if isinstance(data, dict) else {}


def _save_organized(record: Path, organized: dict[str, Any]) -> None:
    record.parent.mkdir(parents=True, exist_ok=True)
    temp = record.with_suffix(".tmp")
    temp.write_text(json.dumps(organized, ensure_ascii=False), encoding="utf-8")
    os.replace(temp, record)


def photo_url(photo: Photo) -> str:
    """The URL she already opens the photo with in chat (served from her account)."""
    parts = (photo.session_id, photo.attachment_id, photo.filename)
    return ATTACHMENT_PREFIX + "/".join(quote(part, safe="") for part in parts)


def _question_text(question: ChatQuestion) -> str:
    """The question, followed by her photos of it as Markdown images."""
    images = [f"![题目照片{n}]({photo_url(p)})" for n, p in enumerate(question.photos, 1)]
    return "\n\n".join([question.question, *images])


def _explanation(question: ChatQuestion, day: date) -> str:
    if not question.source:
        return question.explanation
    where = f"（来自 {day.month}月{day.day}日 的聊天「{question.source}」）"
    return f"{question.explanation}\n{where}".strip()


def _normalized(questions: list[ChatQuestion], day: date) -> list[dict]:
    checked, errors = [], []
    for number, question in enumerate(questions, 1):
        try:
            checked.append(
                normalize_question(
                    {
                        "question": _question_text(question),
                        "question_type": question.kind,
                        "correct_answer": question.answer,
                        "explanation": _explanation(question, day),
                        "difficulty": "中",
                        "tags": [TAG],
                        "options": list(question.options),
                    }
                )
            )
        except (ValueError, TypeError) as exc:
            errors.append(f"第{number}题：{exc}")
    if errors:
        raise ValueError("；".join(errors))
    return checked


def import_questions(
    chat_db: Path,
    record: Path,
    questions: list[ChatQuestion],
    *,
    day: date,
    sessions: list[str],
    now: float | None = None,
) -> dict[str, int]:
    """Import into her bank (all or nothing on invalid input); returns the counts."""
    if not questions:
        raise ValueError("没有要导入的题")
    if len(questions) > MAX_QUESTIONS:
        raise ValueError(f"一次最多导入 {MAX_QUESTIONS} 道题")
    normalized = _normalized(questions, day)
    store = PracticeStore(chat_db)
    title = material_title(day)
    created = duplicates = 0
    for target in ("bank", "mistakes"):
        batch = [
            n
            for n, q in zip(normalized, questions, strict=True)
            if q.review == (target == "mistakes")
        ]
        if batch:
            result = store.commit_import(store.stage_import(title, target, batch))
            created += result["created"]
            duplicates += result["duplicates"]
    at = time.time() if now is None else now
    organized = load_organized(record)
    for session_id in sessions:
        organized[session_id] = {"at": at, "questions": len(questions)}
    _save_organized(record, organized)
    return {
        "created": created,
        "duplicates": duplicates,
        "review": sum(q.review for q in questions),
    }
