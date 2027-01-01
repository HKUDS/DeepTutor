from __future__ import annotations

import asyncio
from contextlib import closing
import json
import math
from pathlib import Path
import sqlite3
import threading
import time
from typing import Any

import pytest

from deeptutor.services.session import sqlite_store as sqlite_store_module
from deeptutor.services.session.event_preview import (
    MAX_TRACE_PREVIEW_EVENTS,
    compact_trace_preview,
)
from deeptutor.services.session.sqlite_store import SQLiteSessionStore
from deeptutor.services.workspace.session_transfer import transfer_sessions


def _assert_equal_with_nan(actual: Any, expected: Any) -> None:
    """Recursive equality check that treats float NaN values in the same slot as equal."""
    if isinstance(actual, float) and isinstance(expected, float):
        if math.isnan(actual) and math.isnan(expected):
            return
        assert actual == expected
        return
    assert type(actual) is type(expected), f"{type(actual)} != {type(expected)}"
    if isinstance(actual, dict):
        assert actual.keys() == expected.keys()
        for key in actual:
            _assert_equal_with_nan(actual[key], expected[key])
        return
    if isinstance(actual, list):
        assert len(actual) == len(expected)
        for left, right in zip(actual, expected, strict=True):
            _assert_equal_with_nan(left, right)
        return
    assert actual == expected


def _measure_vm_ticks(
    conn: sqlite3.Connection, sql: str, params: tuple[Any, ...]
) -> tuple[int, list[sqlite3.Row]]:
    ticks = 0

    def progress() -> int:
        nonlocal ticks
        ticks += 1
        return 0

    conn.set_progress_handler(progress, 100)
    try:
        rows = conn.execute(sql, params).fetchall()
    finally:
        conn.set_progress_handler(None, 0)
    return ticks, rows


