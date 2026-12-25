"""SQLite persistence for one workspace's language learning records."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from difflib import SequenceMatcher
from pathlib import Path
import re
import sqlite3
from typing import Literal
from uuid import UUID, uuid4

from deeptutor.services.path_service import get_path_service

from .models import (
    Attempt,
    DraftInput,
    DraftReview,
    Material,
    MaterialInput,
    RevisionChange,
    Submission,
    SubmissionInput,
    Task,
    TaskInput,
    WritingFeedback,
    WritingGuidance,
    WritingMark,
    WritingMarkInput,
    WritingMarkUpdate,
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS materials (id TEXT PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS writing_tasks (id TEXT PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS writing_attempts (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL UNIQUE REFERENCES writing_tasks(id),
    draft_text TEXT NOT NULL DEFAULT '',
    draft_version INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS writing_submissions (
    id TEXT PRIMARY KEY,
    attempt_id TEXT NOT NULL REFERENCES writing_attempts(id),
    revision_no INTEGER NOT NULL,
    draft_version INTEGER NOT NULL,
    text TEXT NOT NULL,
    submitted_at TEXT NOT NULL,
    UNIQUE(attempt_id, revision_no),
    UNIQUE(attempt_id, draft_version)
);
CREATE TABLE IF NOT EXISTS writing_feedback (
    submission_id TEXT PRIMARY KEY REFERENCES writing_submissions(id),
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS writing_revision_notes (
    submission_id TEXT PRIMARY KEY REFERENCES writing_submissions(id),
    note TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS writing_draft_counts (
    attempt_id TEXT PRIMARY KEY REFERENCES writing_attempts(id),
    word_count INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS writing_reviews (
    id TEXT PRIMARY KEY,
    attempt_id TEXT NOT NULL REFERENCES writing_attempts(id),
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS writing_reviews_attempt_time
ON writing_reviews(attempt_id, created_at DESC);
CREATE TABLE IF NOT EXISTS writing_guidance (
    id TEXT PRIMARY KEY,
    attempt_id TEXT NOT NULL REFERENCES writing_attempts(id),
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS writing_guidance_attempt_time
ON writing_guidance(attempt_id, created_at DESC);
CREATE TABLE IF NOT EXISTS writing_marks (
    id TEXT PRIMARY KEY,
    attempt_id TEXT NOT NULL REFERENCES writing_attempts(id),
    payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS writing_marks_attempt ON writing_marks(attempt_id);
"""

_SUBMISSIONS_WITH_FEEDBACK = """
SELECT s.*, f.payload AS feedback_json, COALESCE(n.note, '') AS note
FROM writing_submissions AS s
LEFT JOIN writing_feedback AS f ON f.submission_id = s.id
LEFT JOIN writing_revision_notes AS n ON n.submission_id = s.id
"""

_TASKS_WITH_DRAFT = """
SELECT t.payload, a.draft_text FROM writing_tasks t
LEFT JOIN writing_attempts a ON a.task_id = t.id
"""


def _task_with_title(task: Task, draft: str | None) -> Task:
    automatic = task.automatic_title
    if automatic is None:
        automatic = task.task_type == "free" and task.title in {"Free writing", "自由写作"}
    title = task.title
    if automatic and draft and draft.strip():
        line = draft.strip().splitlines()[0]
        sentence = re.split(r"(?<=[。！？])|(?<=[.!?])\s+", line, maxsplit=1)[0]
        summary = " ".join(sentence.split())
        title = summary[:48].rstrip() + ("…" if len(summary) > 48 else "")
    return task.model_copy(update={"title": title, "automatic_title": automatic})


def _fallback_word_count(text: str) -> int:
    # Separate scripts that often use no spaces when a draft predates stored counts.
    separated = re.sub(r"([\u3040-\u30ff\u3400-\u9fff])", r" \1 ", text)
    return len(re.findall(r"[^\W_]+(?:['’][^\W_]+)*", separated))


class RecordNotFound(Exception):
    pass


class DraftConflict(Exception):
    pass


class EmptyDraft(Exception):
    pass


class InvalidWritingMark(Exception):
    pass


