"""Lightweight learning-branch fork/list operations and shared ref helpers."""

from __future__ import annotations

import json
import sqlite3
import time
from typing import TYPE_CHECKING

from .objects import BranchInfo

if TYPE_CHECKING:
    from .engine import LearningTimelineEngine


def get_ref(conn: sqlite3.Connection, ref_name: str) -> str | None:
    """Return the commit_id currently pointed to by ``ref_name``."""
    row = conn.execute(
        "SELECT commit_id FROM timeline_refs WHERE ref_name = ?", (ref_name,)
    ).fetchone()
    return str(row["commit_id"]) if row else None


def upsert_ref(conn: sqlite3.Connection, ref_name: str, commit_id: str) -> None:
    """Create or update a branch/timeline ref pointer."""
    conn.execute(
        """INSERT INTO timeline_refs (ref_name, commit_id) VALUES (?, ?)
           ON CONFLICT(ref_name) DO UPDATE SET commit_id = excluded.commit_id""",
        (ref_name, commit_id),
    )


def upsert_branch_meta(
    conn: sqlite3.Connection,
    *,
    name: str,
    parent_branch: str | None,
    parent_commit_id: str | None,
    anchor_step: int | str | None,
    concept: str,
    created_at: float,
) -> None:
    """Persist lightweight branch provenance metadata in ``timeline_branches``."""
    conn.execute(
        """INSERT OR REPLACE INTO timeline_branches
           (name, parent_branch, parent_commit_id, anchor_step_json, concept, created_at)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (name, parent_branch, parent_commit_id, json.dumps(anchor_step), concept, created_at),
    )


def ensure_main_seeded(conn: sqlite3.Connection, now: float) -> str | None:
    """Ensure ``main`` ref exists when commits were previously written only to ``HEAD``."""
    main_head = get_ref(conn, "main")
    if main_head is not None:
        return main_head
    head_commit = get_ref(conn, "HEAD")
    if head_commit is None:
        return None
    upsert_ref(conn, "main", head_commit)
    upsert_branch_meta(
        conn,
        name="main",
        parent_branch=None,
        parent_commit_id=None,
        anchor_step=None,
        concept="",
        created_at=now,
    )
    return head_commit


def sync_head_if_tracking(
    conn: sqlite3.Connection, target_branch: str, old_head: str | None, new_head: str
) -> None:
    """Keep ``HEAD`` aligned with ``main`` when ``HEAD`` was tracking the previous main commit."""
    if target_branch != "main":
        return
    current_head = get_ref(conn, "HEAD")
    if current_head is None or current_head == old_head:
        upsert_ref(conn, "HEAD", new_head)


def _find_parent_branch(conn: sqlite3.Connection, commit_id: str, prefer_main: bool) -> str | None:
    if prefer_main and get_ref(conn, "main") == commit_id:
        return "main"
    rows = conn.execute(
        "SELECT ref_name FROM timeline_refs WHERE commit_id = ? AND ref_name != 'HEAD' ORDER BY ref_name",
        (commit_id,),
    ).fetchall()
    names = [str(r["ref_name"]) for r in rows]
    return "main" if "main" in names else (names[0] if names else None)


def fork_branch_op(
    engine: LearningTimelineEngine,
    name: str,
    *,
    parent_commit_id: str | None = None,
    anchor_step: int | str | None = None,
    concept: str = "",
    timestamp: float | None = None,
) -> BranchInfo:
    """Create a lightweight learning branch anchored to ``parent_commit_id`` or main/HEAD."""
    from .engine import TimelineNotFoundError

    branch_name = name.strip()
    if not branch_name or branch_name == "HEAD":
        raise ValueError(f"Invalid branch name: {name!r}")

    now = float(timestamp if timestamp is not None else time.time())
    conn = engine._connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        if get_ref(conn, branch_name) is not None:
            conn.rollback()
            raise ValueError(f"Branch already exists: {branch_name!r}")

        main_head = ensure_main_seeded(conn, now)
        if parent_commit_id is not None:
            exists = conn.execute(
                "SELECT 1 FROM timeline_commits WHERE commit_id = ?", (parent_commit_id,)
            ).fetchone()
            if exists is None:
                conn.rollback()
                raise TimelineNotFoundError(f"Unknown parent_commit_id: {parent_commit_id!r}")
            base_commit_id = parent_commit_id
        else:
            base_commit_id = main_head or get_ref(conn, "HEAD")
            if base_commit_id is None:
                conn.rollback()
                raise TimelineNotFoundError(
                    "Cannot fork branch: no base commit on 'main' or 'HEAD'"
                )

        parent_branch = _find_parent_branch(
            conn, base_commit_id, prefer_main=parent_commit_id is None
        )
        upsert_ref(conn, branch_name, base_commit_id)
        upsert_branch_meta(
            conn,
            name=branch_name,
            parent_branch=parent_branch,
            parent_commit_id=base_commit_id,
            anchor_step=anchor_step,
            concept=concept,
            created_at=now,
        )
        conn.commit()
        return BranchInfo(
            name=branch_name,
            head_commit_id=base_commit_id,
            parent_branch=parent_branch,
            parent_commit_id=base_commit_id,
            anchor_step=anchor_step,
            concept=concept,
            created_at=now,
        )
    finally:
        conn.close()


def list_branches_op(engine: LearningTimelineEngine) -> list[BranchInfo]:
    """Return all known branches with their HEAD commit and fork provenance."""
    conn = engine._connect()
    try:
        rows = conn.execute(
            """SELECT r.ref_name, r.commit_id, b.parent_branch, b.parent_commit_id,
                      b.anchor_step_json, b.concept, b.created_at
               FROM timeline_refs r
               LEFT JOIN timeline_branches b ON b.name = r.ref_name
               WHERE r.ref_name != 'HEAD'
               ORDER BY CASE WHEN r.ref_name = 'main' THEN 0 ELSE 1 END,
                        COALESCE(b.created_at, 0.0), r.ref_name"""
        ).fetchall()
        branches = [
            BranchInfo(
                name=str(row["ref_name"]),
                head_commit_id=str(row["commit_id"]),
                parent_branch=str(row["parent_branch"]) if row["parent_branch"] else None,
                parent_commit_id=str(row["parent_commit_id"]) if row["parent_commit_id"] else None,
                anchor_step=json.loads(row["anchor_step_json"])
                if row["anchor_step_json"] is not None
                else None,
                concept=str(row["concept"] or ""),
                created_at=float(row["created_at"]) if row["created_at"] is not None else 0.0,
            )
            for row in rows
        ]
        if not any(b.name == "main" for b in branches):
            head_id = get_ref(conn, "HEAD")
            if head_id is not None:
                branches.insert(0, BranchInfo(name="main", head_commit_id=head_id))
        return branches
    finally:
        conn.close()
