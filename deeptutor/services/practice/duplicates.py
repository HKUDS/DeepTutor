"""Reversible duplicate review over the workspace question bank."""

from __future__ import annotations

import asyncio
from collections import defaultdict
import hashlib
import json
import math
import sqlite3
import time

from deeptutor.services.session.sqlite_store import QuestionBankQuery, SQLiteSessionStore

from .importing import question_identity
from .storage import _DUE_AT_SQL, PracticeStore, ReviewConflict

_Match = tuple[dict, sqlite3.Row]
_MAX_SIMILAR = 128


def _matches(
    conn: sqlite3.Connection,
    query: QuestionBankQuery,
    member: int | None = None,
    *,
    pair: tuple[int, int] | None = None,
    bounded: bool = False,
) -> list[_Match]:
    # Use the bank's predicates, without LIMIT/OFFSET. Recompute in the write
    # transaction so edits, new attempts and a changed keeper invalidate the preview.
    join, where, params = SQLiteSessionStore.question_bank_filters(query.normalized())
    if pair is not None:
        where += " AND n.id IN (?, ?)"
        params.extend(pair)
    elif member is not None:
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
        {join} {where} ORDER BY n.id LIMIT ?
        """,  # nosec B608 - only fixed filter clauses, all values bound
        [*params, _MAX_SIMILAR + 1 if bounded else -1],
    )
    matches = []
    for index, row in enumerate(rows):
        if bounded and index >= _MAX_SIMILAR:
            raise ValueError("Narrow the filter to 128 cards or fewer.")
        if not row["question"].strip() or not (row["correct_answer"] or "").strip():
            continue
        question = {
            "question": row["question"],
            "question_type": row["question_type"],
            "options": json.loads(row["options_json"] or "{}"),
            "correct_answer": row["correct_answer"],
        }
        matches.append((question, row))
    return matches


def _group(matches: list[_Match], *, similar: bool = False) -> dict:
    now = time.time()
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
    identity = (
        [question_identity(q) for q, _ in matches] if similar else question_identity(matches[0][0])
    )
    token = hashlib.sha256(json.dumps([identity, cards, revisions]).encode()).hexdigest()
    if similar:
        for card, (question, _) in zip(cards, matches, strict=True):
            card["question"] = question["question"]
    return {**matches[0][0], "token": token, "cards": cards}


def _groups(
    conn: sqlite3.Connection, query: QuestionBankQuery, member: int | None = None
) -> list[dict]:
    groups: dict[str, list[_Match]] = defaultdict(list)
    for match in _matches(conn, query, member):
        groups[question_identity(match[0])].append(match)
    return [_group(matches) for matches in groups.values() if len(matches) > 1]


def preview(store: PracticeStore, query: QuestionBankQuery) -> list[dict]:
    with store.connect() as conn:
        return _groups(conn, query)


def _bucket(question: dict) -> str:
    # A paraphrase must still have the same type, choices and answer key.
    return question_identity({**question, "question": ""})


def _candidates(store: PracticeStore, query: QuestionBankQuery) -> list[list[_Match]]:
    with store.connect() as conn:
        rows = _matches(conn, query, bounded=True)
    groups: dict[str, list[_Match]] = defaultdict(list)
    for match in rows:
        groups[_bucket(match[0])].append(match)
    return [group for group in groups.values() if len({q["question"] for q, _ in group}) > 1]


def _rank(groups: list[list[_Match]], vectors: dict[str, list[float]]) -> list[dict]:
    lengths = {len(vector) for vector in vectors.values()}
    if len(lengths) != 1 or 0 in lengths:
        raise ValueError("Invalid embedding dimensions.")
    units = {}
    for text, vector in vectors.items():
        length = math.hypot(*vector)
        if not math.isfinite(length) or length == 0:
            raise ValueError("Invalid embedding.")
        units[text] = [x / length for x in vector]
    pairs = []
    for matches in groups:
        for i, first in enumerate(matches):
            left = first[0]["question"]
            for second in matches[i + 1 :]:
                right = second[0]["question"]
                if left == right:
                    continue
                score = sum(x * y for x, y in zip(units[left], units[right], strict=True))
                if score >= 0.9:
                    pairs.append((score, first, second))
    # Never infer that similarity is transitive. Only show direct pairs.
    return [
        {**_group([a, b], similar=True), "similarity": min(score, 1.0)}
        for score, a, b in sorted(pairs, key=lambda p: -p[0])[:50]
    ]


async def similar_preview(store: PracticeStore, query: QuestionBankQuery) -> list[dict]:
    groups = await asyncio.to_thread(_candidates, store, query)
    texts = list(dict.fromkeys(q["question"] for group in groups for q, _ in group))
    if not texts:
        return []
    if sum(map(len, texts)) > 65536 or any(len(text) > 4096 for text in texts):
        raise ValueError("Too much question text. Narrow the filter.")
    # The embedding module is optional. Only an explicit preview sends question stems.
    try:
        from deeptutor.services.embedding.client import EmbeddingClient

        vectors = await EmbeddingClient().embed(texts)
        return await asyncio.to_thread(_rank, groups, dict(zip(texts, vectors, strict=True)))
    except Exception as exc:
        raise ValueError("Check the embedding model in Settings and retry.") from exc


def archive(
    store: PracticeStore,
    query: QuestionBankQuery,
    token: str,
    ids: set[int],
    keep_id: int | None = None,
) -> None:
    with store.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if not ids:
            raise ReviewConflict("Select at least one duplicate.")
        if keep_id is None:
            group = next((g for g in _groups(conn, query, min(ids)) if g["token"] == token), None)
        else:
            # Recheck both exact snapshots without calling a model under the write lock.
            pair = _matches(conn, query, pair=(min(ids), keep_id))
            group = (
                _group(pair, similar=True)
                if len(pair) == 2 and _bucket(pair[0][0]) == _bucket(pair[1][0])
                else None
            )
        if not group or group["token"] != token or not ids < {c["id"] for c in group["cards"]}:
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
