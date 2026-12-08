"""SQLite persistence for one workspace's language learning records."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
import sqlite3
from typing import Literal
from uuid import UUID, uuid4

from deeptutor.services.path_service import get_path_service

from .models import (
    Attempt,
    DraftInput,
    Material,
    MaterialInput,
    Submission,
    SubmissionInput,
    Task,
    TaskInput,
    WritingFeedback,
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
"""

_SUBMISSIONS_WITH_FEEDBACK = """
SELECT s.*, f.payload AS feedback_json
FROM writing_submissions AS s
LEFT JOIN writing_feedback AS f ON f.submission_id = s.id
"""


class RecordNotFound(Exception):
    pass


class DraftConflict(Exception):
    pass


class EmptyDraft(Exception):
    pass


class LanguageLearningStore:
    def __init__(self, root: Path | None = None) -> None:
        root = root if root is not None else get_path_service().get_workspace_dir()
        root.mkdir(parents=True, exist_ok=True)
        self.db_path = root / "language-learning.sqlite3"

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
                Task.model_validate_json(row["payload"])
                for row in conn.execute("SELECT payload FROM writing_tasks ORDER BY rowid DESC")
            ]

    def get_task(self, task_id: UUID) -> Task:
        with self._connection() as conn:
            row = conn.execute(
                "SELECT payload FROM writing_tasks WHERE id = ?", (str(task_id),)
            ).fetchone()
        if row is None:
            raise RecordNotFound
        return Task.model_validate_json(row["payload"])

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

    def save_draft(self, attempt_id: UUID, data: DraftInput) -> Attempt:
        with self._connection(write=True) as conn:
            attempt = self._attempt(conn, attempt_id)
            if attempt.draft_text == data.text:
                return attempt
            if attempt.draft_version != data.version:
                raise DraftConflict
            conn.execute(
                """UPDATE writing_attempts SET draft_text = ?, draft_version = draft_version + 1,
                updated_at = ? WHERE id = ?""",
                (data.text, datetime.now(UTC).isoformat(), str(attempt_id)),
            )
            return self._attempt(conn, attempt_id)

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
            if not attempt.draft_text.strip():
                raise EmptyDraft
            previous = conn.execute(
                _SUBMISSIONS_WITH_FEEDBACK
                + " WHERE s.attempt_id = ? ORDER BY s.revision_no DESC LIMIT 1",
                (str(attempt_id),),
            ).fetchone()
            if previous is not None and previous["draft_version"] == data.draft_version:
                return self._submission(previous)
            revision = 1 if previous is None else previous["revision_no"] + 1
            submission = Submission(
                id=data.submission_id,
                attempt_id=attempt_id,
                revision_no=revision,
                draft_version=data.draft_version,
                text=attempt.draft_text,
                submitted_at=datetime.now(UTC),
            )
            conn.execute(
                """INSERT INTO writing_submissions
                (id, attempt_id, revision_no, draft_version, text, submitted_at)
                VALUES (:id, :attempt_id, :revision_no, :draft_version, :text, :submitted_at)""",
                submission.model_dump(mode="json"),
            )
            return submission