def _reference_canonical_preview(
    conn: sqlite3.Connection, turn_id: str, session_id: str
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Independent baseline SQL implementation matching pre-optimization semantics."""
    stats = conn.execute(
        """
        SELECT COUNT(*) AS total, COALESCE(MAX(seq), 0) AS last_seq,
               MIN(timestamp) AS started_at, MAX(timestamp) AS ended_at
        FROM turn_events WHERE turn_id = ?
        """,
        (turn_id,),
    ).fetchone()
    cards = """
        json_extract(metadata_json, '$.ask_user') IS NOT NULL
        OR json_extract(metadata_json, '$.ask_user_resolved') IS NOT NULL
        OR json_extract(metadata_json, '$.tool_metadata.ask_user') IS NOT NULL
        OR json_extract(metadata_json, '$.mastery_question') IS NOT NULL
        OR json_extract(metadata_json, '$.tool_metadata.mastery_question') IS NOT NULL
        OR json_extract(metadata_json, '$.trace_kind') = 'user_input'
    """
    conditions = (
        f"type IN ('done', 'error', 'cancelled', 'result') OR {cards}",
        f"type IN ('done', 'error', 'cancelled', 'result', 'tool_call', 'tool_result') OR {cards}",
    )
    rows_by_seq: dict[int, sqlite3.Row] = {}
    for cond in conditions:
        rows = conn.execute(
            f"""
            SELECT turn_id, seq, type, source, stage, content, metadata_json, timestamp
            FROM turn_events
            WHERE turn_id = ? AND ({cond})
            ORDER BY seq DESC
            LIMIT ?
            """,
            (turn_id, MAX_TRACE_PREVIEW_EVENTS),
        ).fetchall()
        rows_by_seq.update({int(r["seq"]): r for r in rows})
    events = [
        {
            "type": rows_by_seq[seq]["type"],
            "source": rows_by_seq[seq]["source"] or "",
            "stage": rows_by_seq[seq]["stage"] or "",
            "content": rows_by_seq[seq]["content"] or "",
            "metadata": json.loads(rows_by_seq[seq]["metadata_json"])
            if rows_by_seq[seq]["metadata_json"]
            else {},
            "session_id": session_id,
            "turn_id": rows_by_seq[seq]["turn_id"],
            "seq": rows_by_seq[seq]["seq"],
            "timestamp": rows_by_seq[seq]["timestamp"],
        }
        for seq in sorted(rows_by_seq)
    ]
    preview, compacted = compact_trace_preview(events)
    total = int(stats["total"])
    meta: dict[str, Any] = {
        "turn_id": turn_id,
        "total": total,
        "last_seq": int(stats["last_seq"]),
        "truncated": compacted or total != len(preview),
    }
    if stats["started_at"] is not None and stats["ended_at"] is not None:
        start = float(stats["started_at"])
        end = float(stats["ended_at"])
        meta["started_at"] = start
        meta["ended_at"] = max(start, end)
    return preview, meta


def _create_legacy_baseline_db(db_path: Path) -> tuple[str, str, int]:
    """Create a genuine pre-PR schema DB (without the two new partial indexes)."""
    store = SQLiteSessionStore(db_path)
    session = asyncio.run(store.create_session("Legacy session"))
    turn = asyncio.run(store.begin_turn(session["id"], capability="chat"))
    assistant_id = asyncio.run(store.add_message(session["id"], "assistant", "legacy answer"))
    asyncio.run(
        store.append_turn_events(
            turn["id"],
            [
                {"type": "stage_start", "timestamp": 200.0, "metadata": {}},
                {"type": "content", "content": "tok", "timestamp": 150.0, "metadata": {}},
                {
                    "type": "tool_result",
                    "timestamp": 250.0,
                    "metadata": {
                        "tool_metadata": {
                            "ask_user": {"questions": [{"id": "q1", "prompt": "Topic?"}]}
                        },
                        "score": float("nan"),
                    },
                },
                {"type": "progress", "timestamp": 120.0, "metadata": {"ask_user_resolved": True}},
                {"type": "done", "timestamp": 300.0, "metadata": {"status": "completed"}},
            ],
        )
    )
    asyncio.run(store.link_turn_message(turn["id"], assistant_id))
    asyncio.run(store.transition_turn(turn["id"], "completed"))
    # Inject a genuinely malformed content row and drop the two new partial indexes
    # to mirror a genuine upstream/dev pre-upgrade database on disk.
    with closing(sqlite3.connect(db_path)) as conn, conn:
        conn.execute(
            """
            INSERT INTO turn_events (
                turn_id, seq, type, source, stage, content, metadata_json, timestamp, created_at
            ) VALUES (?, 99, 'content', 'chat', '', 'bad', '{malformed json', 180.0, 180.0)
            """,
            (turn["id"],),
        )
        conn.execute("DROP INDEX IF EXISTS idx_turn_events_trace_semantic")
        conn.execute("DROP INDEX IF EXISTS idx_turn_events_ask_user")
    return session["id"], turn["id"], assistant_id


@pytest.mark.parametrize("json5_mode", [True, False])
def test_partial_indexes_plan_and_vm_work_reduction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, json5_mode: bool
) -> None:
    if json5_mode and not sqlite_store_module._SQLITE_HAS_JSON5_VALID:
        pytest.skip("SQLite runtime does not support 2-arg json_valid(x, 2)")
    monkeypatch.setattr(sqlite_store_module, "_SQLITE_HAS_JSON5_VALID", json5_mode)

    db_path = tmp_path / "planner.db"
    store = SQLiteSessionStore(db_path)
    session = asyncio.run(store.create_session("Planner"))

    sparse_turn_id = ""
    with store._connect() as conn:
        rows: list[tuple[Any, ...]] = []
        for idx in range(20):
            tid = f"turn-sparse-{idx:03d}"
            conn.execute(
                """
                INSERT INTO turns (id, session_id, capability, status, created_at, updated_at)
                VALUES (?, ?, 'chat', 'completed', 1000.0, 1001.0)
                """,
                (tid, session["id"]),
            )
            if idx == 10:
                sparse_turn_id = tid
            rows.append(
                (tid, 1, "tool_call", "chat", "", "search", '{"tool":"web_search"}', 1000.0, 1000.0)
            )
            for seq in range(2, 799):
                rows.append(
                    (
                        tid,
                        seq,
                        "content",
                        "chat",
                        "",
                        "tok",
                        '{"trace_kind":"llm_output"}',
                        1000.1,
                        1000.1,
                    )
                )
            rows.append((tid, 799, "result", "chat", "", "", '{"summary":"ok"}', 1000.8, 1000.8))
            rows.append(
                (tid, 800, "done", "chat", "", "", '{"status":"completed"}', 1001.0, 1001.0)
            )

        # Skewed dense all-semantic turn (300 tool_call events)
        dense_tid = "turn-dense-001"
        conn.execute(
            """
            INSERT INTO turns (id, session_id, capability, status, created_at, updated_at)
            VALUES (?, ?, 'chat', 'completed', 2000.0, 2001.0)
            """,
            (dense_tid, session["id"]),
        )
        for seq in range(1, 301):
            rows.append(
                (
                    dense_tid,
                    seq,
                    "tool_call",
                    "chat",
                    "",
                    f"c{seq}",
                    "{}",
                    2000.0 + seq * 0.001,
                    2000.0,
                )
            )

        conn.executemany(
            """
            INSERT INTO turn_events (
                turn_id, seq, type, source, stage, content, metadata_json, timestamp, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )

    def _queries() -> dict[str, tuple[str, tuple[Any, ...]]]:
        if json5_mode:
            return {
                "semantic": (
                    "SELECT turn_id, seq, type, source, stage, content, metadata_json, timestamp "
                    f"FROM turn_events WHERE turn_id = ? AND ({sqlite_store_module._TURN_EVENT_SEMANTIC_INDEX_SQL}) "
                    f"AND ({sqlite_store_module._TURN_EVENT_SEMANTIC_RUNTIME_SQL}) ORDER BY seq DESC LIMIT 200",
                    (sparse_turn_id,),
                ),
                "critical": (
                    "SELECT turn_id, seq, type, source, stage, content, metadata_json, timestamp "
                    f"FROM turn_events WHERE turn_id = ? AND (({sqlite_store_module._TURN_EVENT_SEMANTIC_INDEX_SQL}) "
                    f"AND ({sqlite_store_module._TURN_EVENT_CRITICAL_INDEX_SQL})) "
                    f"AND ({sqlite_store_module._TURN_EVENT_CRITICAL_RUNTIME_SQL}) ORDER BY seq DESC LIMIT 200",
                    (sparse_turn_id,),
                ),
                "ask_user": (
                    "SELECT turn_id, seq, type, source, stage, content, metadata_json, timestamp "
                    f"FROM turn_events WHERE turn_id = ? AND ({sqlite_store_module._TURN_EVENT_ASK_USER_INDEX_SQL}) "
                    f"AND ({sqlite_store_module._TURN_EVENT_ASK_USER_RUNTIME_SQL}) ORDER BY seq DESC LIMIT 200",
                    (sparse_turn_id,),
                ),
            }
        return {
            "semantic": (
                "SELECT turn_id, seq, type, source, stage, content, metadata_json, timestamp, "
                "json_valid(metadata_json) AS _json_valid "
                f"FROM turn_events WHERE turn_id = ? AND ({sqlite_store_module._TURN_EVENT_SEMANTIC_INDEX_SQL}) "
                "ORDER BY seq DESC LIMIT 200",
                (sparse_turn_id,),
            ),
            "critical": (
                "SELECT turn_id, seq, type, source, stage, content, metadata_json, timestamp, "
                "json_valid(metadata_json) AS _json_valid "
                f"FROM turn_events WHERE turn_id = ? AND (({sqlite_store_module._TURN_EVENT_SEMANTIC_INDEX_SQL}) "
                f"AND ({sqlite_store_module._TURN_EVENT_CRITICAL_INDEX_SQL})) "
                "ORDER BY seq DESC LIMIT 200",
                (sparse_turn_id,),
            ),
            "ask_user": (
                "SELECT turn_id, seq, type, source, stage, content, metadata_json, timestamp, "
                "json_valid(metadata_json) AS _json_valid "
                f"FROM turn_events WHERE turn_id = ? AND ({sqlite_store_module._TURN_EVENT_ASK_USER_INDEX_SQL}) "
                "ORDER BY seq DESC LIMIT 200",
                (sparse_turn_id,),
            ),
        }

    with store._connect() as conn:
        for stage in ("pre-ANALYZE", "post-ANALYZE", "stale-ANALYZE"):
            if stage == "post-ANALYZE":
                conn.execute("ANALYZE")
            elif stage == "stale-ANALYZE":
                # Insert an oversized turn without re-running ANALYZE.
                conn.execute(
                    """
                    INSERT INTO turns (id, session_id, capability, status, created_at, updated_at)
                    VALUES ('turn-oversized', ?, 'chat', 'completed', 3000.0, 3001.0)
                    """,
                    (session["id"],),
                )
                conn.executemany(
                    """
                    INSERT INTO turn_events (
                        turn_id, seq, type, source, stage, content, metadata_json, timestamp, created_at
                    ) VALUES ('turn-oversized', ?, 'content', 'chat', '', 'tok', '{}', 3000.0, 3000.0)
                    """,
                    [(seq,) for seq in range(1, 5_001)],
                )

            queries = _queries()
            for name, (sql, params) in queries.items():
                plan = [row[3] for row in conn.execute("EXPLAIN QUERY PLAN " + sql, params)]
                expected_idx = (
                    "idx_turn_events_ask_user"
                    if name == "ask_user"
                    else "idx_turn_events_trace_semantic"
                )
                assert any(expected_idx in step for step in plan), f"{stage} {name}: {plan}"
                assert not any("SCAN turn_events" in step for step in plan), (
                    f"{stage} {name}: {plan}"
                )
                assert not any("TEMP B-TREE" in step for step in plan), f"{stage} {name}: {plan}"

        # Compare SQLite VM work on the sparse turn with vs without partial indexes.
        indexed_queries = _queries()
        sem_ticks_idx, sem_rows_idx = _measure_vm_ticks(conn, *indexed_queries["semantic"])
        ask_ticks_idx, ask_rows_idx = _measure_vm_ticks(conn, *indexed_queries["ask_user"])
        assert len(sem_rows_idx) == 3
        assert len(ask_rows_idx) == 0

        # Verify dense all-semantic turn remains bounded and exact.
        dense_preview, dense_meta = store._canonical_trace_preview_sync(
            conn, dense_tid, session["id"]
        )
        assert len(dense_preview) == MAX_TRACE_PREVIEW_EVENTS
        assert dense_meta["total"] == 300
        assert dense_meta["truncated"] is True

    # Copy DB and drop partial indexes to measure unindexed baseline VM work.
    unindexed_db = tmp_path / "unindexed.db"
    with closing(sqlite3.connect(db_path)) as src, closing(sqlite3.connect(unindexed_db)) as dst:
        src.backup(dst)
        dst.execute("DROP INDEX idx_turn_events_trace_semantic")
        dst.execute("DROP INDEX idx_turn_events_ask_user")
        dst.row_factory = sqlite3.Row
        base_sem_sql = (
            "SELECT turn_id, seq, type, source, stage, content, metadata_json, timestamp "
            "FROM turn_events WHERE turn_id = ? AND ("
            "type IN ('done', 'error', 'cancelled', 'result', 'tool_call', 'tool_result') "
            f"OR ({sqlite_store_module._TURN_EVENT_CARD_EXTRACT_SQL})) "
            "ORDER BY seq DESC LIMIT 200"
        )
        base_ask_sql = (
            "SELECT turn_id, seq, type, source, stage, content, metadata_json, timestamp "
            f"FROM turn_events WHERE turn_id = ? AND ({sqlite_store_module._TURN_EVENT_ASK_USER_EXTRACT_SQL}) "
            "ORDER BY seq DESC LIMIT 200"
        )
        sem_ticks_base, _ = _measure_vm_ticks(dst, base_sem_sql, (sparse_turn_id,))
        ask_ticks_base, _ = _measure_vm_ticks(dst, base_ask_sql, (sparse_turn_id,))

    assert sem_ticks_base > max(sem_ticks_idx, 1) * 10
    assert ask_ticks_base > max(ask_ticks_idx, 1) * 10


@pytest.mark.parametrize("json5_mode", [True, False])
def test_trace_preview_cards_short_circuit_and_boundaries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, json5_mode: bool
) -> None:
    if json5_mode and not sqlite_store_module._SQLITE_HAS_JSON5_VALID:
        pytest.skip("SQLite runtime does not support 2-arg json_valid(x, 2)")
    monkeypatch.setattr(sqlite_store_module, "_SQLITE_HAS_JSON5_VALID", json5_mode)

    store = SQLiteSessionStore(tmp_path / "cards.db")
    session = asyncio.run(store.create_session("Cards"))

    # Case A: 199 semantic events including all 6 card channels -> MUST short-circuit critical pass!
    turn_199 = asyncio.run(store.begin_turn(session["id"], capability="chat"))
    msg_199 = asyncio.run(store.add_message(session["id"], "assistant", "199 semantic"))
    card_events = [
        {
            "type": "progress",
            "metadata": {"ask_user": {"questions": [{"id": "a1", "prompt": "A1"}]}},
        },
        {"type": "progress", "metadata": {"ask_user_resolved": True, "reply_preview": "ok"}},
        {"type": "tool_result", "metadata": {"tool_metadata": {"ask_user": {"questions": []}}}},
        {"type": "progress", "metadata": {"mastery_question": {"question_id": "m1"}}},
        {
            "type": "tool_result",
            "metadata": {"tool_metadata": {"mastery_question": {"question_id": "m2"}}},
        },
        {"type": "progress", "metadata": {"trace_kind": "user_input"}, "content": "mid-turn note"},
    ]
    filler_193 = [{"type": "tool_call", "content": f"tc-{i}", "metadata": {}} for i in range(193)]
    noise_50 = [{"type": "content", "content": "delta", "metadata": {}} for _ in range(50)]
    asyncio.run(store.append_turn_events(turn_199["id"], [*card_events, *noise_50, *filler_193]))
    asyncio.run(store.link_turn_message(turn_199["id"], msg_199))
    asyncio.run(store.transition_turn(turn_199["id"], "completed"))

    # Case B: 200 semantic events (exact boundary -> triggers critical check safely).
    turn_200 = asyncio.run(store.begin_turn(session["id"], capability="chat"))
    msg_200 = asyncio.run(store.add_message(session["id"], "assistant", "200 semantic"))
    asyncio.run(
        store.append_turn_events(
            turn_200["id"],
            [{"type": "tool_call", "content": f"tc-{i}", "metadata": {}} for i in range(200)],
        )
    )
    asyncio.run(store.link_turn_message(turn_200["id"], msg_200))
    asyncio.run(store.transition_turn(turn_200["id"], "completed"))

    # Case C: 201 semantic events with early ask_user + mastery cards + large tool_result triggering byte budget.
    turn_201 = asyncio.run(store.begin_turn(session["id"], capability="chat"))
    msg_201 = asyncio.run(store.add_message(session["id"], "assistant", "201 semantic"))
    asyncio.run(
        store.append_turn_events(
            turn_201["id"],
            [
                card_events[0],
                card_events[4],
                *[{"type": "tool_call", "content": f"tc-{i}", "metadata": {}} for i in range(198)],
                {"type": "done", "metadata": {"status": "completed"}},
            ],
        )
    )
    asyncio.run(store.link_turn_message(turn_201["id"], msg_201))
    asyncio.run(store.transition_turn(turn_201["id"], "completed"))

    select_calls: list[str] = []
    orig_select = store._select_indexed_turn_events_sync

    def spy_select(conn, turn_id, **kwargs):
        select_calls.append(turn_id)
        return orig_select(conn, turn_id, **kwargs)

    conversions: list[str] = []
    orig_convert = store._turn_event_row_to_payload

    def spy_convert(row):
        conversions.append(str(row["turn_id"]))
        return orig_convert(row)

    monkeypatch.setattr(store, "_select_indexed_turn_events_sync", spy_select)
    monkeypatch.setattr(store, "_turn_event_row_to_payload", spy_convert)

    messages = asyncio.run(store.get_messages(session["id"]))

    # 199 semantic rows short-circuited (1 query); 200 and 201 ran both passes (2 queries each).
    assert select_calls.count(turn_199["id"]) == 1
    assert select_calls.count(turn_200["id"]) == 2
    assert select_calls.count(turn_201["id"]) == 2
    assert conversions.count(turn_199["id"]) == 199
    assert conversions.count(turn_200["id"]) == 200
    assert conversions.count(turn_201["id"]) <= 400

    # Compare every turn's preview + trace metadata bit-for-bit against independent baseline SQL.
    with store._connect() as conn:
        for msg, tid in zip(
            messages, (turn_199["id"], turn_200["id"], turn_201["id"]), strict=True
        ):
            ref_events, ref_trace = _reference_canonical_preview(conn, tid, session["id"])
            assert msg["events"] == ref_events
            assert msg["trace"] == ref_trace


