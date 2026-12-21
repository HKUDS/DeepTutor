"""SQLite schema and row serialization helpers for Pyramid Artifacts."""

from __future__ import annotations

from collections.abc import Sequence
import json
import sqlite3
from typing import TYPE_CHECKING, Any

from .models import Artifact, ArtifactLayer

if TYPE_CHECKING:
    from deeptutor.learning.timeline.engine import LearningTimelineEngine

ARTIFACTS_SCHEMA = """
CREATE TABLE IF NOT EXISTS timeline_artifacts (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    subject TEXT NOT NULL,
    kp_id TEXT NOT NULL,
    layer TEXT NOT NULL,
    kind TEXT NOT NULL,
    terms_json TEXT NOT NULL,
    steps_json TEXT NOT NULL,
    blob_sha256 TEXT NOT NULL,
    source_commit_id TEXT,
    branch_name TEXT NOT NULL DEFAULT 'main',
    parent_artifact_ids_json TEXT NOT NULL,
    metadata_json TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_timeline_artifacts_layer ON timeline_artifacts(layer, subject, kp_id);
CREATE INDEX IF NOT EXISTS idx_timeline_artifacts_branch ON timeline_artifacts(branch_name, created_at);
"""


def canonical_blob_text(
    title: str,
    layer: ArtifactLayer,
    kind: str,
    terms: Sequence[str],
    steps: Sequence[dict[str, Any] | str],
    content: str,
) -> str:
    """Return deterministic text payload to store in ``timeline_blobs``."""
    if content:
        return content
    return json.dumps(
        {"title": title, "layer": layer, "kind": kind, "terms": list(terms), "steps": list(steps)},
        sort_keys=True,
        ensure_ascii=False,
    )


def row_to_artifact(
    engine: LearningTimelineEngine, conn: sqlite3.Connection, row: sqlite3.Row
) -> Artifact:
    """Hydrate an :class:`Artifact` from a ``timeline_artifacts`` row and ``timeline_blobs``."""
    blob_sha = str(row["blob_sha256"])
    return Artifact(
        id=str(row["id"]),
        title=str(row["title"]),
        subject=str(row["subject"]),
        kp_id=str(row["kp_id"]),
        layer=row["layer"],
        kind=str(row["kind"]),
        terms=list(json.loads(row["terms_json"] or "[]")),
        steps=list(json.loads(row["steps_json"] or "[]")),
        content=engine._read_blob(conn, blob_sha) or "",
        blob_sha256=blob_sha,
        source_commit_id=str(row["source_commit_id"]) if row["source_commit_id"] else None,
        branch_name=str(row["branch_name"]),
        parent_artifact_ids=list(json.loads(row["parent_artifact_ids_json"] or "[]")),
        metadata=dict(json.loads(row["metadata_json"] or "{}")),
        created_at=float(row["created_at"]),
    )
