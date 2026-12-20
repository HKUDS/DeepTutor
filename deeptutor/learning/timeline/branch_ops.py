"""Merge and promote operations for learning branches."""

from __future__ import annotations

import re
import time
from typing import TYPE_CHECKING

from .branches import (
    ensure_main_seeded,
    get_ref,
    sync_head_if_tracking,
    upsert_branch_meta,
    upsert_ref,
)
from .objects import CommitTrailers, LearningCommit, PromoteBranchResult
from .projector import project_tree_to_directory

if TYPE_CHECKING:
    from .engine import LearningTimelineEngine

_SAFE_SLUG_RE = re.compile(r"[^A-Za-z0-9._-]+")


def _safe_slug(name: str) -> str:
    return _SAFE_SLUG_RE.sub("_", name.strip()).strip("_") or "branch"


def merge_branch_op(
    engine: LearningTimelineEngine,
    source_branch: str,
    *,
    target_branch: str = "main",
    summary: str = "",
    summary_blob_sha256: str | None = None,
    timestamp: float | None = None,
) -> LearningCommit:
    """Append a provenance-tracked merge summary commit onto ``target_branch``."""
    from .engine import TimelineNotFoundError

    if source_branch == target_branch:
        raise ValueError(f"Cannot merge branch {source_branch!r} into itself")

    now = float(timestamp if timestamp is not None else time.time())
    conn = engine._connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        if "main" in (source_branch, target_branch):
            ensure_main_seeded(conn, now)
        source_head = get_ref(conn, source_branch)
        if source_head is None:
            conn.rollback()
            raise TimelineNotFoundError(f"Unknown source branch: {source_branch!r}")
        target_head = get_ref(conn, target_branch)
        if target_head is None:
            conn.rollback()
            raise TimelineNotFoundError(f"Unknown target branch: {target_branch!r}")

        src_row = conn.execute(
            "SELECT subject, kp_id FROM timeline_commits WHERE commit_id = ?", (source_head,)
        ).fetchone()
        tgt_row = conn.execute(
            "SELECT subject, kp_id FROM timeline_commits WHERE commit_id = ?", (target_head,)
        ).fetchone()
        subject = str(
            (src_row["subject"] if src_row else None)
            or (tgt_row["subject"] if tgt_row else "general")
        )
        kp_id = str((src_row["kp_id"] if src_row else "") or (tgt_row["kp_id"] if tgt_row else ""))

        if summary_blob_sha256 is not None:
            note_body = engine._read_blob(conn, summary_blob_sha256)
            if note_body is None:
                conn.rollback()
                raise TimelineNotFoundError(f"Unknown summary_blob_sha256: {summary_blob_sha256!r}")
            commit_summary = (
                summary.strip() or f"Merge branch '{source_branch}' into '{target_branch}'"
            )
        else:
            commit_summary = (
                summary.strip()
                or f"Merge branch '{source_branch}' ({source_head[:8]}) into '{target_branch}'"
            )
            note_body = (
                f"# Merge Summary: {source_branch} -> {target_branch}\n\n"
                f"- source_branch: `{source_branch}`\n"
                f"- source_commit: `{source_head}`\n"
                f"- summary: {commit_summary}\n"
            )

        target_tree = engine._load_tree(conn, target_head)
        base_path = f"merges/{_safe_slug(source_branch)}/{source_head[:8]}"
        merge_path = f"{base_path}.md"
        idx = 2
        while merge_path in target_tree:
            merge_path = f"{base_path}-{idx}.md"
            idx += 1
        conn.commit()
    finally:
        conn.close()

    trailers = CommitTrailers(
        channel="branch_merge",
        evidence_refs=[f"branch:{source_branch}", f"commit:{source_head}"],
        merged_from=source_branch,
        merged_from_commit_id=source_head,
    )
    committed = engine.commit(
        {merge_path: note_body},
        subject=subject,
        kp_id=kp_id,
        action="merge",
        summary=commit_summary,
        trailers=trailers,
        expected_parent=target_head,
        ref=target_branch,
        timestamp=now,
    )
    assert committed is not None
    conn = engine._connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        sync_head_if_tracking(conn, target_branch, target_head, committed.commit_id)
        conn.commit()
    finally:
        conn.close()
    return committed


def promote_branch_op(
    engine: LearningTimelineEngine,
    branch: str,
    *,
    target_main: str = "main",
    timestamp: float | None = None,
) -> PromoteBranchResult:
    """Promote ``branch`` to become ``target_main``, preserving prior main as ``backup/...``."""
    from .engine import TimelineNotFoundError

    if branch == target_main:
        raise ValueError(f"Branch {branch!r} is already {target_main!r}")
    now = float(timestamp if timestamp is not None else time.time())
    conn = engine._connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        if target_main == "main":
            ensure_main_seeded(conn, now)
        branch_head = get_ref(conn, branch)
        if branch_head is None:
            conn.rollback()
            raise TimelineNotFoundError(f"Unknown branch: {branch!r}")
        main_head = get_ref(conn, target_main)
        if main_head is None:
            conn.rollback()
            raise TimelineNotFoundError(f"Unknown target main branch: {target_main!r}")

        base_backup = f"backup/{target_main}-{main_head[:8]}"
        backup_name, suffix = base_backup, 2
        while get_ref(conn, backup_name) is not None:
            backup_name = f"{base_backup}-{suffix}"
            suffix += 1
        upsert_ref(conn, backup_name, main_head)
        upsert_branch_meta(
            conn,
            name=backup_name,
            parent_branch=target_main,
            parent_commit_id=main_head,
            anchor_step=None,
            concept=f"Backup of {target_main} before promoting {branch}",
            created_at=now,
        )
        upsert_ref(conn, target_main, branch_head)
        sync_head_if_tracking(conn, target_main, main_head, branch_head)
        conn.commit()

        if engine.projection_root is not None and target_main == "main":
            tree = engine._load_tree(conn, branch_head)
            rendered = {p: engine._read_blob(conn, sha) or "" for p, sha in tree.items()}
            project_tree_to_directory(
                engine.projection_root,
                rendered,
                recent_commits=engine._recent_commits_in_conn(conn, limit=15),
            )
        return PromoteBranchResult(
            promoted_branch=branch,
            target_main=target_main,
            new_main_commit_id=branch_head,
            previous_main_commit_id=main_head,
            backup_branch=backup_name,
        )
    finally:
        conn.close()
