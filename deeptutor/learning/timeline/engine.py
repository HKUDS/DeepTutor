"""Pure-Python + SQLite WAL implementation of Git's Blob/Tree/Commit/Diff/Blame/Revert."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import difflib
import hashlib
import json
from pathlib import Path
import sqlite3
import time
from typing import Any

from .objects import (
    BlameLine,
    BranchInfo,
    CommitTrailers,
    DiffFileHunk,
    LearningCommit,
    PromoteBranchResult,
    TreeManifest,
    blob_sha256,
)
from .projector import project_tree_to_directory

_DEFAULT_REF = "HEAD"

_SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;

CREATE TABLE IF NOT EXISTS timeline_blobs (
    sha256 TEXT PRIMARY KEY,
    content TEXT NOT NULL,
    byte_len INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS timeline_trees (
    tree_sha TEXT PRIMARY KEY,
    manifest_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS timeline_commits (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    commit_id TEXT UNIQUE NOT NULL,
    parent_id TEXT,
    timestamp REAL NOT NULL,
    subject TEXT NOT NULL,
    kp_id TEXT NOT NULL,
    action TEXT NOT NULL,
    summary TEXT NOT NULL,
    changed_paths_json TEXT NOT NULL,
    trailers_json TEXT NOT NULL,
    tree_sha TEXT NOT NULL,
    reverts_commit_id TEXT
);

CREATE INDEX IF NOT EXISTS idx_timeline_commits_kp ON timeline_commits(kp_id, seq);
CREATE INDEX IF NOT EXISTS idx_timeline_commits_subject ON timeline_commits(subject, seq);

CREATE TABLE IF NOT EXISTS timeline_refs (
    ref_name TEXT PRIMARY KEY,
    commit_id TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS timeline_branches (
    name TEXT PRIMARY KEY,
    parent_branch TEXT,
    parent_commit_id TEXT,
    anchor_step_json TEXT,
    concept TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);
"""


class CommitConflictError(RuntimeError):
    """Raised when an optimistic CAS ``expected_parent`` no longer matches ``HEAD``."""


class TimelineNotFoundError(KeyError):
    """Raised when a requested commit or path does not exist in the timeline."""


def _normalize_logical_path(path: str) -> str:
    cleaned = str(path or "").strip().replace("\\", "/").lstrip("/")
    if not cleaned or ".." in Path(cleaned).parts:
        raise ValueError(f"Invalid logical timeline path: {path!r}")
    return cleaned