@pytest.mark.parametrize("json5_mode", [True, False])
def test_json5_nan_infinity_duplicate_keys_falsy_and_malformed_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, json5_mode: bool
) -> None:
    if json5_mode and not sqlite_store_module._SQLITE_HAS_JSON5_VALID:
        pytest.skip("SQLite runtime does not support 2-arg json_valid(x, 2)")
    monkeypatch.setattr(sqlite_store_module, "_SQLITE_HAS_JSON5_VALID", json5_mode)

    store = SQLiteSessionStore(tmp_path / "json_edges.db")
    session = asyncio.run(store.create_session("JSON edges"))
    turn = asyncio.run(store.begin_turn(session["id"], capability="chat"))
    msg_id = asyncio.run(store.add_message(session["id"], "assistant", "answer"))
    asyncio.run(store.link_turn_message(turn["id"], msg_id))
    asyncio.run(store.transition_turn(turn["id"], "completed"))

    huge_int = "9" * 4500
    # Python 3.14's C _json decoder handles 10,000+ levels of nesting without
    # raising RecursionError (failing later in copy.deepcopy), so trigger
    # RecursionError deterministically via a JSON5 sentinel (json_valid() = 0
    # ensures the SQLite < 3.45 fallback path also exercises it).
    deep_json = '{"deep_sentinel":1,"nan":NaN}'
    orig_loads = sqlite_store_module.json.loads
    recursion_hits = 0

    def _loads_with_recursion_sentinel(s: Any, *args: Any, **kwargs: Any) -> Any:
        nonlocal recursion_hits
        if s == deep_json:
            recursion_hits += 1
            raise RecursionError("simulated deeply nested JSON")
        return orig_loads(s, *args, **kwargs)

    monkeypatch.setattr(sqlite_store_module.json, "loads", _loads_with_recursion_sentinel)

    # Insert raw metadata strings directly to exercise every edge case deterministically.
    raw_rows: list[tuple[int, str, str | None]] = [
        (1, "content", json.dumps({"ask_user": {"questions": [{"id": "q1", "prompt": "Real?"}]}})),
        (2, "content", '{"ask_user":NaN}'),
        (3, "content", '{"ask_user":{"questions":[{"id":"q2","prompt":"WithNaN"}]},"other":NaN}'),
        (4, "content", '{"ask_user":{"questions":[{"id":"q3","prompt":"Inf"}]},"other":Infinity}'),
        (
            5,
            "content",
            '{"ask_user":{"questions":[{"id":"q4","prompt":"NegInf"}]},"other":-Infinity}',
        ),
        (6, "content", '{"ask_user":1,"ask_user":null}'),
        (7, "content", '{"ask_user":null}'),
        (8, "content", ""),
        (9, "content", None),
        (10, "content", "[]"),
        (11, "content", "null"),
        (12, "content", "123"),
        (13, "content", "{malformed json"),
        (14, "done", "{malformed json"),
        (15, "content", f'{{"other":{huge_int},"nan":NaN}}'),
        (16, "done", f'{{"other":{huge_int},"nan":NaN}}'),
        (17, "content", deep_json),
        (18, "done", deep_json),
        # Falsy card values (SQL IS NOT NULL matches, Python truthiness in compact_trace_preview filters).
        (19, "content", '{"ask_user":false}'),
        (20, "content", '{"ask_user":0}'),
        (21, "content", '{"ask_user":""}'),
        (22, "content", '{"ask_user":{}}'),
        # Non-Python JSON5 unquoted key.
        (23, "content", "{ask_user:1}"),
    ]
    with store._connect() as conn:
        conn.executemany(
            """
            INSERT INTO turn_events (
                turn_id, seq, type, source, stage, content, metadata_json, timestamp, created_at
            ) VALUES (?, ?, ?, 'chat', '', '', ?, 1000.0, 1000.0)
            """,
            [(turn["id"], seq, typ, mj) for seq, typ, mj in raw_rows],
        )

    # 1) Raw SQL candidate membership layer (ask_user).
    with store._connect() as conn:
        raw_ask = store._select_indexed_turn_events_sync(
            conn,
            turn["id"],
            where_sql=sqlite_store_module._TURN_EVENT_ASK_USER_INDEX_SQL,
            runtime_sql=sqlite_store_module._TURN_EVENT_ASK_USER_RUNTIME_SQL,
            fallback_predicate=sqlite_store_module._matches_ask_user_fallback,
            limit=MAX_TRACE_PREVIEW_EVENTS,
        )
    raw_ask_seqs = sorted(int(r["seq"]) for r in raw_ask)
    expected_ask_seqs = [1, 3, 4, 5, 6, 19, 20, 21, 22]
    if json5_mode:
        expected_ask_seqs.append(23)
    assert raw_ask_seqs == expected_ask_seqs

    # 2) Context assembly layer (get_messages_for_context).
    ctx = asyncio.run(store.get_messages_for_context(session["id"]))
    assert [e["seq"] for e in ctx[0]["events"]] == expected_ask_seqs

    # 3) Compacted preview layer (get_messages): falsy values on content rows are
    # filtered by compact_trace_preview's Python truthiness, while real cards and
    # malformed/oversized done rows survive safely.
    msgs = asyncio.run(store.get_messages(session["id"]))
    preview_by_seq = {e["seq"]: e for e in msgs[0]["events"]}
    for seq in (1, 3, 4, 5, 14, 16, 18):
        assert seq in preview_by_seq
    for seq in (2, 7, 8, 9, 10, 11, 12, 13, 15, 17, 19, 20, 21, 22):
        assert seq not in preview_by_seq
    # Malformed / oversized / deeply nested done rows degrade metadata to {} safely.
    assert preview_by_seq[14]["metadata"] == {}
    assert preview_by_seq[16]["metadata"] == {}
    assert preview_by_seq[18]["metadata"] == {}
    assert recursion_hits >= (1 if json5_mode else 4)

    # 4) 201-row NaN displacement regression:
    # seq=1 real ask_user card followed by 200 content rows carrying {"ask_user":NaN}.
    turn_disp = asyncio.run(store.begin_turn(session["id"], capability="chat"))
    msg_disp = asyncio.run(store.add_message(session["id"], "assistant", "displacement"))
    asyncio.run(store.link_turn_message(turn_disp["id"], msg_disp))
    asyncio.run(store.transition_turn(turn_disp["id"], "completed"))
    with store._connect() as conn:
        conn.execute(
            """
            INSERT INTO turn_events (
                turn_id, seq, type, source, stage, content, metadata_json, timestamp, created_at
            ) VALUES (?, 1, 'tool_result', 'chat', '', '', '{"tool_metadata":{"ask_user":{"questions":[{"id":"q-survive","prompt":"Keep me"}]}}}', 1000.0, 1000.0)
            """,
            (turn_disp["id"],),
        )
        conn.executemany(
            """
            INSERT INTO turn_events (
                turn_id, seq, type, source, stage, content, metadata_json, timestamp, created_at
            ) VALUES (?, ?, 'content', 'chat', '', 'tok', '{"ask_user":NaN}', 1001.0, 1001.0)
            """,
            [(turn_disp["id"], seq) for seq in range(2, 202)],
        )

    ctx_disp = asyncio.run(store.get_messages_for_context(session["id"]))
    assert [e["seq"] for e in ctx_disp[-1]["events"]] == [1]
    msgs_disp = asyncio.run(store.get_messages(session["id"]))
    assert [e["seq"] for e in msgs_disp[-1]["events"]] == [1]