class LanguageLearningStore:
    def __init__(self, root: Path | None = None) -> None:
        root = root if root is not None else get_path_service().get_workspace_dir()
        root.mkdir(parents=True, exist_ok=True)
        self.db_path = root / "language-learning.sqlite3"

    def save_guidance(self, item: WritingGuidance) -> WritingGuidance:
        with self._connection(write=True) as conn:
            self._attempt(conn, item.attempt_id)
            conn.execute(
                "INSERT INTO writing_guidance (id, attempt_id, payload, created_at) VALUES (?, ?, ?, ?)",
                (
                    str(item.id),
                    str(item.attempt_id),
                    item.model_dump_json(),
                    item.created_at.isoformat(),
                ),
            )
        return item

    def list_guidance(self, attempt_id: UUID) -> list[WritingGuidance]:
        with self._connection() as conn:
            self._attempt(conn, attempt_id)
            rows = conn.execute(
                "SELECT payload FROM writing_guidance WHERE attempt_id = ? ORDER BY created_at DESC, rowid DESC",
                (str(attempt_id),),
            )
            return [WritingGuidance.model_validate_json(row["payload"]) for row in rows]

    def list_marks(self, attempt_id: UUID) -> list[WritingMark]:
        with self._connection() as conn:
            self._attempt(conn, attempt_id)
            return [
                WritingMark.model_validate_json(row["payload"])
                for row in conn.execute(
                    "SELECT payload FROM writing_marks WHERE attempt_id = ? ORDER BY rowid DESC",
                    (str(attempt_id),),
                )
            ]

    def create_mark(self, attempt_id: UUID, data: WritingMarkInput) -> WritingMark:
        with self._connection(write=True) as conn:
            attempt = self._attempt(conn, attempt_id)
            existing = conn.execute(
                "SELECT attempt_id, payload FROM writing_marks WHERE id = ?", (str(data.id),)
            ).fetchone()
            if existing is not None:
                if existing["attempt_id"] != str(attempt_id):
                    raise DraftConflict
                return WritingMark.model_validate_json(existing["payload"])
            if attempt.draft_version != data.draft_version:
                raise DraftConflict
            encoded = attempt.draft_text.encode("utf-16-le")
            if not data.start < data.end <= len(encoded) // 2:
                raise InvalidWritingMark
            try:
                quote = encoded[data.start * 2 : data.end * 2].decode("utf-16-le")
            except UnicodeDecodeError as exc:
                raise InvalidWritingMark from exc
            if not quote.strip():
                raise InvalidWritingMark
            mark = WritingMark(
                id=data.id,
                start=data.start,
                end=data.end,
                draft_text=attempt.draft_text,
                quote=quote,
                color=data.color,
            )
            conn.execute(
                "INSERT INTO writing_marks (id, attempt_id, payload) VALUES (?, ?, ?)",
                (str(mark.id), str(attempt_id), mark.model_dump_json()),
            )
            return mark

    def update_mark(self, attempt_id: UUID, mark_id: UUID, data: WritingMarkUpdate) -> WritingMark:
        with self._connection(write=True) as conn:
            row = conn.execute(
                "SELECT payload FROM writing_marks WHERE id = ? AND attempt_id = ?",
                (str(mark_id), str(attempt_id)),
            ).fetchone()
            if row is None:
                raise RecordNotFound
            mark = WritingMark.model_validate_json(row["payload"]).model_copy(
                update=data.model_dump(exclude_none=True),
            )
            conn.execute(
                "UPDATE writing_marks SET payload = ? WHERE id = ?",
                (mark.model_dump_json(), str(mark_id)),
            )
            return mark

    def remove_mark(self, attempt_id: UUID, mark_id: UUID) -> None:
        with self._connection(write=True) as conn:
            conn.execute(
                "DELETE FROM writing_marks WHERE id = ? AND attempt_id = ?",
                (str(mark_id), str(attempt_id)),
            )

    def set_suggestion_addressed(
        self, attempt_id: UUID, guidance_id: UUID, index: int, addressed: bool
    ) -> WritingGuidance:
        with self._connection(write=True) as conn:
            row = conn.execute(
                "SELECT payload FROM writing_guidance WHERE id = ? AND attempt_id = ?",
                (str(guidance_id), str(attempt_id)),
            ).fetchone()
            if row is None:
                raise RecordNotFound
            guidance = WritingGuidance.model_validate_json(row["payload"])
            if guidance.mode != "evaluation" or not 0 <= index < len(guidance.suggestions):
                raise RecordNotFound
            guidance.suggestions[index].addressed = addressed
            conn.execute(
                "UPDATE writing_guidance SET payload = ? WHERE id = ?",
                (guidance.model_dump_json(), str(guidance_id)),
            )
            return guidance

    @contextmanager
    def _connection(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=15)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys = ON")
            conn.executescript(SCHEMA)
            with conn:
                if write:
                    conn.execute("BEGIN IMMEDIATE")
                yield conn
        finally:
            conn.close()

    @staticmethod
    def _material(conn: sqlite3.Connection, material_id: UUID) -> Material:
        row = conn.execute(
            "SELECT payload FROM materials WHERE id = ?", (str(material_id),)
        ).fetchone()
        if row is None:
            raise RecordNotFound
        return Material.model_validate_json(row["payload"])

    def create_material(
        self,
        data: MaterialInput,
        *,
        source_kind: Literal["pasted", "cowriter", "docx"] = "pasted",
        source_ref: str | None = None,
    ) -> Material:
        material = Material(
            **data.model_dump(),
            id=uuid4(),
            created_at=datetime.now(UTC),
            source_kind=source_kind,
            source_ref=source_ref,
        )
        with self._connection(write=True) as conn:
            conn.execute(
                "INSERT INTO materials VALUES (?, ?)",
                (str(material.id), material.model_dump_json()),
            )
        return material

    def list_materials(self) -> list[Material]:
        with self._connection() as conn:
            return [
                Material.model_validate_json(row["payload"])
                for row in conn.execute("SELECT payload FROM materials ORDER BY rowid DESC")
            ]

    def remove_material(self, material_id: UUID) -> None:
        with self._connection(write=True) as conn:
            conn.execute("DELETE FROM materials WHERE id = ?", (str(material_id),))
            conn.execute(
                """
                UPDATE writing_tasks
                SET payload = json_set(payload, '$.material_id', NULL, '$.material_snapshot', NULL)
                WHERE json_extract(payload, '$.material_id') = ?
                """,
                (str(material_id),),
            )

    def create_task(self, data: TaskInput) -> Task:
        with self._connection(write=True) as conn:
            snapshot = self._material(conn, data.material_id) if data.material_id else None
            task = Task(
                **data.model_dump(),
                id=uuid4(),
                material_snapshot=snapshot,
                created_at=datetime.now(UTC),
            )
            conn.execute(
                "INSERT INTO writing_tasks VALUES (?, ?)", (str(task.id), task.model_dump_json())
            )
        return task

    def list_tasks(self) -> list[Task]:
        with self._connection() as conn:
            return [
                _task_with_title(Task.model_validate_json(row["payload"]), row["draft_text"])
                for row in conn.execute(_TASKS_WITH_DRAFT + " ORDER BY t.rowid DESC")
            ]

    def get_task(self, task_id: UUID) -> Task:
        with self._connection() as conn:
            row = conn.execute(_TASKS_WITH_DRAFT + " WHERE t.id = ?", (str(task_id),)).fetchone()
        if row is None:
            raise RecordNotFound
        return _task_with_title(Task.model_validate_json(row["payload"]), row["draft_text"])

    def rename_task(self, task_id: UUID, title: str) -> Task:
        with self._connection(write=True) as conn:
            row = conn.execute(
                "SELECT payload FROM writing_tasks WHERE id = ?", (str(task_id),)
            ).fetchone()
            if row is None:
                raise RecordNotFound
            task = Task.model_validate_json(row["payload"]).model_copy(
                update={"title": title, "automatic_title": False},
            )
            conn.execute(
                "UPDATE writing_tasks SET payload = ? WHERE id = ?",
                (task.model_dump_json(), str(task_id)),
            )
            return task

    def remove_task(self, task_id: UUID) -> None:
        """Delete a writing task and every draft artifact owned by it."""
        with self._connection(write=True) as conn:
            attempt = conn.execute(
                "SELECT id FROM writing_attempts WHERE task_id = ?", (str(task_id),)
            ).fetchone()
            if (
                conn.execute("SELECT 1 FROM writing_tasks WHERE id = ?", (str(task_id),)).fetchone()
                is None
            ):
                raise RecordNotFound
            if attempt is not None:
                attempt_id = attempt["id"]
                conn.execute(
                    """DELETE FROM writing_feedback WHERE submission_id IN
                    (SELECT id FROM writing_submissions WHERE attempt_id = ?)""",
                    (attempt_id,),
                )
                conn.execute(
                    """DELETE FROM writing_revision_notes WHERE submission_id IN
                    (SELECT id FROM writing_submissions WHERE attempt_id = ?)""",
                    (attempt_id,),
                )
                conn.execute("DELETE FROM writing_submissions WHERE attempt_id = ?", (attempt_id,))
                conn.execute("DELETE FROM writing_reviews WHERE attempt_id = ?", (attempt_id,))
                conn.execute("DELETE FROM writing_guidance WHERE attempt_id = ?", (attempt_id,))
                conn.execute("DELETE FROM writing_marks WHERE attempt_id = ?", (attempt_id,))
                conn.execute("DELETE FROM writing_draft_counts WHERE attempt_id = ?", (attempt_id,))
                conn.execute("DELETE FROM writing_attempts WHERE id = ?", (attempt_id,))
            conn.execute("DELETE FROM writing_tasks WHERE id = ?", (str(task_id),))

    def set_task_material(self, task_id: UUID, material_id: UUID | None) -> Task:
        with self._connection(write=True) as conn:
            row = conn.execute(_TASKS_WITH_DRAFT + " WHERE t.id = ?", (str(task_id),)).fetchone()
            if row is None:
                raise RecordNotFound
            snapshot = self._material(conn, material_id) if material_id else None
            task = Task.model_validate_json(row["payload"]).model_copy(
                update={
                    "material_id": material_id,
                    "material_snapshot": snapshot,
                }
            )
            conn.execute(
                "UPDATE writing_tasks SET payload = ? WHERE id = ?",
                (task.model_dump_json(), str(task_id)),
            )
            return _task_with_title(task, row["draft_text"])

    def list_learning_records(self) -> list[dict]:
        """Workspace-scoped writing tasks for the shared learning index."""
        with self._connection() as conn:
            rows = conn.execute("""
                SELECT t.payload, a.draft_text, a.updated_at AS draft_updated_at, c.word_count,
                  (SELECT COUNT(*) FROM writing_submissions s WHERE s.attempt_id = a.id) AS submission_count,
                  (SELECT MAX(s.submitted_at) FROM writing_submissions s WHERE s.attempt_id = a.id) AS last_submission_at,
                  (SELECT COUNT(*) FROM writing_reviews r WHERE r.attempt_id = a.id) AS review_count,
                  (SELECT MAX(r.created_at) FROM writing_reviews r WHERE r.attempt_id = a.id) AS last_review_at,
                  (SELECT MAX(g.created_at) FROM writing_guidance g WHERE g.attempt_id = a.id) AS last_guidance_at
                FROM writing_tasks t LEFT JOIN writing_attempts a ON a.task_id = t.id
                LEFT JOIN writing_draft_counts c ON c.attempt_id = a.id
                ORDER BY t.rowid DESC
            """).fetchall()
        records = []
        for row in rows:
            task = _task_with_title(Task.model_validate_json(row["payload"]), row["draft_text"])
            dates = [task.created_at]
            for value in (
                row["draft_updated_at"],
                row["last_submission_at"],
                row["last_review_at"],
                row["last_guidance_at"],
            ):
                if value:
                    dates.append(datetime.fromisoformat(value))
            records.append(
                {
                    "task_id": str(task.id),
                    "title": task.title,
                    "target_language": task.target_language,
                    "created_at": task.created_at.isoformat(),
                    "updated_at": max(dates).isoformat(),
                    "draft_updated_at": row["draft_updated_at"] or task.created_at.isoformat(),
                    "word_count": row["word_count"]
                    if row["word_count"] is not None
                    else _fallback_word_count(row["draft_text"] or ""),
                    "has_draft": bool(row["draft_text"]),
                    "submission_count": row["submission_count"] or 0,
                    "review_count": row["review_count"] or 0,
                }
            )
        return records

    def open_attempt(self, task_id: UUID) -> Attempt:
        with self._connection(write=True) as conn:
            if not conn.execute(
                "SELECT 1 FROM writing_tasks WHERE id = ?", (str(task_id),)
            ).fetchone():
                raise RecordNotFound
            conn.execute(
                """INSERT INTO writing_attempts (id, task_id, updated_at) VALUES (?, ?, ?)
                ON CONFLICT(task_id) DO NOTHING""",
                (str(uuid4()), str(task_id), datetime.now(UTC).isoformat()),
            )
            row = conn.execute(
                "SELECT * FROM writing_attempts WHERE task_id = ?", (str(task_id),)
            ).fetchone()
            return Attempt.model_validate(dict(row))

    @staticmethod
    def _attempt(conn: sqlite3.Connection, attempt_id: UUID) -> Attempt:
        row = conn.execute(
            "SELECT * FROM writing_attempts WHERE id = ?", (str(attempt_id),)
        ).fetchone()
        if row is None:
            raise RecordNotFound
        return Attempt.model_validate(dict(row))

    def get_attempt(self, attempt_id: UUID) -> Attempt:
        with self._connection() as conn:
            return self._attempt(conn, attempt_id)

    def save_review(self, review: DraftReview) -> DraftReview:
        with self._connection(write=True) as conn:
            self._attempt(conn, review.attempt_id)
            conn.execute(
                "INSERT INTO writing_reviews (id, attempt_id, payload, created_at) VALUES (?, ?, ?, ?)",
                (
                    str(review.id),
                    str(review.attempt_id),
                    review.model_dump_json(),
                    review.created_at.isoformat(),
                ),
            )
        return review

    def list_reviews(self, attempt_id: UUID) -> list[DraftReview]:
        with self._connection() as conn:
            self._attempt(conn, attempt_id)
            return [
                DraftReview.model_validate_json(row["payload"])
                for row in conn.execute(
                    "SELECT payload FROM writing_reviews WHERE attempt_id = ? ORDER BY created_at DESC, rowid DESC",
                    (str(attempt_id),),
                )
            ]

    def ignore_review_annotation(
        self, attempt_id: UUID, review_id: UUID, index: int
    ) -> DraftReview:
        with self._connection(write=True) as conn:
            row = conn.execute(
                "SELECT payload FROM writing_reviews WHERE id = ? AND attempt_id = ?",
                (str(review_id), str(attempt_id)),
            ).fetchone()
            if row is None:
                raise RecordNotFound
            review = DraftReview.model_validate_json(row["payload"])
            if not 0 <= index < len(review.annotations):
                raise RecordNotFound
            if index not in review.ignored_annotations:
                review.ignored_annotations.append(index)
                conn.execute(
                    "UPDATE writing_reviews SET payload = ? WHERE id = ?",
                    (review.model_dump_json(), str(review_id)),
                )
            return review

    def save_draft(self, attempt_id: UUID, data: DraftInput) -> Attempt:
        with self._connection(write=True) as conn:
            attempt = self._attempt(conn, attempt_id)
            if attempt.draft_text == data.text:
                if data.word_count is not None:
                    self._save_word_count(conn, attempt_id, data.word_count)
                return attempt
            if attempt.draft_version != data.version:
                raise DraftConflict
            conn.execute(
                """UPDATE writing_attempts SET draft_text = ?, draft_version = draft_version + 1,
                updated_at = ? WHERE id = ?""",
                (data.text, datetime.now(UTC).isoformat(), str(attempt_id)),
            )
            self._save_word_count(
                conn,
                attempt_id,
                data.word_count if data.word_count is not None else _fallback_word_count(data.text),
            )
            return self._attempt(conn, attempt_id)

    @staticmethod
    def _save_word_count(conn: sqlite3.Connection, attempt_id: UUID, word_count: int) -> None:
        conn.execute(
            """INSERT INTO writing_draft_counts (attempt_id, word_count) VALUES (?, ?)
            ON CONFLICT(attempt_id) DO UPDATE SET word_count = excluded.word_count""",
            (str(attempt_id), word_count),
        )

    @staticmethod
    def _submission(row: sqlite3.Row) -> Submission:
        values = dict(row)
        if payload := values.pop("feedback_json", None):
            values["feedback"] = WritingFeedback.model_validate_json(payload)
        return Submission.model_validate(values)

    def get_submission(self, submission_id: UUID) -> Submission:
        with self._connection() as conn:
            row = conn.execute(
                _SUBMISSIONS_WITH_FEEDBACK + " WHERE s.id = ?", (str(submission_id),)
            ).fetchone()
        if row is None:
            raise RecordNotFound
        return self._submission(row)

    def save_feedback(
        self,
        submission_id: UUID,
        feedback: WritingFeedback,
        previous: WritingFeedback | None = None,
    ) -> WritingFeedback:
        with self._connection(write=True) as conn:
            conn.execute(
                """INSERT INTO writing_feedback (submission_id, payload) VALUES (?, ?)
                ON CONFLICT(submission_id) DO UPDATE SET payload = excluded.payload
                WHERE writing_feedback.payload = ?""",
                (
                    str(submission_id),
                    feedback.model_dump_json(),
                    previous.model_dump_json() if previous is not None else None,
                ),
            )
            row = conn.execute(
                "SELECT payload FROM writing_feedback WHERE submission_id = ?",
                (str(submission_id),),
            ).fetchone()
            return WritingFeedback.model_validate_json(row["payload"])

    def list_submissions(self, attempt_id: UUID) -> list[Submission]:
        with self._connection() as conn:
            self._attempt(conn, attempt_id)
            return [
                self._submission(row)
                for row in conn.execute(
                    _SUBMISSIONS_WITH_FEEDBACK
                    + " WHERE s.attempt_id = ? ORDER BY s.revision_no DESC",
                    (str(attempt_id),),
                )
            ]

    def compare_with_previous(self, submission_id: UUID) -> list[RevisionChange]:
        with self._connection() as conn:
            current = conn.execute(
                "SELECT * FROM writing_submissions WHERE id = ?", (str(submission_id),)
            ).fetchone()
            if current is None:
                raise RecordNotFound
            previous = conn.execute(
                "SELECT text FROM writing_submissions WHERE attempt_id = ? AND revision_no = ?",
                (current["attempt_id"], current["revision_no"] - 1),
            ).fetchone()
            if previous is None:
                raise RecordNotFound
        old, new = (
            re.split(r"(?<=[.!?。！？\n])", row["text"].rstrip()) for row in (previous, current)
        )
        changes = []
        for kind, i, j, k, end in SequenceMatcher(None, old, new).get_opcodes():
            if kind in ("delete", "replace") and (removed := "".join(old[i:j])):
                changes.append(RevisionChange(kind="removed", text=removed))
            if kind in ("insert", "replace", "equal") and (text := "".join(new[k:end])):
                changes.append(
                    RevisionChange(kind="equal" if kind == "equal" else "added", text=text)
                )
        return changes

    def submit(self, attempt_id: UUID, data: SubmissionInput) -> Submission:
        with self._connection(write=True) as conn:
            attempt = self._attempt(conn, attempt_id)
            existing = conn.execute(
                _SUBMISSIONS_WITH_FEEDBACK + " WHERE s.id = ?", (str(data.submission_id),)
            ).fetchone()
            if existing is not None:
                submission = self._submission(existing)
                if (
                    submission.attempt_id != attempt_id
                    or submission.draft_version != data.draft_version
                ):
                    raise DraftConflict
                return submission
            if attempt.draft_version != data.draft_version:
                raise DraftConflict
            text = attempt.draft_text.rstrip()
            if not text:
                raise EmptyDraft
            previous = conn.execute(
                _SUBMISSIONS_WITH_FEEDBACK
                + " WHERE s.attempt_id = ? ORDER BY s.revision_no DESC LIMIT 1",
                (str(attempt_id),),
            ).fetchone()
            if previous is not None and previous["text"].rstrip() == text:
                return self._submission(previous)
            revision = 1 if previous is None else previous["revision_no"] + 1
            submission = Submission(
                id=data.submission_id,
                attempt_id=attempt_id,
                revision_no=revision,
                draft_version=data.draft_version,
                text=text,
                submitted_at=datetime.now(UTC),
                note=data.note,
            )
            conn.execute(
                """INSERT INTO writing_submissions
                (id, attempt_id, revision_no, draft_version, text, submitted_at)
                VALUES (:id, :attempt_id, :revision_no, :draft_version, :text, :submitted_at)""",
                submission.model_dump(mode="json"),
            )
            if submission.note:
                conn.execute(
                    "INSERT INTO writing_revision_notes (submission_id, note) VALUES (?, ?)",
                    (str(submission.id), submission.note),
                )
            return submission
