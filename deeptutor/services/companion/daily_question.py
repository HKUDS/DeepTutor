"""每日一题的选题。运行层不解释这些记录，这里只读当前用户自己的学习数据。"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
import re
import sqlite3
import time
from typing import Any

from deeptutor.services.companion.contracts import Trigger

# 约定内容里出现这些说法时，这一轮按每日一题处理。触发类型仍须是 agreement_due。
# 只认要求学伴给学习者出题的说法，避免「提醒我出题给同学」这类约定被误判。
_DAILY_QUESTION = re.compile(
    r"每日一题|每天一题|每天出|daily question|出一道|出一题|给我出题|帮我出题",
    re.I,
)

# 从「出一道线性代数题」「出一题关于概率的练习」这类约定里取出科目/主题。
_TOPIC = re.compile(
    r"(?:一道|一题|几道|多道)\s*(?:关于)?\s*([^\s，。,.!！?？;；：:的]{2,}?)(?:的)?(?:题|练习)"
    r"|\b(?:a|an|one)\s+([A-Za-z][A-Za-z0-9 _-]{1,40}?)\s+(?:question|problem|exercise)\b",
    re.I,
)

_REASONS = {
    "mistake": "这道题来自你最近还没订正的错题。",
    "review": "这道题到了复习时间。",
    "recent": "这道题根据你最近学过的内容来出。",
    "none": "目前还没有错题、到期复习或最近学习记录，先不编题。",
}

_MISTAKE_SQL = """
SELECT id, question_id, question, section_title, material_title, knowledge_point_id, correct_answer
FROM notebook_entries
WHERE is_correct = 0 AND COALESCE(result, '') != 'ungraded' AND COALESCE(resolved, 0) = 0
ORDER BY CASE WHEN TRIM(COALESCE(correct_answer, '')) != '' THEN 0 ELSE 1 END, updated_at DESC
LIMIT ?
"""

_REVIEW_SQL = """
SELECT n.id, n.question_id, n.question, n.section_title, n.material_title,
       n.knowledge_point_id, n.correct_answer
FROM practice_review_state r
JOIN notebook_entries n ON n.id = r.entry_id
WHERE r.due_at <= ?
  AND NOT (n.is_correct = 0 AND COALESCE(n.result, '') != 'ungraded' AND COALESCE(n.resolved, 0) = 0)