def test_fallback_keyset_pagination_enforces_exact_limit_cardinality(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Continuation pages must truncate at exact limit (200) even after skipping false positives."""
    monkeypatch.setattr(sqlite_store_module, "_SQLITE_HAS_JSON5_VALID", False)

    store = SQLiteSessionStore(tmp_path / "keyset.db")
    session = asyncio.run(store.create_session("Keyset"))
    turn = asyncio.run(store.begin_turn(session["id"], capability="chat"))
    msg_id = asyncio.run(store.add_message(session["id"], "assistant", "keyset"))
    asyncio.run(store.link_turn_message(turn["id"], msg_id))
    asyncio.run(store.transition_turn(turn["id"], "completed"))

    with store._connect() as conn:
        rows: list[tuple[Any, ...]] = []
        # 200 older matching ask_user events: seq 1..200
        for seq in range(1, 201):
            rows.append((turn["id"], seq, "progress", '{"ask_user_resolved":true}'))
        # 1 ELSE-1 false positive at seq=201 (non-card JSON5 NaN)
        rows.append((turn["id"], 201, "content", '{"other":NaN}'))
        # 199 newer matching ask_user events: seq 202..400
        for seq in range(202, 401):
            rows.append((turn["id"], seq, "progress", '{"ask_user_resolved":true}'))
        conn.executemany(
            """
            INSERT INTO turn_events (
                turn_id, seq, type, source, stage, content, metadata_json, timestamp, created_at
            ) VALUES (?, ?, ?, 'chat', '', '', ?, 1000.0, 1000.0)
            """,
            rows,
        )

    converted = 0
    orig_convert = store._turn_event_row_to_payload

    def count_convert(row):
        nonlocal converted
        converted += 1
        return orig_convert(row)

    monkeypatch.setattr(store, "_turn_event_row_to_payload", count_convert)

    ctx = asyncio.run(store.get_messages_for_context(session["id"]))
    expected_seqs = [200, *range(202, 401)]
    assert len(expected_seqs) == MAX_TRACE_PREVIEW_EVENTS
    assert [e["seq"] for e in ctx[0]["events"]] == expected_seqs
    assert converted == MAX_TRACE_PREVIEW_EVENTS

    # Also verify semantic preview respects exact 200 cardinality across continuation pages.
    converted = 0
    msgs = asyncio.run(store.get_messages(session["id"]))
    assert len(msgs[0]["events"]) == MAX_TRACE_PREVIEW_EVENTS
    assert [e["seq"] for e in msgs[0]["events"]] == expected_seqs
    assert converted == MAX_TRACE_PREVIEW_EVENTS


def test_get_message_trace_pagination_contract(tmp_path: Path) -> None:
    """Verify pagination boundaries for get_message_trace remain intact."""
    store = SQLiteSessionStore(tmp_path / "pagination.db")
    session = asyncio.run(store.create_session("Pagination"))

    # Unlinked assistant message
    unlinked_id = asyncio.run(store.add_message(session["id"], "assistant", "no turn"))
    unlinked = asyncio.run(store.get_message_trace(session["id"], unlinked_id))
    assert unlinked == {
        "session_id": session["id"],
        "message_id": unlinked_id,
        "turn_id": None,
        "events": [],
        "total": 0,
        "last_seq": 0,
        "next_seq": None,
        "complete": True,
    }

    # Zero-event linked turn
    t_empty = asyncio.run(store.begin_turn(session["id"], capability="chat"))
    m_empty = asyncio.run(store.add_message(session["id"], "assistant", "empty"))
    asyncio.run(store.link_turn_message(t_empty["id"], m_empty))
    asyncio.run(store.transition_turn(t_empty["id"], "completed"))
    empty_trace = asyncio.run(store.get_message_trace(session["id"], m_empty))
    assert empty_trace is not None
    assert empty_trace["total"] == 0
    assert empty_trace["last_seq"] == 0
    assert empty_trace["events"] == []
    assert empty_trace["complete"] is True
    assert empty_trace["next_seq"] is None

    # Turn with explicit sequence gaps: seq = 2, 5, 10
    t_gap = asyncio.run(store.begin_turn(session["id"], capability="chat"))
    m_gap = asyncio.run(store.add_message(session["id"], "assistant", "gap"))
    asyncio.run(
        store.append_turn_events(
            t_gap["id"],
            [
                {"seq": 2, "type": "content", "content": "a", "metadata": {}},
                {"seq": 5, "type": "content", "content": "b", "metadata": {}},
                {"seq": 10, "type": "done", "content": "", "metadata": {}},
            ],
        )
    )
    asyncio.run(store.link_turn_message(t_gap["id"], m_gap))
    asyncio.run(store.transition_turn(t_gap["id"], "completed"))

    p_zero = asyncio.run(store.get_message_trace(session["id"], m_gap, after_seq=0, limit=1))
    assert p_zero is not None and [e["seq"] for e in p_zero["events"]] == [2]
    assert p_zero["total"] == 3 and p_zero["last_seq"] == 10
    assert p_zero["next_seq"] == 2 and p_zero["complete"] is False

    p_gap = asyncio.run(store.get_message_trace(session["id"], m_gap, after_seq=3, limit=10))
    assert p_gap is not None and [e["seq"] for e in p_gap["events"]] == [5, 10]
    assert p_gap["complete"] is True and p_gap["next_seq"] is None

    p_neg = asyncio.run(store.get_message_trace(session["id"], m_gap, after_seq=-5, limit=5000))
    assert p_neg is not None and [e["seq"] for e in p_neg["events"]] == [2, 5, 10]
    assert p_neg["complete"] is True

    p_at_last = asyncio.run(store.get_message_trace(session["id"], m_gap, after_seq=10))
    assert p_at_last is not None and p_at_last["events"] == [] and p_at_last["complete"] is True

    p_past_last = asyncio.run(store.get_message_trace(session["id"], m_gap, after_seq=99))
    assert (
        p_past_last is not None and p_past_last["events"] == [] and p_past_last["complete"] is True
    )

    # Default limit (500) and upper clamp (1000) on a 1,100-event turn.
    t_big = asyncio.run(store.begin_turn(session["id"], capability="chat"))
    m_big = asyncio.run(store.add_message(session["id"], "assistant", "big"))
    asyncio.run(
        store.append_turn_events(
            t_big["id"],
            [{"type": "content", "content": "x", "metadata": {}} for _ in range(1_100)],
        )
    )
    asyncio.run(store.link_turn_message(t_big["id"], m_big))
    asyncio.run(store.transition_turn(t_big["id"], "completed"))

    p_default = asyncio.run(store.get_message_trace(session["id"], m_big))
    assert p_default is not None and len(p_default["events"]) == 500
    assert p_default["next_seq"] == 500 and p_default["complete"] is False

    p_clamped = asyncio.run(store.get_message_trace(session["id"], m_big, limit=5000))
    assert p_clamped is not None and len(p_clamped["events"]) == 1000
    assert p_clamped["next_seq"] == 1000 and p_clamped["complete"] is False


def test_legacy_baseline_migration_concurrency_restart_and_transfer(tmp_path: Path) -> None:
    """Verify legacy schema migration under concurrency, interrupted restart, and transfer."""
    db_path = tmp_path / "legacy.db"
    session_id, turn_id, _assistant_id = _create_legacy_baseline_db(db_path)

    # 1) Hold an active WAL read snapshot AND a brief BEGIN IMMEDIATE writer concurrently
    # while two initializers race to upgrade the legacy database.
    reader_conn = sqlite3.connect(db_path, timeout=30.0)
    reader_conn.execute("BEGIN")
    pre_count = reader_conn.execute("SELECT COUNT(*) FROM turn_events").fetchone()[0]
    assert pre_count == 6

    writer_locked = threading.Event()
    writer_release = threading.Event()

    def brief_writer() -> None:
        with closing(sqlite3.connect(db_path, timeout=30.0)) as wconn:
            wconn.execute("BEGIN IMMEDIATE")
            writer_locked.set()
            writer_release.wait(timeout=5.0)
            wconn.commit()

    writer_thread = threading.Thread(target=brief_writer)
    writer_thread.start()
    assert writer_locked.wait(timeout=5.0)

    errors: list[BaseException] = []

    def run_init() -> None:
        try:
            SQLiteSessionStore(db_path)
        except BaseException as exc:  # pragma: no cover - asserted empty
            errors.append(exc)

    init_threads = [threading.Thread(target=run_init) for _ in range(2)]
    for t in init_threads:
        t.start()
    time.sleep(0.15)
    writer_release.set()
    writer_thread.join(timeout=10.0)
    for t in init_threads:
        t.join(timeout=10.0)
    assert errors == []

    # Active WAL reader remained intact throughout migration.
    assert reader_conn.execute("SELECT COUNT(*) FROM turn_events").fetchone()[0] == pre_count
    reader_conn.commit()
    reader_conn.close()

    # 2) Simulate interrupted migration where only the first index exists, then reopen.
    with closing(sqlite3.connect(db_path)) as conn, conn:
        conn.execute("DROP INDEX idx_turn_events_ask_user")
    upgraded = SQLiteSessionStore(db_path)
    # Idempotent second open.
    upgraded = SQLiteSessionStore(db_path)

    with upgraded._connect() as conn:
        indexes = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='turn_events'"
            )
        }
    assert {"idx_turn_events_trace_semantic", "idx_turn_events_ask_user"}.issubset(indexes)

    # 3) Verify post-migration reads preserve NaN card, malformed row safety, and exact timestamps.
    msgs_src = asyncio.run(upgraded.get_messages(session_id))
    ctx_src = asyncio.run(upgraded.get_messages_for_context(session_id))
    assert msgs_src[0]["trace"]["total"] == 6
    assert msgs_src[0]["trace"]["started_at"] == 120.0
    assert msgs_src[0]["trace"]["ended_at"] == 300.0
    assert [e["type"] for e in ctx_src[0]["events"]] == ["tool_result", "progress"]

    # Post-migration append works cleanly on a new turn.
    t2 = asyncio.run(upgraded.begin_turn(session_id, capability="chat"))
    m2 = asyncio.run(upgraded.add_message(session_id, "assistant", "post-migration"))
    asyncio.run(
        upgraded.append_turn_events(
            t2["id"],
            [
                {"type": "content", "content": "ok", "timestamp": 500.0, "metadata": {}},
                {"type": "done", "timestamp": 450.0, "metadata": {"status": "completed"}},
            ],
        )
    )
    asyncio.run(upgraded.link_turn_message(t2["id"], m2))
    asyncio.run(upgraded.transition_turn(t2["id"], "completed"))

    msgs_before_transfer = asyncio.run(upgraded.get_messages(session_id))
    ctx_before_transfer = asyncio.run(upgraded.get_messages_for_context(session_id))

    # 4) Transfer completed session to a fresh destination DB and assert exact equivalence.
    dst_db = tmp_path / "dest.db"
    copied = transfer_sessions(db_path, dst_db, [session_id], workspace_id="ws-target")
    assert copied == 1

    dst_store = SQLiteSessionStore(dst_db)
    msgs_after_transfer = asyncio.run(dst_store.get_messages(session_id))
    ctx_after_transfer = asyncio.run(dst_store.get_messages_for_context(session_id))
    _assert_equal_with_nan(msgs_after_transfer, msgs_before_transfer)
    _assert_equal_with_nan(ctx_after_transfer, ctx_before_transfer)


def test_non_monotonic_timestamps_preserve_exact_bounds(tmp_path: Path) -> None:
    store = SQLiteSessionStore(tmp_path / "timestamps.db")
    session = asyncio.run(store.create_session("Timestamps"))
    turn = asyncio.run(store.begin_turn(session["id"], capability="chat"))
    msg_id = asyncio.run(store.add_message(session["id"], "assistant", "answer"))
    asyncio.run(
        store.append_turn_events(
            turn["id"],
            [
                {"type": "content", "content": "a", "timestamp": 100.0, "metadata": {}},
                {"type": "content", "content": "b", "timestamp": 200.0, "metadata": {}},
            ],
        )
    )
    asyncio.run(
        store.append_turn_events(
            turn["id"],
            [
                {"type": "content", "content": "c", "timestamp": 50.0, "metadata": {}},
                {"type": "content", "content": "d", "timestamp": 300.0, "metadata": {}},
                {"type": "done", "timestamp": 80.0, "metadata": {"status": "completed"}},
            ],
        )
    )
    asyncio.run(store.link_turn_message(turn["id"], msg_id))
    asyncio.run(store.transition_turn(turn["id"], "completed"))

    msgs = asyncio.run(store.get_messages(session["id"]))
    assert msgs[0]["trace"]["total"] == 5
    assert msgs[0]["trace"]["last_seq"] == 5
    assert msgs[0]["trace"]["started_at"] == 50.0
    assert msgs[0]["trace"]["ended_at"] == 300.0