def _compute_commit_id(
    *,
    parent_id: str | None,
    tree_sha: str,
    timestamp: float,
    subject: str,
    kp_id: str,
    action: str,
    summary: str,
) -> str:
    payload = json.dumps(
        {
            "parent_id": parent_id,
            "tree_sha": tree_sha,
            "timestamp": round(timestamp, 6),
            "subject": subject,
            "kp_id": kp_id,
            "action": action,
            "summary": summary,
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


class LearningTimelineEngine:
    """Content-addressed, transactional learning timeline store without external git."""

    def __init__(self, db_path: Path, *, projection_root: Path | None = None) -> None:
        self.db_path = Path(db_path)
        self.projection_root = Path(projection_root) if projection_root is not None else None

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.executescript(_SCHEMA_SQL)
        return conn

    def head(self, ref: str = _DEFAULT_REF) -> str | None:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT commit_id FROM timeline_refs WHERE ref_name = ?",
                (ref,),
            ).fetchone()
            return str(row["commit_id"]) if row else None
        finally:
            conn.close()

    def _load_tree(self, conn: sqlite3.Connection, commit_id: str | None) -> dict[str, str]:
        if not commit_id:
            return {}
        row = conn.execute(
            "SELECT tree_sha FROM timeline_commits WHERE commit_id = ?",
            (commit_id,),
        ).fetchone()
        if row is None:
            raise TimelineNotFoundError(f"Unknown commit_id: {commit_id!r}")
        tree_row = conn.execute(
            "SELECT manifest_json FROM timeline_trees WHERE tree_sha = ?",
            (row["tree_sha"],),
        ).fetchone()
        if tree_row is None:
            return {}
        data = json.loads(tree_row["manifest_json"])
        return dict(data) if isinstance(data, dict) else {}

    def _read_blob(self, conn: sqlite3.Connection, sha: str | None) -> str | None:
        if not sha:
            return None
        row = conn.execute(
            "SELECT content FROM timeline_blobs WHERE sha256 = ?",
            (sha,),
        ).fetchone()
        return str(row["content"]) if row is not None else None

    def _commit_from_row(self, row: sqlite3.Row) -> LearningCommit:
        trailers = CommitTrailers.model_validate(json.loads(row["trailers_json"] or "{}"))
        return LearningCommit(
            seq=int(row["seq"]),
            commit_id=str(row["commit_id"]),
            parent_id=str(row["parent_id"]) if row["parent_id"] else None,
            timestamp=float(row["timestamp"]),
            subject=str(row["subject"]),
            kp_id=str(row["kp_id"]),
            action=str(row["action"]),
            summary=str(row["summary"]),
            changed_paths=list(json.loads(row["changed_paths_json"] or "[]")),
            trailers=trailers,
            tree_sha=str(row["tree_sha"]),
            reverts_commit_id=str(row["reverts_commit_id"]) if row["reverts_commit_id"] else None,
            merged_from=trailers.merged_from,
        )

    def commit(
        self,
        updates: Mapping[str, str | None],
        *,
        subject: str = "general",
        kp_id: str = "",
        action: str = "update",
        summary: str = "",
        trailers: CommitTrailers | None = None,
        expected_parent: str | None = "__UNSET__",
        ref: str = _DEFAULT_REF,
        timestamp: float | None = None,
        reverts_commit_id: str | None = None,
    ) -> LearningCommit | None:
        """Atomically persist content-addressed blobs and append a new timeline commit.

        Returns ``None`` when ``updates`` produces no material tree change (skipping
        empty commits). Raises :class:`CommitConflictError` if ``expected_parent``
        does not match current ``ref``.
        """
        normalized_updates = {_normalize_logical_path(k): v for k, v in updates.items()}
        now = float(timestamp if timestamp is not None else time.time())
        effective_trailers = trailers or CommitTrailers()

        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            ref_row = conn.execute(
                "SELECT commit_id FROM timeline_refs WHERE ref_name = ?",
                (ref,),
            ).fetchone()
            current_head = str(ref_row["commit_id"]) if ref_row else None

            if expected_parent != "__UNSET__" and current_head != expected_parent:
                conn.rollback()
                raise CommitConflictError(
                    f"Ref {ref!r} moved concurrently (expected {expected_parent!r}, got {current_head!r})"
                )

            base_tree = self._load_tree(conn, current_head)
            new_tree = dict(base_tree)
            changed_paths: list[str] = []

            for path, content in sorted(normalized_updates.items()):
                if content is None:
                    if path in new_tree:
                        del new_tree[path]
                        changed_paths.append(path)
                else:
                    sha = blob_sha256(content)
                    if new_tree.get(path) != sha:
                        conn.execute(
                            """INSERT OR IGNORE INTO timeline_blobs (sha256, content, byte_len)
                               VALUES (?, ?, ?)""",
                            (sha, content, len(content.encode("utf-8"))),
                        )
                        new_tree[path] = sha
                        changed_paths.append(path)

            if not changed_paths:
                conn.rollback()
                return None

            manifest = TreeManifest.from_entries(new_tree)
            conn.execute(
                """INSERT OR IGNORE INTO timeline_trees (tree_sha, manifest_json)
                   VALUES (?, ?)""",
                (
                    manifest.tree_sha,
                    json.dumps(manifest.entries, sort_keys=True, ensure_ascii=False),
                ),
            )

            commit_id = _compute_commit_id(
                parent_id=current_head,
                tree_sha=manifest.tree_sha,
                timestamp=now,
                subject=subject,
                kp_id=kp_id,
                action=action,
                summary=summary,
            )
            cursor = conn.execute(
                """INSERT INTO timeline_commits
                   (commit_id, parent_id, timestamp, subject, kp_id, action, summary,
                    changed_paths_json, trailers_json, tree_sha, reverts_commit_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    commit_id,
                    current_head,
                    now,
                    subject,
                    kp_id,
                    action,
                    summary,
                    json.dumps(changed_paths, ensure_ascii=False),
                    effective_trailers.model_dump_json(),
                    manifest.tree_sha,
                    reverts_commit_id,
                ),
            )
            seq = int(cursor.lastrowid)
            conn.execute(
                """INSERT INTO timeline_refs (ref_name, commit_id)
                   VALUES (?, ?)
                   ON CONFLICT(ref_name) DO UPDATE SET commit_id = excluded.commit_id""",
                (ref, commit_id),
            )
            conn.commit()
            committed = LearningCommit(
                seq=seq,
                commit_id=commit_id,
                parent_id=current_head,
                timestamp=now,
                subject=subject,
                kp_id=kp_id,
                action=action,
                summary=summary,
                changed_paths=changed_paths,
                trailers=effective_trailers,
                tree_sha=manifest.tree_sha,
                reverts_commit_id=reverts_commit_id,
                merged_from=effective_trailers.merged_from,
            )
            if self.projection_root is not None:
                rendered_files = {
                    p: self._read_blob(conn, sha) or "" for p, sha in manifest.entries.items()
                }
                project_tree_to_directory(
                    self.projection_root,
                    rendered_files,
                    recent_commits=self._recent_commits_in_conn(conn, limit=15),
                )
            return committed
        finally:
            conn.close()

    def _recent_commits_in_conn(
        self, conn: sqlite3.Connection, *, limit: int = 15
    ) -> list[LearningCommit]:
        rows = conn.execute(
            "SELECT * FROM timeline_commits ORDER BY seq DESC LIMIT ?",
            (max(1, limit),),
        ).fetchall()
        return [self._commit_from_row(row) for row in rows]

    def get_commit(self, commit_id: str) -> LearningCommit:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM timeline_commits WHERE commit_id = ?",
                (commit_id,),
            ).fetchone()
            if row is None:
                raise TimelineNotFoundError(f"Unknown commit_id: {commit_id!r}")
            return self._commit_from_row(row)
        finally:
            conn.close()

    def read_file(self, logical_path: str, *, at_commit: str | None = None) -> str | None:
        normalized = _normalize_logical_path(logical_path)
        conn = self._connect()
        try:
            target = at_commit or self.head()
            if not target:
                return None
            tree = self._load_tree(conn, target)
            return self._read_blob(conn, tree.get(normalized))
        finally:
            conn.close()

    def list_files(self, *, at_commit: str | None = None, prefix: str = "") -> dict[str, str]:
        conn = self._connect()
        try:
            target = at_commit or self.head()
            if not target:
                return {}
            tree = self._load_tree(conn, target)
            norm_prefix = prefix.lstrip("/")
            return {
                p: self._read_blob(conn, sha) or ""
                for p, sha in tree.items()
                if not norm_prefix or p.startswith(norm_prefix)
            }
        finally:
            conn.close()

    def log(
        self,
        *,
        subject: str | None = None,
        kp_id: str | None = None,
        path: str | None = None,
        limit: int = 50,
    ) -> list[LearningCommit]:
        """Return reverse-chronological causal commits filtered by subject, kp_id, or path."""
        clauses: list[str] = []
        params: list[Any] = []
        if subject:
            clauses.append("subject = ?")
            params.append(subject)
        if kp_id:
            clauses.append("kp_id = ?")
            params.append(kp_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        norm_path = _normalize_logical_path(path) if path else None
        fetch_limit = max(limit * 4, 200) if norm_path else max(1, limit)
        conn = self._connect()
        try:
            rows = conn.execute(
                f"SELECT * FROM timeline_commits {where} ORDER BY seq DESC LIMIT ?",  # nosec B608
                [*params, fetch_limit],
            ).fetchall()
        finally:
            conn.close()
        commits = [self._commit_from_row(row) for row in rows]
        if norm_path:
            commits = [c for c in commits if norm_path in c.changed_paths][:limit]
        return commits[:limit]

    def diff(
        self,
        from_commit: str | None,
        to_commit: str,
        *,
        paths: Sequence[str] | None = None,
    ) -> list[DiffFileHunk]:
        """Compute unified line diffs between ``from_commit`` (or empty) and ``to_commit``."""
        conn = self._connect()
        try:
            tree_a = self._load_tree(conn, from_commit) if from_commit else {}
            tree_b = self._load_tree(conn, to_commit)
            filter_set = {_normalize_logical_path(p) for p in paths} if paths else None
            all_paths = sorted(set(tree_a) | set(tree_b))
            hunks: list[DiffFileHunk] = []
            for p in all_paths:
                if filter_set is not None and p not in filter_set:
                    continue
                sha_a = tree_a.get(p)
                sha_b = tree_b.get(p)
                if sha_a == sha_b:
                    continue
                text_a = self._read_blob(conn, sha_a) or ""
                text_b = self._read_blob(conn, sha_b) or ""
                status = "added" if sha_a is None else ("deleted" if sha_b is None else "modified")
                diff_lines = list(
                    difflib.unified_diff(
                        text_a.splitlines(),
                        text_b.splitlines(),
                        fromfile=f"a/{p}",
                        tofile=f"b/{p}",
                        lineterm="",
                    )
                )
                added = sum(
                    1 for line in diff_lines if line.startswith("+") and not line.startswith("+++")
                )
                removed = sum(
                    1 for line in diff_lines if line.startswith("-") and not line.startswith("---")
                )
                hunks.append(
                    DiffFileHunk(
                        path=p,
                        status=status,
                        added_lines=added,
                        removed_lines=removed,
                        unified_diff="\n".join(diff_lines),
                    )
                )
            return hunks
        finally:
            conn.close()

    def blame(self, logical_path: str, *, at_commit: str | None = None) -> list[BlameLine]:
        """Attribute every line of ``logical_path`` to the commit that introduced it."""
        norm_path = _normalize_logical_path(logical_path)
        conn = self._connect()
        try:
            target_id = at_commit or self.head()
            if not target_id:
                return []
            target_tree = self._load_tree(conn, target_id)
            target_text = self._read_blob(conn, target_tree.get(norm_path))
            if target_text is None:
                return []
            current_lines = target_text.splitlines()
            if not current_lines:
                return []

            # Walk chronological history of this path from oldest to at_commit.
            rows = conn.execute(
                "SELECT * FROM timeline_commits WHERE seq <= "
                "(SELECT seq FROM timeline_commits WHERE commit_id = ?) ORDER BY seq ASC",
                (target_id,),
            ).fetchall()
            history: list[tuple[LearningCommit, list[str]]] = []
            prev_sha: str | None = None
            for row in rows:
                commit_obj = self._commit_from_row(row)
                tree = self._load_tree(conn, commit_obj.commit_id)
                sha = tree.get(norm_path)
                if sha != prev_sha:
                    prev_sha = sha
                    body = self._read_blob(conn, sha) or ""
                    history.append((commit_obj, body.splitlines()))

            if not history:
                return []

            # Replay line ownership forward using SequenceMatcher.
            owners: list[LearningCommit] = []
            prev_lines: list[str] = []
            for commit_obj, lines in history:
                matcher = difflib.SequenceMatcher(None, prev_lines, lines, autojunk=False)
                next_owners: list[LearningCommit] = []
                for tag, i1, i2, j1, j2 in matcher.get_opcodes():
                    if tag == "equal":
                        next_owners.extend(owners[i1:i2])
                    else:
                        next_owners.extend([commit_obj] * (j2 - j1))
                owners = next_owners
                prev_lines = lines

            return [
                BlameLine(
                    line_number=idx + 1,
                    text=line,
                    commit_id=owner.commit_id,
                    timestamp=owner.timestamp,
                    action=owner.action,
                    summary=owner.summary,
                    evidence_refs=list(owner.trailers.evidence_refs),
                )
                for idx, (line, owner) in enumerate(zip(current_lines, owners, strict=True))
            ]
        finally:
            conn.close()

    def revert(
        self,
        target_commit_id: str,
        *,
        reason: str = "",
        timestamp: float | None = None,
    ) -> LearningCommit | None:
        """Non-destructively revert ``target_commit_id`` by creating a new revert commit."""
        target = self.get_commit(target_commit_id)
        conn = self._connect()
        try:
            parent_tree = self._load_tree(conn, target.parent_id) if target.parent_id else {}
            restore_updates: dict[str, str | None] = {}
            for path in target.changed_paths:
                prev_sha = parent_tree.get(path)
                restore_updates[path] = self._read_blob(conn, prev_sha) if prev_sha else None
        finally:
            conn.close()

        summary = reason.strip() or f"Revert {target.commit_id}: {target.summary}"
        return self.commit(
            restore_updates,
            subject=target.subject,
            kp_id=target.kp_id,
            action="revert",
            summary=summary,
            trailers=CommitTrailers(
                channel="user_control",
                evidence_refs=[f"revert:{target.commit_id}", *target.trailers.evidence_refs],
                write_mode="safe-auto",
                override_directive="undo_last",
            ),
            timestamp=timestamp,
            reverts_commit_id=target.commit_id,
        )

    def fork_branch(
        self,
        name: str,
        parent_commit_id: str | None = None,
        anchor_step: int | str | None = None,
        concept: str = "",
        *,
        timestamp: float | None = None,
    ) -> BranchInfo:
        """Create a lightweight learning branch anchored to a commit and step."""
        from .branches import fork_branch_op

        return fork_branch_op(
            self,
            name,
            parent_commit_id=parent_commit_id,
            anchor_step=anchor_step,
            concept=concept,
            timestamp=timestamp,
        )

    def list_branches(self) -> list[BranchInfo]:
        """List all learning branches with HEAD commit, parent branch, anchor step, and concept."""
        from .branches import list_branches_op

        return list_branches_op(self)

    def merge_branch(
        self,
        source_branch: str,
        target_branch: str = "main",
        summary: str = "",
        summary_blob_sha256: str | None = None,
        *,
        timestamp: float | None = None,
    ) -> LearningCommit:
        """Append a provenance-tracked merge summary commit onto ``target_branch``."""
        from .branch_ops import merge_branch_op

        return merge_branch_op(
            self,
            source_branch,
            target_branch=target_branch,
            summary=summary,
            summary_blob_sha256=summary_blob_sha256,
            timestamp=timestamp,
        )

    def promote_branch(
        self,
        branch: str,
        target_main: str = "main",
        *,
        timestamp: float | None = None,
    ) -> PromoteBranchResult:
        """Promote ``branch`` to ``target_main`` while backing up previous main under ``backup/...``."""
        from .branch_ops import promote_branch_op

        return promote_branch_op(self, branch, target_main=target_main, timestamp=timestamp)