ORDER BY r.due_at ASC
LIMIT ?
"""

_ENTRY_SQL = """
SELECT id, question, section_title, material_title, knowledge_point_id, correct_answer
FROM notebook_entries WHERE id = ?
"""

_CANDIDATE_LIMIT = 100


@dataclass(frozen=True, slots=True)
class DailyQuestionPick:
    """一次选题结果。``question`` 只交给模型出题，不写入 learning_events。"""

    source: str
    question_id: str
    topic: str
    knowledge_point_id: str
    reason: str
    question: str
    has_standard_answer: bool
    notebook_entry_id: int | None = None
    match_fields: tuple[str, ...] = ()

    def as_event(self) -> dict[str, Any]:
        """写入本轮 learning_events 的记录。只含 ID、来源和知识点。"""
        event: dict[str, Any] = {
            "kind": "daily_question",
            "question_id": self.question_id,
            "source": self.source,
            "topic": self.topic,
            "knowledge_point_id": self.knowledge_point_id,
            "has_standard_answer": self.has_standard_answer,
        }
        if self.notebook_entry_id is not None:
            event["notebook_entry_id"] = self.notebook_entry_id
        return event


def is_daily_question(trigger: Trigger) -> bool:
    """只有约定到期，且约定内容在要求出题时，才按每日一题处理。"""
    return trigger.trigger_type == "agreement_due" and bool(
        _DAILY_QUESTION.search(trigger.prompt or "")
    )


def _topic_from_prompt(prompt: str) -> str:
    match = _TOPIC.search(prompt or "")
    if not match:
        return ""
    return (match.group(1) or match.group(2) or "").strip()


def _matches_topic(prompt: str, *fields: str) -> bool:
    text = (prompt or "").strip().casefold()
    if not text:
        return False
    topic = _topic_from_prompt(prompt).casefold()
    for field in fields:
        value = str(field or "").strip().casefold()
        if not value:
            continue
        if value in text or (topic and topic in value):
            return True
    return False


def _none_pick() -> DailyQuestionPick:
    return DailyQuestionPick(
        source="none",
        question_id="",
        topic="",
        knowledge_point_id="",
        reason=_REASONS["none"],
        question="",
        has_standard_answer=False,
    )


def _candidate_pool(moment: float) -> list[DailyQuestionPick]:
    picks = _notebook_picks(_MISTAKE_SQL, (_CANDIDATE_LIMIT,), "mistake")
    picks.extend(_notebook_picks(_REVIEW_SQL, (moment, _CANDIDATE_LIMIT), "review"))
    picks.extend(_recent_picks())
    return picks


def select_daily_question(
    prompt: str = "",
    *,
    recent_question_ids: Iterable[str] = (),
    now: float | None = None,
) -> DailyQuestionPick:
    """按错题、到期复习、最近学习的顺序选一题。

    *prompt* 是约定内容，用来按章节名、材料名或题目文本匹配主题；匹配不到时
    退回不按主题过滤的顺序。*recent_question_ids* 按新到旧传入最近已投递的
    question_id，先排除这些题；全部被排除时允许重复最早出过的那道。
    """
    moment = time.time() if now is None else now
    pool = _candidate_pool(moment)
    if not pool:
        return _none_pick()
    matched = [pick for pick in pool if _matches_topic(prompt, *pick.match_fields)]
    if matched:
        pool = matched
    used = [str(item) for item in recent_question_ids if item]
    used_set = set(used)
    available = [pick for pick in pool if pick.question_id not in used_set]
    if available:
        return available[0]
    # 都出过了：允许重复最早出过的那道，仍然留在当前主题的候选池里。
    by_id = {pick.question_id: pick for pick in pool}
    for question_id in reversed(used):
        if question_id in by_id:
            return by_id[question_id]
    return pool[0]


def load_daily_question(event: Mapping[str, Any]) -> DailyQuestionPick | None:
    """按 learning_events 里已保存的 question_id 重新读出同一道题。"""
    source = str(event.get("source") or "")
    if source == "none":
        return _none_pick()
    question_id = str(event.get("question_id") or "")
    if question_id.startswith("notebook:"):
        try:
            entry_id = int(question_id.split(":", 1)[1])
        except ValueError:
            return None
        rows = _query_all(_ENTRY_SQL, (entry_id,))
        if not rows:
            return None
        row = rows[0]
        topic = str(event.get("topic") or row["section_title"] or row["material_title"] or "")
        answer = str(row["correct_answer"] or "").strip()
        return DailyQuestionPick(
            source=source or "mistake",
            question_id=question_id,
            topic=topic,
            knowledge_point_id=str(
                event.get("knowledge_point_id") or row["knowledge_point_id"] or ""
            ).strip(),
            reason=_REASONS.get(source, _REASONS["mistake"]),
            question=str(row["question"] or "").strip(),
            has_standard_answer=bool(event.get("has_standard_answer", bool(answer))),
            notebook_entry_id=entry_id,
            match_fields=(
                str(row["section_title"] or ""),
                str(row["material_title"] or ""),
                str(row["question"] or ""),
            ),
        )
    if question_id.startswith("journal:"):
        record_id = question_id.split(":", 1)[1]
        for record in _journal_records():
            if str(record.id) == record_id:
                title = str(record.title or "").strip()
                return DailyQuestionPick(
                    source=source or "recent",
                    question_id=question_id,
                    topic=str(event.get("topic") or title),
                    knowledge_point_id=str(event.get("knowledge_point_id") or ""),
                    reason=_REASONS.get(source, _REASONS["recent"]),
                    question=title,
                    has_standard_answer=False,
                    match_fields=(title,),
                )
    return None


def _notebook_picks(sql: str, params: tuple[Any, ...], source: str) -> list[DailyQuestionPick]:
    picks: list[DailyQuestionPick] = []
    for row in _query_all(sql, params):
        topic = str(row["section_title"] or row["material_title"] or "").strip()
        answer = str(row["correct_answer"] or "").strip()
        entry_id = int(row["id"])
        picks.append(
            DailyQuestionPick(
                source=source,
                question_id=f"notebook:{entry_id}",
                topic=topic,
                knowledge_point_id=str(row["knowledge_point_id"] or "").strip(),
                reason=_REASONS[source],
                question=str(row["question"] or "").strip(),
                has_standard_answer=bool(answer),
                notebook_entry_id=entry_id,
                match_fields=(
                    str(row["section_title"] or ""),
                    str(row["material_title"] or ""),
                    str(row["question"] or ""),
                ),
            )
        )
    return picks


def _journal_records():
    try:
        from deeptutor.services.learning_journal import get_learning_journal_store

        return list(get_learning_journal_store().load().records)
    except Exception:  # noqa: BLE001
        return []


def _recent_picks() -> list[DailyQuestionPick]:
    picks: list[DailyQuestionPick] = []
    for record in reversed(_journal_records()):
        title = str(record.title or "").strip()
        if not title or not record.id:
            continue
        picks.append(
            DailyQuestionPick(
                source="recent",
                question_id=f"journal:{record.id}",
                topic=title,
                knowledge_point_id="",
                reason=_REASONS["recent"],
                question=title,
                has_standard_answer=False,
                match_fields=(title,),
            )
        )
    return picks


def _query_all(sql: str, params: tuple[Any, ...]) -> list[sqlite3.Row]:
    try:
        from deeptutor.services.session import get_sqlite_session_store

        db_path = get_sqlite_session_store().db_path
        with sqlite3.connect(db_path, timeout=5) as conn:
            conn.row_factory = sqlite3.Row
            tables = {
                row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            if "notebook_entries" not in tables:
                return []
            if "practice_review_state" in sql and "practice_review_state" not in tables:
                return []
            return conn.execute(sql, params).fetchall()
    except Exception:  # noqa: BLE001
        return []
