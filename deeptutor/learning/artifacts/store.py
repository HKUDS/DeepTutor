"""SQLite content-addressed store for L0-L3 Pyramid Artifacts reusing timeline_blobs."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import hashlib
import json
from pathlib import Path
import sqlite3
import time
from typing import Any

from deeptutor.learning.timeline.engine import LearningTimelineEngine, TimelineNotFoundError
from deeptutor.learning.timeline.objects import blob_sha256

from ._schema import ARTIFACTS_SCHEMA, canonical_blob_text, row_to_artifact
from .composer import combine_artifacts_op, extract_artifact_op
from .models import Artifact, ArtifactLayer, RetellDiffResult
from .retell import build_retell_diff


class ArtifactStore:
    """Manages L0-L3 artifacts in the same SQLite database as ``LearningTimelineEngine``."""

    def __init__(
        self, engine: LearningTimelineEngine | None = None, *, db_path: Path | None = None
    ) -> None:
        if engine is not None:
            self.engine = engine
        elif db_path is not None:
            self.engine = LearningTimelineEngine(db_path=db_path)
        else:
            raise ValueError("Either engine or db_path must be provided")

    def _connect(self) -> sqlite3.Connection:
        conn = self.engine._connect()
        conn.executescript(ARTIFACTS_SCHEMA)
        return conn

    def save_artifact(
        self,
        *,
        title: str,
        layer: ArtifactLayer,
        subject: str = "general",
        kp_id: str = "",
        kind: str = "note",
        terms: Sequence[str] = (),
        steps: Sequence[dict[str, Any] | str] = (),
        content: str = "",
        source_commit_id: str | None = None,
        branch_name: str = "main",
        parent_artifact_ids: Sequence[str] = (),
        artifact_id: str | None = None,
        metadata: Mapping[str, Any] | None = None,
        created_at: float | None = None,
    ) -> Artifact:
        """Persist content-addressed artifact blob into ``timeline_blobs`` and index it."""
        term_list = [str(t) for t in terms]
        step_list = list(steps)
        parent_ids = [str(pid) for pid in parent_artifact_ids]
        meta = dict(metadata or {})
        now = float(created_at if created_at is not None else time.time())
        blob_text = canonical_blob_text(title, layer, kind, term_list, step_list, content)
        sha = blob_sha256(blob_text)
        id_seed = json.dumps(
            {
                "sha": sha,
                "title": title,
                "layer": layer,
                "kind": kind,
                "branch_name": branch_name,
                "parent_artifact_ids": parent_ids,
                "source_commit_id": source_commit_id,
            },
            sort_keys=True,
            ensure_ascii=False,
        )
        resolved_id = (
            artifact_id or f"art-{hashlib.sha256(id_seed.encode('utf-8')).hexdigest()[:12]}"
        )

        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "INSERT OR IGNORE INTO timeline_blobs (sha256, content, byte_len) VALUES (?, ?, ?)",
                (sha, blob_text, len(blob_text.encode("utf-8"))),
            )
            conn.execute(
                """INSERT OR REPLACE INTO timeline_artifacts
                   (id, title, subject, kp_id, layer, kind, terms_json, steps_json, blob_sha256,
                    source_commit_id, branch_name, parent_artifact_ids_json, metadata_json, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    resolved_id,
                    title,
                    subject,
                    kp_id,
                    layer,
                    kind,
                    json.dumps(term_list, ensure_ascii=False),
                    json.dumps(step_list, ensure_ascii=False),
                    sha,
                    source_commit_id,
                    branch_name,
                    json.dumps(parent_ids, ensure_ascii=False),
                    json.dumps(meta, ensure_ascii=False),
                    now,
                ),
            )
            conn.commit()
        finally:
            conn.close()

        return Artifact(
            id=resolved_id,
            title=title,
            subject=subject,
            kp_id=kp_id,
            layer=layer,
            kind=kind,
            terms=term_list,
            steps=step_list,
            content=blob_text,
            blob_sha256=sha,
            source_commit_id=source_commit_id,
            branch_name=branch_name,
            parent_artifact_ids=parent_ids,
            metadata=meta,
            created_at=now,
        )

    def get_artifact(self, artifact_id: str) -> Artifact:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM timeline_artifacts WHERE id = ?", (artifact_id,)
            ).fetchone()
            if row is None:
                raise TimelineNotFoundError(f"Unknown artifact_id: {artifact_id!r}")
            return row_to_artifact(self.engine, conn, row)
        finally:
            conn.close()

    def list_artifacts(
        self,
        *,
        layer: ArtifactLayer | None = None,
        subject: str | None = None,
        kp_id: str | None = None,
        branch_name: str | None = None,
        limit: int = 100,
    ) -> list[Artifact]:
        clauses: list[str] = []
        params: list[Any] = []
        for col, val in (
            ("layer", layer),
            ("subject", subject),
            ("kp_id", kp_id),
            ("branch_name", branch_name),
        ):
            if val:
                clauses.append(f"{col} = ?")
                params.append(val)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        conn = self._connect()
        try:
            rows = conn.execute(
                f"SELECT * FROM timeline_artifacts {where} ORDER BY created_at DESC LIMIT ?",  # nosec B608
                [*params, max(1, limit)],
            ).fetchall()
            return [row_to_artifact(self.engine, conn, row) for row in rows]
        finally:
            conn.close()

    def extract_artifact(self, source_id: str, **kwargs: Any) -> Artifact:
        """Extract selected steps from ``source_id`` into a child artifact."""
        return extract_artifact_op(self, source_id, **kwargs)

    def combine_artifacts(self, source_ids: Sequence[str], **kwargs: Any) -> Artifact:
        """Combine multiple artifacts across branches into a review deck artifact."""
        return combine_artifacts_op(self, source_ids, **kwargs)

    def build_retell_diff(
        self,
        learner_steps: Sequence[Mapping[str, Any] | str],
        *,
        reference_artifact_id: str | None = None,
        reference_steps: Sequence[Mapping[str, Any] | str] | None = None,
        title: str = "Teach Others Retell Diff",
    ) -> RetellDiffResult:
        """Generate a Teach Others dual-diagram diff against an artifact or step list."""
        ref = (
            reference_steps
            if reference_steps is not None
            else (
                self.get_artifact(reference_artifact_id).steps
                if reference_artifact_id is not None
                else None
            )
        )
        if ref is None:
            raise ValueError("Either reference_artifact_id or reference_steps must be provided")
        return build_retell_diff(ref, learner_steps, title=title)
