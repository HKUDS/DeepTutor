"""Select a small, relevant slice of the current workspace for project planning."""

from __future__ import annotations

import re

from deeptutor.modules.catalog import module_enabled
from deeptutor.multi_user.learning_access import current_learning_policy
from deeptutor.services.learning_projects.models import ProgressSnapshot, TopicProgress
from deeptutor.services.path_service import get_path_service

# These aliases only aid local retrieval. Subject discovery belongs to the planner.
_ALIASES = (
    ("calculus", "微积分", "高数", "高等数学"),
    ("english", "英语", "英文"),
    ("deep learning", "深度学习"),
    ("linear algebra", "线性代数", "线代"),
    ("attention", "注意力"),
    ("transformer", "transformers"),
)
_STOP_WORDS = {"learning", "learn", "study", "with", "from", "through", "want", "and", "the", "for"}


def _terms(text: str) -> set[str]:
    text = text.casefold()
    words = set(re.findall(r"[^\W_]{3,}", re.sub(r"[\u3400-\u9fff]", " ", text))) - _STOP_WORDS
    for run in re.findall(r"[\u3400-\u9fff]{2,}", text):
        words.update(run[i : i + 2] for i in range(len(run) - 1))
    for group in _ALIASES:
        if any(alias in text for alias in group):
            words.update(group)
    return words - {"学习", "我的", "项目", "想学", "一个", "已经", "通过"}


def _topics(terms: set[str]) -> list[TopicProgress]:
    if (
        not module_enabled("mastery")
        or not (get_path_service().get_workspace_dir() / "learning").exists()
    ):
        return []
    from deeptutor.learning import policy
    from deeptutor.learning.storage import LearningStore

    result = []
    for progress, *_ in LearningStore().list_topic_snapshots(status="active"):
        name = policy.path_display_name(progress)
        points = [kp for module in progress.modules for kp in module.knowledge_points]
        # A broad path title may hide a very relevant individual objective.
        if not terms.intersection(_terms(name)):
            points = [kp for kp in points if terms.intersection(_terms(kp.name))]
            if not points:
                continue
        gaps = [kp.name[:100] for kp in points if not policy.is_assessed_mastered(progress, kp)]
        result.append(
            TopicProgress(
                path_id=progress.book_id,
                name=name[:120],
                total=len(points),
                assessed=len(points) - len(gaps),
                gaps=gaps[:5],
            )
        )
        if len(result) == 8:
            break
    return result


def build_progress_snapshot(prompt: str) -> ProgressSnapshot:
    """Omit notes, answers, transcripts and task bodies. Missing data is never a zero score."""
    from deeptutor.services.learning_journal import get_learning_journal_store
    from deeptutor.services.task_board import get_task_board_store, workspace_board
    from deeptutor.services.workspace.context import current_workspace_id

    terms = _terms(prompt)
    snapshot = ProgressSnapshot()
    try:
        snapshot.topics = _topics(terms)
    except Exception:
        snapshot.unavailable.append("mastery")
    # The journal is not an allowed surface for managed learning accounts.
    if current_learning_policy() is None:
        try:
            journal = get_learning_journal_store().load()
            mission = journal.mission
            if terms.intersection(_terms(mission.topic)):
                snapshot.journal.append(f"{mission.topic[:100]} {mission.level[:40]}".strip())
            for record in reversed(journal.records):
                if terms.intersection(_terms(record.title)):
                    snapshot.journal.append(record.title[:120])
                if len(snapshot.journal) == 4:
                    break
        except Exception:
            snapshot.unavailable.append("journal")
    try:
        board = workspace_board(
            get_task_board_store(migrate_legacy=False).read(), current_workspace_id()
        )
        snapshot.tasks = [
            f"{card.title[:100]} ({card.status})"
            for card in reversed(board.cards)
            if not card.archived and terms.intersection(_terms(card.title))
        ][:6]
    except Exception:
        snapshot.unavailable.append("tasks")
    return snapshot


def study_focus(snapshot: ProgressSnapshot, subject: str, *, chinese: bool) -> str:
    """Project work builds on actual assessed objectives, never on a card's status."""
    matches = [topic for topic in snapshot.topics if _terms(topic.name) & _terms(subject)]
    if not matches:
        return ""
    topic = max(matches, key=lambda row: row.name.casefold() == subject.casefold())
    if not topic.total:
        return ""
    if topic.gaps:
        return (
            f"先用一个小例子检查「{topic.gaps[0]}」，再完成本阶段任务。"
            if chinese
            else f"First check {topic.gaps[0]} with a small example, then use it in this task."
        )
    return (
        f"直接应用已通过考核的「{topic.name}」，换一组输入验证结果。"
        if chinese
        else f"Apply your assessed {topic.name} skills directly and verify the result with fresh inputs."
    )
