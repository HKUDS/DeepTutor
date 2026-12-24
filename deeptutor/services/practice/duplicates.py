"""Reversible, exact duplicate review over the workspace question bank."""

from __future__ import annotations

from collections import defaultdict
import hashlib
import json
import sqlite3
import time

from deeptutor.services.session.sqlite_store import QuestionBankQuery, SQLiteSessionStore

from .importing import question_identity
from .storage import _DUE_AT_SQL, PracticeStore, ReviewConflict


def _groups(
    conn: sqlite3.Connection, query: QuestionBankQuery, member: int | None = None
) -> list[dict]:
    # Use the bank's predicates, without LIMIT/OFFSET. Recompute in the write
    # transaction so edits, new attempts and a changed keeper invalidate the preview.
    join, where, params = SQLiteSessionStore.question_bank_filters(query.normalized())
    if member is not None:
        # Only the requested group needs revalidation while holding the write lock.
        where += " AND n.question = (SELECT question FROM notebook_entries WHERE id=?)"
        params.append(member)
    rows = conn.execute(
        f"""
        WITH grades AS (
            SELECT notebook_entry_id AS entry_id, COUNT(*) AS attempts,
                   SUM(result IN ('correct','incorrect','partial')) AS graded,
                   SUM(result='correct') AS correct
            FROM assessment_attempts GROUP BY notebook_entry_id
        ), reviews AS (
            SELECT entry_id, COUNT(json_extract(outcome_json, '$.correct')) AS graded,
                   SUM(json_extract(outcome_json, '$.correct') = 1) AS correct
            FROM practice_review_events GROUP BY entry_id
        )
        SELECT n.id, n.question, n.question_type, n.options_json, n.correct_answer,
               n.source, n.material_title, n.created_at, n.updated_at, n.bookmarked,
               n.result, n.is_correct, n.attempt_count, s.title AS session_title,
               g.attempts, g.graded, g.correct, v.graded AS review_graded,
               v.correct AS review_correct, r.review_count, r.version, {_DUE_AT_SQL} AS due_at
        FROM notebook_entries n LEFT JOIN sessions s ON s.id=n.session_id
        LEFT JOIN grades g ON g.entry_id=n.id
        LEFT JOIN reviews v ON v.entry_id=n.id
        LEFT JOIN practice_review_state r ON r.entry_id=n.id
        {join} {where} ORDER BY n.id
        """,  # nosec B608 - only fixed filter clauses, all values bound
        params,
    )
    now = time.time()
    groups: dict[str, list[tuple[dict, sqlite3.Row]]] = defaultdict(list)
    for row in rows:
        if not row["question"].strip() or not (row["correct_answer"] or "").strip():
            continue
        question = {
            "question": row["question"],
            "question_type": row["question_type"],
            "options": json.loads(row["options_json"] or "{}"),
            "correct_answer": row["correct_answer"],
        }
        groups[question_identity(question)].append((question, row))

    result = []
    for identity, matches in groups.items():
        if len(matches) < 2:
            continue
        cards = []
        for _, row in matches:
            # Legacy cards have only their latest grade. Do not infer a
            # historical success rate from the number of attempts.
            graded = row["graded"]
            correct = row["correct"]
            if graded is None:
                graded = int(row["result"] not in ("ungraded", "voided"))
                correct = int(graded and row["is_correct"])
            cards.append(
                {
                    "id": row["id"],
                    "source": row["source"],
                    "title": row["material_title"] or row["session_title"] or "",
                    "created_at": row["created_at"],
                    "bookmarked": bool(row["bookmarked"]),
                    "attempts": row["attempts"] or (row["attempt_count"] if graded else 0),
                    "graded": graded + (row["review_graded"] or 0),
                    "correct": correct + (row["review_correct"] or 0),
                    "reviews": row["review_count"] or 0,
                    "due_at": row["due_at"],
                    "due": row["due_at"] <= now,
                }
            )
        revisions = [(r["updated_at"], r["version"]) for _, r in matches]
        token = hashlib.sha256(json.dumps([identity, cards, revisions]).encode()).hexdigest()
        result.append({**matches[0][0], "token": token, "cards": cards})
    return result


def preview(store: PracticeStore, query: QuestionBankQuery) -> list[dict]:
    with store.connect() as conn:
        return _groups(conn, query)


def archive(store: PracticeStore, query: QuestionBankQuery, token: str, ids: set[int]) -> None:
    with store.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if not ids:
            raise ReviewConflict("Select at least one duplicate.")
        group = next((g for g in _groups(conn, query, min(ids)) if g["token"] == token), None)
        if not group or not ids < {c["id"] for c in group["cards"]}:
            raise ReviewConflict("Review the current duplicates and keep at least one card.")
        stamp = time.time()
        conn.executemany(
            "UPDATE notebook_entries SET duplicate_archived_at=? WHERE id=?",
            [(stamp, entry_id) for entry_id in ids],
        )


def archived(store: PracticeStore) -> list[dict]:
    with store.connect() as conn:
        return [
            dict(row)
            for row in conn.execute(
                """SELECT n.id, n.question, n.source, n.created_at, n.duplicate_archived_at,
                          COALESCE(NULLIF(n.material_title,''),s.title,'') AS title
                   FROM notebook_entries n LEFT JOIN sessions s ON s.id=n.session_id
                   WHERE n.duplicate_archived_at IS NOT NULL AND s.deleted_at IS NULL
                   ORDER BY n.duplicate_archived_at DESC, n.id"""
            )
        ]


def restore(store: PracticeStore, entry_id: int, stamp: float) -> None:
    with store.connect() as conn:
        changed = conn.execute(
            """UPDATE notebook_entries SET duplicate_archived_at=NULL
               WHERE id=? AND duplicate_archived_at=? AND NOT EXISTS
                  (SELECT 1 FROM sessions WHERE id=notebook_entries.session_id AND deleted_at IS NOT NULL)""",
            (entry_id, stamp),
        )
        if not changed.rowcount:
            raise ReviewConflict("This archive has changed. Refresh to review it again.")
