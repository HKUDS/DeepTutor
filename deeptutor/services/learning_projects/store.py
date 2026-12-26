"""Workspace-local snapshots with optimistic concurrency across API workers."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
import sqlite3
import time

from deeptutor.services.learning_projects.models import ProjectSummary, StoredProject
from deeptutor.services.path_service import get_path_service
from deeptutor.utils.secret_files import ensure_private_directory


class ProjectConflict(Exception):
    """The project changed while a planner or reviewer was working."""


class LearningProjectStore:
    def __init__(self, root: Path | None = None):
        directory = root or get_path_service().get_workspace_feature_dir("learning_projects")
        self.path = directory / "projects.sqlite3"
        if (
            directory.is_symlink()
            or self.path.is_symlink()
            or (self.path.resolve().parent.parent != directory.parent.resolve())
        ):
            raise OSError("Invalid project storage location")

    def _read(self) -> sqlite3.Connection:
        return sqlite3.connect(f"{self.path.resolve().as_uri()}?mode=ro", uri=True, timeout=10)

    def summaries(self, *, archived: bool = False) -> list[ProjectSummary]:
        if not self.path.exists():
            return []
        with closing(self._read()) as db:
            rows = db.execute(
                "SELECT summary FROM projects WHERE archived=? ORDER BY updated DESC, id",
                (archived,),
            )
            return [ProjectSummary.model_validate_json(row[0]) for row in rows]

    def get(self, project_id: str) -> StoredProject:
        if self.path.exists():
            with closing(self._read()) as db:
                row = db.execute(
                    "SELECT payload FROM projects WHERE id=?", (project_id,)
                ).fetchone()
                if row:
                    return StoredProject.model_validate_json(row[0])
        raise KeyError(project_id)

    def save(self, state: StoredProject, *, expected_revision: int | None = None) -> StoredProject:
        """Never hold a database lock over model inference or replace another tab's work."""
        project = state.project
        project.updated_at = time.time()
        project.revision = (expected_revision or 0) + 1
        values = (
            project.revision,
            project.updated_at,
            project.archived,
            project.summary().model_dump_json(),
            state.model_dump_json(),
            project.id,
        )
        ensure_private_directory(self.path.parent)
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS projects (id TEXT PRIMARY KEY, revision INTEGER NOT NULL, "
                "updated REAL NOT NULL, archived INTEGER NOT NULL, summary TEXT NOT NULL, payload TEXT NOT NULL)"
            )
            if expected_revision is None:
                db.execute(
                    "INSERT INTO projects (revision,updated,archived,summary,payload,id) VALUES (?,?,?,?,?,?)",
                    values,
                )
            else:
                result = db.execute(
                    "UPDATE projects SET revision=?,updated=?,archived=?,summary=?,payload=? "
                    "WHERE id=? AND revision=?",
                    (*values, expected_revision),
                )
                if result.rowcount != 1:
                    raise ProjectConflict
        return state
