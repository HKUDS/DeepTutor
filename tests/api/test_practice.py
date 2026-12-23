"""Practice must preserve source evidence while imports/reviews are retry safe."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import io
import json
import sqlite3

from fastapi import FastAPI
from fastapi.testclient import TestClient
from openpyxl import Workbook
from openpyxl.chart import BarChart, Reference
import pytest

from deeptutor.api.routers import practice, question_notebook
from deeptutor.core.assessment import ASSESSMENT_SOURCES
from deeptutor.services.practice.importing import normalize_question, preview
from deeptutor.services.practice.scheduler import DAY, day_bounds, schedule
from deeptutor.services.practice.storage import PracticeStore, ReviewConflict
from deeptutor.services.session.sqlite_store import SQLiteSessionStore


@pytest.fixture
def bank(tmp_path, monkeypatch):
    store = SQLiteSessionStore(tmp_path / "practice.db")
    for module in (practice, question_notebook):
        monkeypatch.setattr(module, "get_sqlite_session_store", lambda: store)
    app = FastAPI()
    app.include_router(question_notebook.router, prefix="/bank")
    app.include_router(practice.router, prefix="/practice")
    with TestClient(app) as client:
        yield store, PracticeStore(store.db_path), client


def seed(store, **changes):
    async def run():
        await store.ensure_notebook_session("lesson", "Lesson")
        item = {
            "question_id": "q1",
            "question": "2 + 2?",
            "question_type": "single_choice",
            "options": {"A": "3", "B": "4"},
            "correct_answer": "B",
            "user_answer": "A",
            "is_correct": False,
            **changes,
        }
        await store.upsert_notebook_entries("lesson", [item])
        return await store.find_notebook_entry("lesson", item["question_id"])

    return asyncio.run(run())


@pytest.mark.parametrize("source", sorted(ASSESSMENT_SOURCES))
def test_every_producer_enrolls_mistakes_once(bank, source):
    store, repo, _ = bank
    entry = seed(store, source=source)
    first = repo.state(entry["id"])
    assert first["due_at"] == entry["created_at"] + DAY
    repo.review(entry["id"], "first_review", first["version"], "good", "B")
    reviewed = repo.state(entry["id"])
    seed(store, source=source)  # idempotent source re-save cannot reset the schedule
    assert repo.state(entry["id"]) == reviewed


def test_ungraded_imports_are_not_mistakes_and_review_preserves_original(bank):
    store, repo, client = bank
    entry = seed(store, result="ungraded")
    assert repo.overview("UTC")["mistakes"] == 0
    payload = {"request_id": "submission_00000001", "version": 0, "rating": "again", "answer": "A"}
    assert client.post(f"/practice/questions/{entry['id']}/review", json=payload).status_code == 200
    assert repo.overview("UTC")["mistakes"] == 1
    original = asyncio.run(store.get_notebook_entry(entry["id"]))
    for field in ("user_answer", "result", "is_correct", "correct_answer", "created_at"):
        assert original[field] == entry[field]
    assert client.get("/bank/entries?mistakes_only=true").json()["total"] == 1


def test_duplicate_review_and_two_tabs_cannot_advance_twice(bank):
    store, repo, _ = bank
    entry = seed(store)
    args = (entry["id"], "same_request", 0, "good", "B")
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _: repo.review(*args), range(2)))
    assert results[0] == results[1]
    assert repo.state(entry["id"])["review_count"] == 1
    with pytest.raises(ReviewConflict):
        repo.review(entry["id"], "other_request", 0, "easy", "B")
    with pytest.raises(ReviewConflict):
        repo.review(entry["id"], "same_request", 0, "again", "A")


def test_server_rejects_incorrect_answer_with_success_rating(bank):
    store, repo, client = bank
    entry = seed(store)
    response = client.post(
        f"/practice/questions/{entry['id']}/review",
        json={"request_id": "submission_00000001", "version": 0, "rating": "good", "answer": "A"},
    )
    assert response.status_code == 422
    assert repo.state(entry["id"])["review_count"] == 0


@pytest.mark.parametrize("kind", ["concept", "true_false"])
def test_true_false_checks_and_reviews_use_the_reference_answer(bank, kind):
    store, repo, client = bank
    entry = seed(store, question_type=kind, options={}, correct_answer="false", result="ungraded")
    endpoint = f"/practice/questions/{entry['id']}"
    assert client.post(endpoint + "/check", json={"answer": "错误"}).json() == {"correct": True}
    assert client.post(endpoint + "/check", json={"answer": "true"}).json() == {"correct": False}
    rejected = client.post(
        endpoint + "/review",
        json={
            "request_id": "wrong_true_false",
            "version": 0,
            "rating": "good",
            "answer": "true",
        },
    )
    assert rejected.status_code == 422
    assert repo.state(entry["id"])["review_count"] == 0
    payload = {"request_id": "right_true_false", "version": 0, "rating": "good", "answer": "false"}
    saved = client.post(endpoint + "/review", json=payload)
    assert saved.status_code == 200 and saved.json()["correct"] is True
    assert client.post(endpoint + "/review", json=payload).json() == saved.json()
    assert repo.state(entry["id"])["review_count"] == 1
    original = asyncio.run(store.get_notebook_entry(entry["id"]))
    for field in ("user_answer", "result", "is_correct", "correct_answer"):
        assert original[field] == entry[field]


def test_source_key_change_invalidates_open_question(bank):
    store, repo, _ = bank
    entry = seed(store)
    seed(store, correct_answer="A")
    with pytest.raises(ReviewConflict):
        repo.review(entry["id"], "stale", 0, "good", "A")


def test_timezone_due_order_and_resolved_entries(bank):
    store, repo, client = bank
    old = seed(store)
    new = seed(store, question_id="q2")
    with repo.connect() as conn:
        conn.execute("UPDATE practice_review_state SET due_at=100 WHERE entry_id=?", (old["id"],))
        conn.execute("UPDATE practice_review_state SET due_at=200 WHERE entry_id=?", (new["id"],))
    assert repo.queue("Asia/Shanghai", now=DAY) == [old["id"], new["id"]]
    asyncio.run(store.update_notebook_entry(old["id"], {"resolved": True}))
    assert repo.queue("UTC", now=DAY) == [new["id"]]
    assert repo.overview("UTC", now=DAY)["mistakes"] == 2
    with repo.connect() as conn:
        conn.execute("UPDATE sessions SET deleted_at=1 WHERE id='lesson'")
    assert repo.overview("UTC", now=DAY)["total"] == 0
    assert repo.queue("UTC", now=DAY) == []
    assert client.get(f"/practice/questions/{old['id']}").status_code == 404
    assert (
        client.post(f"/practice/questions/{old['id']}/check", json={"answer": "B"}).status_code
        == 404
    )


def test_first_mistake_timestamp_follows_first_failed_practice(bank):
    store, repo, _ = bank
    entry = seed(store, result="ungraded")
    repo.review(entry["id"], "correct_first", 0, "good", "B", now=100)
    repo.review(entry["id"], "wrong_later", 1, "again", "A", now=200)
    assert repo.state(entry["id"])["first_wrong_at"] == 200


def test_source_mistake_after_success_uses_the_actual_wrong_date(bank):
    store, repo, _ = bank
    entry = seed(store, result="ungraded")
    repo.review(entry["id"], "initial-success", 0, "good", "B", now=100)
    with repo.connect() as conn:
        conn.execute(
            "UPDATE notebook_entries SET result='incorrect', is_correct=0, updated_at=200 WHERE id=?",
            (entry["id"],),
        )
    assert repo.state(entry["id"])["first_wrong_at"] == 200


def test_oversized_spreadsheet_dimensions_and_csv_cells_are_rejected(bank):
    _, _, client = bank
    book = Workbook()
    book.active.cell(row=1, column=1000, value="question")
    output = io.BytesIO()
    book.save(output)
    book.close()
    for name, data in [
        ("wide.xlsx", output.getvalue()),
        ("large.csv", b"question,answer\n" + b"a" * 200000 + b",yes\n"),
    ]:
        response = client.post("/practice/import/preview", files={"file": (name, data)})
        assert response.status_code == 422


def test_import_preview_commit_retries_dedup_tags_and_no_source_overwrite(bank):
    store, repo, client = bank
    data = "题目,题型,A,B,答案,标签\n2+2=?,单选题,3,4,B,数学\n".encode()
    result = client.post(
        "/practice/import/preview", files={"file": ("questions.csv", data)}, data={"target": "bank"}
    ).json()
    assert result["valid"] == 1 and result["token"]
    assert repo.overview("UTC")["total"] == 0  # preview does not alter the bank
    commit = client.post("/practice/import/commit", json={"token": result["token"]})
    assert commit.json() == {"created": 1, "duplicates": 0, "total": 1}
    assert (
        client.post("/practice/import/commit", json={"token": result["token"]}).json()
        == commit.json()
    )
    questions = [
        normalize_question({"question": "2+2=?", "A": "3", "B": "4", "answer": "B", "tags": "复习"})
    ]
    again = repo.commit_import(repo.stage_import("again.json", "mistakes", questions))
    assert again["duplicates"] == 1
    listing = asyncio.run(store.list_notebook_entries())
    assert listing["total"] == 1
    entry = listing["items"][0]
    assert entry["result"] == "ungraded"
    assert {category["name"] for category in entry["categories"]} == {"数学", "复习"}
    assert repo.overview("UTC")["mistakes"] == 1


def test_invalid_row_blocks_entire_import_and_reports_line(bank):
    _, repo, client = bank
    result = client.post(
        "/practice/import/preview",
        files={"file": ("file.csv", b"question,answer\ngood,yes\nbad,\n")},
    ).json()
    assert result["token"] is None
    assert result["errors"][0]["row"] == 3
    assert result["valid"] == 1
    assert repo.overview("UTC")["total"] == 0


def test_template_round_trips_and_formulas_are_rejected(bank):
    _, _, client = bank
    for format in ("csv", "xlsx"):
        data = client.get(f"/practice/import/template?format={format}").content
        assert len(preview(data, f"template.{format}")["questions"]) == 4
    book = Workbook()
    book.active.append(["question", "answer"])
    book.active.append(["=1+1", "2"])
    file = io.BytesIO()
    book.save(file)
    with pytest.raises(ValueError, match="formulas"):
        preview(file.getvalue(), "formulas.xlsx")


def test_xlsx_import_skips_active_chartsheet_and_rejects_chart_only(bank):
    _, _, client = bank

    def _workbook_with_active_chartsheet(chart_index: int | None) -> bytes:
        book = Workbook()
        ws = book.active
        ws.title = "Questions"
        ws.append(["question", "correct_answer"])
        ws.append(["2 + 2 = ?", "4"])
        chart = BarChart()
        chart.add_data(Reference(ws, min_col=2, min_row=2, max_row=2))
        chartsheet = book.create_chartsheet(title="Chart", index=chart_index)
        chartsheet.add_chart(chart)
        book.active = chartsheet
        buf = io.BytesIO()
        book.save(buf)
        book.close()
        return buf.getvalue()

    for chart_index in (0, None):
        data = _workbook_with_active_chartsheet(chart_index)
        parsed = preview(data, "with_chart.xlsx")
        assert len(parsed["questions"]) == 1
        assert parsed["questions"][0]["question"] == "2 + 2 = ?"
        response = client.post(
            "/practice/import/preview",
            files={"file": ("with_chart.xlsx", data)},
        )
        assert response.status_code == 200
        assert response.json()["valid"] == 1

    # Chart-only workbook has no ordinary worksheet and should return 422, not 500.
    chart_only = Workbook()
    ws = chart_only.active
    ws.append([1])
    chart = BarChart()
    chart.add_data(Reference(ws, min_col=1, min_row=1, max_row=1))
    chartsheet = chart_only.create_chartsheet(title="Chart")
    chartsheet.add_chart(chart)
    chart_only.remove(ws)
    chart_only.active = chartsheet
    buf = io.BytesIO()
    chart_only.save(buf)
    chart_only.close()
    with pytest.raises(ValueError, match="no active worksheet"):
        preview(buf.getvalue(), "chart_only.xlsx")
    rejected = client.post(
        "/practice/import/preview",
        files={"file": ("chart_only.xlsx", buf.getvalue())},
    )
    assert rejected.status_code == 422

    # When an ordinary non-first worksheet is active, keep reading that active worksheet.
    multi = Workbook()
    multi.active.title = "Ignore"
    multi.active.append(["question", "correct_answer"])
    multi.active.append(["First sheet?", "No"])
    second = multi.create_sheet("Target")
    second.append(["question", "correct_answer"])
    second.append(["Active sheet?", "Yes"])
    multi.active = second
    buf = io.BytesIO()
    multi.save(buf)
    multi.close()
    parsed_multi = preview(buf.getvalue(), "multi.xlsx")
    assert parsed_multi["questions"][0]["question"] == "Active sheet?"


def test_multi_select_text_and_json_validation():
    row = normalize_question(
        {"题干": "Primes?", "题型": "多选题", "options": ["2", "3", "4"], "答案": "AB"}
    )
    assert row["correct_answer"] == "A,B"
    assert preview(json.dumps([row]).encode(), "q.json")["questions"][0]["question"] == "Primes?"
    with pytest.raises(ValueError, match="500"):
        preview(json.dumps([row] * 501).encode(), "many.json")


def test_additive_migration_is_idempotent(bank):
    store, repo, _ = bank
    entry = seed(store)
    with repo.connect() as conn:
        for trigger in (
            "practice_capture_insert",
            "practice_capture_update",
            "practice_invalidate_question",
        ):
            conn.execute(f"DROP TRIGGER {trigger}")
        conn.execute("DROP TABLE practice_review_state")
    upgraded = SQLiteSessionStore(store.db_path)
    state = repo.state(entry["id"])
    assert state["first_wrong_at"] == entry["created_at"]
    restored = asyncio.run(upgraded.get_notebook_entry(entry["id"]))
    assert {k: v for k, v in restored.items() if k not in {"practice", "categories"}} == entry
    SQLiteSessionStore(store.db_path)
    assert repo.state(entry["id"]) == state
    asyncio.run(upgraded.delete_notebook_entry(entry["id"]))
    with repo.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM practice_review_state").fetchone()[0] == 0


def test_import_transaction_rolls_back(bank):
    _, repo, _ = bank
    token = repo.stage_import(
        "q.json", "bank", [normalize_question({"question": "Q", "answer": "A"})]
    )
    with repo.connect() as conn:
        conn.execute(
            "CREATE TRIGGER reject_import BEFORE INSERT ON notebook_entries BEGIN SELECT RAISE(ABORT, 'unavailable'); END"
        )
    with pytest.raises(sqlite3.IntegrityError):
        repo.commit_import(token)
    assert repo.overview("UTC")["total"] == 0
    with repo.connect() as conn:
        conn.execute("DROP TRIGGER reject_import")
    assert repo.commit_import(token)["created"] == 1


def test_daily_scheduler_and_dst():
    now = datetime(2026, 3, 8, 12, tzinfo=timezone.utc).timestamp()
    start, end = day_bounds("America/New_York", now)
    assert end - start == 23 * 3600
    with pytest.raises(ValueError):
        day_bounds("not/a-zone", now)
    good = schedule({}, "good", now)
    better = schedule(good, "good", good["due_at"])
    again = schedule(better, "again", better["due_at"])
    assert good["interval_days"] < better["interval_days"]
    assert 0 < again["interval_days"] < 1
    assert again["lapses"] == 1 and again["review_count"] == 3
    assert schedule({}, "easy", now)["due_at"] > good["due_at"]
    hard = schedule(better, "hard", now)
    assert (
        schedule(hard, "good", now)["interval_days"] >= schedule(hard, "hard", now)["interval_days"]
    )


def test_csv_quoting_follows_the_standard_past_the_sniffed_sample():
    filler = "".join(f"Plain question number {n},A\n" for n in range(300))
    late_escape = "question,answer\n" + filler + '"He said ""hi"", then left. Who?",B\n'
    apostrophes = (
        "question,answer,explanation\n"
        "What does 'pass' do?,No-op,'pass' does nothing\n"
        "Which keyword skips?,'continue',\"Use 'continue', not 'break'\"\n"
    )
    semicolons = 'question;answer\n"Say ""a; b""";yes\nSecond;no\n'

    late = preview(late_escape.encode(), "late.csv")
    quoted = preview(apostrophes.encode(), "quotes.csv")
    european = preview(semicolons.encode(), "eu.csv")

    assert not late["errors"] and len(late["questions"]) == 301
    assert late["questions"][-1]["question"] == 'He said "hi", then left. Who?'
    assert late["questions"][-1]["correct_answer"] == "B"
    assert not quoted["errors"]
    assert [q["explanation"] for q in quoted["questions"]] == [
        "'pass' does nothing",
        "Use 'continue', not 'break'",
    ]
    assert quoted["questions"][1]["correct_answer"] == "'continue'"
    assert [q["question"] for q in european["questions"]] == ['Say "a; b"', "Second"]


def test_malformed_files_are_validation_errors(bank):
    _, _, client = bank
    for filename, data in [
        ("broken.xlsx", b"not a workbook"),
        ("broken.json", b"{"),
        ("old.xls", b"old format"),
    ]:
        response = client.post("/practice/import/preview", files={"file": (filename, data)})
        assert response.status_code == 422


def test_import_receipts_and_questions_are_isolated_between_stores(bank, tmp_path):
    _, repo, _ = bank
    token = repo.stage_import(
        "q.json", "bank", [normalize_question({"question": "Q", "answer": "A"})]
    )
    other = SQLiteSessionStore(tmp_path / "other-user.db")
    other_repo = PracticeStore(other.db_path)
    with pytest.raises(LookupError):
        other_repo.commit_import(token)
    repo.commit_import(token)
    assert other_repo.overview("UTC")["total"] == 0
    with pytest.raises(LookupError):
        other_repo.review(1, "other-user-attempt", 0, "again", "")


def test_imports_keep_file_provenance_without_creating_sessions(bank):
    store, repo, client = bank
    question = normalize_question({"question": "Q", "answer": "A"})
    repo.commit_import(repo.stage_import("lesson.csv", "mistakes", [question]))
    listing = asyncio.run(store.list_notebook_entries())
    assert listing["total"] == 1
    item = listing["items"][0]
    assert item["session_id"] == ""
    assert item["origin_type"] == "external_import"
    assert item["origin_ref"] == "practice-import"
    assert item["material_id"].startswith("import:")
    assert repo.overview("UTC")["mistakes"] == 1
    assert asyncio.run(store.list_sessions()) == []
    assert client.get("/bank/entries").json()["total"] == 1
    assert client.get("/practice/summary").json()["mistakes"] == 1


def test_navigation_names_the_imported_file_of_each_sessionless_question(bank):
    """Imports have no session, so navigation groups them by the file they came from."""
    store, repo, _ = bank
    files = {
        "unit-4.xlsx": ["Q1", "Q2", "Q3"],
        "unit-5.csv": ["Q4", "Q5"],
    }
    for filename, texts in files.items():
        questions = [normalize_question({"question": text, "answer": "A"}) for text in texts]
        repo.commit_import(repo.stage_import(filename, "bank", questions))
    rows = asyncio.run(store.list_notebook_navigation())
    assert len(rows) == 5
    sets: dict[str, set[str]] = {}
    for row in rows:
        assert row["session_id"] is None
        assert row["origin_type"] == "external_import"
        assert row["material_id"].startswith("import:")
        sets.setdefault(row["material_title"], set()).add(row["material_id"])
    # Each file is one set, and the two files are different sets.
    assert {title: len(ids) for title, ids in sets.items()} == {"unit-4.xlsx": 1, "unit-5.csv": 1}
    assert sets["unit-4.xlsx"] != sets["unit-5.csv"]


def test_analytics_separates_creation_first_mistake_and_repeat_reviews(bank):
    store, repo, client = bank
    now = datetime(2026, 9, 19, 12, tzinfo=timezone.utc).timestamp()
    entry = seed(store, source="mastery_path", result="ungraded")
    with repo.connect() as conn:
        conn.execute(
            "UPDATE notebook_entries SET created_at=? WHERE id=?", (now - 3 * DAY, entry["id"])
        )
    repo.review(entry["id"], "first-wrong", 0, "again", "A", now=now - DAY)
    repo.review(entry["id"], "second-wrong", 1, "again", "A", now=now)
    repo.review(entry["id"], "second-wrong", 1, "again", "A", now=now)
    report = repo.analytics("Asia/Shanghai", 7, now=now)
    assert report["totals"] == {"questions": 1, "mistakes": 1, "reviews": 2}
    assert len(report["daily"]) == 7
    assert report["daily"][-4] == {
        "date": "2026-09-16",
        "questions": 1,
        "mistakes": 0,
        "reviews": 0,
    }
    assert report["daily"][-2]["mistakes"] == 1
    assert report["daily"][-1]["mistakes"] == 0
    assert report["sources"] == [{"source": "mastery_path", **report["totals"]}]
    asyncio.run(store.update_notebook_entry(entry["id"], {"resolved": True}))
    assert repo.analytics("Asia/Shanghai", 7, now=now)["totals"] == report["totals"]
    assert client.get("/practice/analytics?days=8").status_code == 422
    assert client.get("/practice/analytics?timezone=not-a-zone").status_code == 422


def test_analytics_local_midnight_dst_zero_days_and_deleted_sources(bank):
    store, repo, _ = bank
    now = datetime(2026, 3, 10, 12, tzinfo=timezone.utc).timestamp()
    # These straddle local midnight during the daylight-saving transition.
    entries = [seed(store, question_id=f"dst-{i}", source="book") for i in range(2)]
    timestamps = [
        datetime(2026, 3, 8, 4, 59, tzinfo=timezone.utc).timestamp(),
        datetime(2026, 3, 8, 5, 1, tzinfo=timezone.utc).timestamp(),
    ]
    with repo.connect() as conn:
        for entry, ts in zip(entries, timestamps, strict=True):
            conn.execute("UPDATE notebook_entries SET created_at=? WHERE id=?", (ts, entry["id"]))
            conn.execute(
                "UPDATE practice_review_state SET first_wrong_at=? WHERE entry_id=?",
                (ts, entry["id"]),
            )
    data = repo.analytics("America/New_York", 7, now=now)
    by_day = {row["date"]: row for row in data["daily"]}
    assert by_day["2026-03-07"]["questions"] == by_day["2026-03-08"]["questions"] == 1
    assert by_day["2026-03-09"]["questions"] == 0
    with repo.connect() as conn:
        conn.execute("UPDATE sessions SET deleted_at=? WHERE id='lesson'", (now,))
    assert repo.analytics("America/New_York", 7, now=now)["sources"] == []


_JUDGED = {
    "result": "correct",
    "final": True,
    "is_correct": True,
    "confidence": 0.95,
    "steps": [{"label": "Total", "ok": True, "comment": "120 is right."}],
    "awarded_points": 4,
    "max_points": 4,
}


def _open_question(**changes):
    return {
        "question_type": "short_answer",
        "options": {},
        "correct_answer": "120",
        "user_answer": "",
        **changes,
    }


def test_ungraded_photo_answer_waits_for_the_judge(bank):
    store, repo, client = bank
    entry = seed(store, **_open_question(result="ungraded"))
    assert repo.overview("UTC")["mistakes"] == 0

    patch = {
        "is_correct": False,
        "result": "incorrect",
        "ai_verdict": {**_JUDGED, "result": "incorrect"},
    }
    assert client.patch(f"/bank/entries/{entry['id']}", json=patch).status_code == 200

    assert repo.overview("UTC")["mistakes"] == 1
    stored = client.get(f"/bank/entries/{entry['id']}").json()
    assert stored["result"] == "incorrect"
    assert stored["ai_verdict"]["result"] == "incorrect"


def test_judged_correct_answer_is_not_a_mistake(bank):
    store, repo, client = bank
    entry = seed(store, **_open_question(user_answer="x = 120"))
    assert repo.overview("UTC")["mistakes"] == 1  # provisional exact-match miss

    patch = {"is_correct": True, "result": "correct", "resolved": True, "ai_verdict": _JUDGED}
    assert client.patch(f"/bank/entries/{entry['id']}", json=patch).status_code == 200

    assert repo.overview("UTC")["mistakes"] == 0
    assert client.get("/bank/entries?mistakes_only=true").json()["total"] == 0
    stored = client.get(f"/bank/entries/{entry['id']}").json()
    assert stored["is_correct"] is True
    assert stored["result"] == "correct"
    assert stored["ai_verdict"] == _JUDGED


def test_partial_verdict_stays_reviewable_but_not_plain_incorrect(bank):
    store, repo, client = bank
    entry = seed(store, **_open_question(result="ungraded"))
    patch = {
        "is_correct": False,
        "result": "partial",
        "ai_verdict": {**_JUDGED, "result": "partial"},
    }
    client.patch(f"/bank/entries/{entry['id']}", json=patch)

    assert repo.overview("UTC")["mistakes"] == 1
    assert client.get(f"/bank/entries/{entry['id']}").json()["result"] == "partial"


def test_judge_cannot_erase_a_mistake_that_was_already_practised(bank):
    store, repo, client = bank
    entry = seed(store)
    repo.review(entry["id"], "review_once", repo.state(entry["id"])["version"], "again", "A")

    patch = {"is_correct": True, "result": "correct", "ai_verdict": _JUDGED}
    client.patch(f"/bank/entries/{entry['id']}", json=patch)

    assert repo.overview("UTC")["mistakes"] == 1


def test_plain_correctness_patch_does_not_release_mistakes(bank):
    store, repo, client = bank
    entry = seed(store)
    client.patch(f"/bank/entries/{entry['id']}", json={"is_correct": True, "result": "correct"})
    assert repo.overview("UTC")["mistakes"] == 1


def test_entry_patch_rejects_unknown_results(bank):
    store, _, client = bank
    entry = seed(store)
    response = client.patch(f"/bank/entries/{entry['id']}", json={"result": "voided-ish"})
    assert response.status_code == 422


def test_a_new_submission_drops_the_previous_verdict_without_erasing_mistakes(bank):
    store, repo, client = bank
    entry = seed(store, **_open_question(user_answer="x = 7"))
    wrong = {
        "is_correct": False,
        "result": "incorrect",
        "ai_verdict": {**_JUDGED, "result": "incorrect"},
    }
    client.patch(f"/bank/entries/{entry['id']}", json=wrong)

    # Re-recording results for the same answer keeps the verdict.
    seed(store, **_open_question(user_answer="x = 7"), result="incorrect")
    assert client.get(f"/bank/entries/{entry['id']}").json()["ai_verdict"]["result"] == "incorrect"

    # A retry with a new answer clears it, and does not wipe the first mistake.
    seed(store, **_open_question(user_answer="120"), is_correct=True, user_answer_images=[])
    stored = client.get(f"/bank/entries/{entry['id']}").json()
    assert stored["ai_verdict"] is None
    assert repo.overview("UTC")["mistakes"] == 1


def test_rejudging_a_correct_answer_keeps_result_and_resolution_consistent(bank):
    store, repo, client = bank
    entry = seed(store, **_open_question(result="ungraded"))
    client.patch(
        f"/bank/entries/{entry['id']}",
        json={"is_correct": True, "result": "correct", "ai_verdict": _JUDGED},
    )
    assert client.get(f"/bank/entries/{entry['id']}").json()["resolved"] is True

    # An older client re-judges and only sends is_correct=False.
    client.patch(
        f"/bank/entries/{entry['id']}",
        json={"is_correct": False, "ai_verdict": {**_JUDGED, "result": "incorrect"}},
    )
    stored = client.get(f"/bank/entries/{entry['id']}").json()
    assert (stored["is_correct"], stored["result"], stored["resolved"]) == (
        False,
        "incorrect",
        False,
    )
    assert repo.overview("UTC")["mistakes"] == 1


def test_ungraded_rejudge_keeps_manual_resolution(bank):
    store, _, client = bank
    entry = seed(store, **_open_question(result="ungraded"))
    client.patch(f"/bank/entries/{entry['id']}", json={"resolved": True})
    unsure = {"result": "ungraded", "final": False}
    response = client.patch(
        f"/bank/entries/{entry['id']}",
        json={"is_correct": False, "result": "ungraded", "ai_verdict": unsure},
    )
    assert response.status_code == 200
    assert client.get(f"/bank/entries/{entry['id']}").json()["resolved"] is True


def test_stale_quiz_results_cannot_turn_a_judged_answer_back_into_a_mistake(bank):
    store, repo, client = bank
    # Submit: exact matching misses the typed answer, so it is a mistake for now.
    entry = seed(store, **_open_question(user_answer="x = 120"), user_answer_images=[])
    assert repo.overview("UTC")["mistakes"] == 1
    patch = {"is_correct": True, "result": "correct", "ai_verdict": _JUDGED}
    client.patch(f"/bank/entries/{entry['id']}", json=patch)
    assert repo.overview("UTC")["mistakes"] == 0

    # ``/quiz-results`` posts carry no image list and the provisional grade;
    # one that lands after the verdict must not re-grade the judged answer.
    seed(store, **_open_question(user_answer="x = 120"))
    stored = client.get(f"/bank/entries/{entry['id']}").json()
    assert (stored["is_correct"], stored["result"], stored["resolved"]) == (True, "correct", True)
    assert stored["ai_verdict"]["result"] == "correct"
    assert repo.overview("UTC")["mistakes"] == 0

    seed(store, **_open_question(user_answer="x = 120"), is_correct=True, result="correct")
    assert repo.overview("UTC")["mistakes"] == 0


def test_rejudging_correct_releases_a_stuck_provisional_mistake(bank):
    store, repo, client = bank
    entry = seed(store, **_open_question(user_answer="x = 120"))
    patch = {"is_correct": True, "result": "correct", "ai_verdict": _JUDGED}
    client.patch(f"/bank/entries/{entry['id']}", json=patch)
    # A state left behind by an earlier build: judged correct, still a mistake.
    with repo.connect() as conn:
        conn.execute(
            "UPDATE practice_review_state SET is_mistake=1 WHERE entry_id=?", (entry["id"],)
        )
    assert repo.overview("UTC")["mistakes"] == 1

    # A byte-identical re-judge heals it.
    client.patch(f"/bank/entries/{entry['id']}", json=patch)
    assert repo.overview("UTC")["mistakes"] == 0


def test_uncertain_rejudge_keeps_a_confirmed_mistake(bank):
    store, repo, client = bank
    entry = seed(store, **_open_question(result="ungraded"))
    wrong = {
        "is_correct": False,
        "result": "incorrect",
        "ai_verdict": {**_JUDGED, "result": "incorrect", "is_correct": False},
    }
    client.patch(f"/bank/entries/{entry['id']}", json=wrong)
    assert repo.overview("UTC")["mistakes"] == 1

    unsure = {
        "is_correct": False,
        "result": "ungraded",
        "ai_verdict": {
            "result": "ungraded",
            "final": False,
            "is_correct": None,
            "confidence": 0.4,
            "steps": [],
            "reason": "low_confidence",
        },
    }
    assert client.patch(f"/bank/entries/{entry['id']}", json=unsure).status_code == 200
    assert repo.overview("UTC")["mistakes"] == 1


@pytest.mark.parametrize(
    "patch",
    [
        {"is_correct": False, "result": "correct"},
        {"is_correct": True, "result": "partial"},
        {"result": "voided"},
        {"ai_verdict": {}},
        {"ai_verdict": {"result": "probably", "final": True}},
        {"ai_verdict": {"result": "ungraded", "final": True}},
        {"ai_verdict": {"result": "correct", "final": True, "feedback": "x" * 40_000}},
    ],
)
def test_entry_patch_rejects_contradictory_or_malformed_grades(bank, patch):
    store, _, client = bank
    entry = seed(store)
    assert client.patch(f"/bank/entries/{entry['id']}", json=patch).status_code == 422


def test_entry_patch_rejects_non_finite_verdict_numbers(bank):
    store, _, client = bank
    entry = seed(store)
    # ``json.loads`` accepts these literals; stored, they would break every read.
    body = '{"ai_verdict": {"result": "correct", "final": true, "awarded_points": N}}'
    for literal in ("Infinity", "NaN", "1e999"):
        response = client.patch(
            f"/bank/entries/{entry['id']}",
            content=body.replace("N", literal),
            headers={"content-type": "application/json"},
        )
        assert response.status_code == 422
    stored = client.get(f"/bank/entries/{entry['id']}")
    assert stored.status_code == 200
    assert stored.json()["ai_verdict"] is None


def test_entry_patch_derives_correctness_from_the_result(bank):
    store, _, client = bank
    entry = seed(store, **_open_question(result="ungraded"))
    client.patch(f"/bank/entries/{entry['id']}", json={"result": "correct"})
    stored = client.get(f"/bank/entries/{entry['id']}").json()
    assert (stored["is_correct"], stored["result"], stored["resolved"]) == (True, "correct", True)


DUPLICATES = "/practice/duplicates"


def test_duplicate_review_spans_pages_and_preserves_exact_text(bank):
    store, _, client = bank
    first = seed(store, source="mastery_path", question="if ok:\n    x = 2")
    asyncio.run(
        store.upsert_notebook_entries(
            "lesson",
            [
                {"question_id": f"other-{i}", "question": f"item {i}", "correct_answer": "A"}
                for i in range(65)
            ],
        )
    )
    for i, change in enumerate(
        [
            {"question": "if ok:\nx = 2"},
            {"question": "if ok:\n    x = 3"},
            {"correct_answer": "A"},
            {"options": {"A": "4", "B": "3"}},
            {"question_type": "multi_choice"},
        ]
    ):
        seed(store, **{"question_id": f"near-{i}", "question": "if ok:\n    x = 2", **change})
    second = seed(
        store, question_id="second", question="if ok:\n    x = 2", options={"B": "4", "A": "3"}
    )
    third = seed(store, question_id="third", question="if ok:\n    x = 2", source="mastery_path")
    assert client.get("/bank/entries?limit=60").json()["total"] > 60
    groups = client.post(DUPLICATES + "/preview", json={}).json()
    assert len(groups) == 1
    assert [c["id"] for c in groups[0]["cards"]] == [first["id"], second["id"], third["id"]]
    scope = {"source": "mastery_path", "search": "x = 2"}
    (group,) = client.post(DUPLICATES + "/preview", json=scope).json()
    assert [c["id"] for c in group["cards"]] == [first["id"], third["id"]]
    for ids in [[second["id"]], [first["id"], third["id"]], [99999]]:
        assert (
            client.post(
                DUPLICATES + "/archive",
                json={"scope": scope, "entry_ids": ids, "token": group["token"]},
            ).status_code
            == 409
        )
    assert client.get(DUPLICATES + "/archived").json() == []


def test_duplicate_archive_preserves_attempts_and_schedule_across_restore(bank, monkeypatch):
    from deeptutor.learning.assessment import AssessmentRecord, record_assessment

    store, repo, client = bank
    monkeypatch.setattr("deeptutor.services.session.get_sqlite_session_store", lambda: store)
    asyncio.run(store.create_session(title="Optics", session_id="study"))
    for i in [1, 2]:
        outcome = asyncio.run(
            record_assessment(
                AssessmentRecord(
                    session_id="study",
                    turn_id=f"turn-{i}",
                    question_id=f"q{i}",
                    question="2 + 2?",
                    correct_answer="4",
                    user_answer="3",
                    result="incorrect",
                    is_correct=False,
                    source="mastery_path",
                    assessment_type="quiz",
                    mastery_path_id="path-1",
                    knowledge_point_id="topic-1",
                    quality=0.0,
                )
            )
        )
    entry_id = outcome.entry_id
    before = asyncio.run(store.list_assessment_attempts("study"))
    assert len(before) == 2
    reviewed = repo.review(entry_id, "r1", 0, "again", "3")
    old_state = repo.state(entry_id)
    today = repo.overview("UTC")["reviewed_today"]
    assert today == 1
    (group,) = client.post(DUPLICATES + "/preview", json={}).json()
    card = group["cards"][-1]
    assert card["id"] == entry_id and card["reviews"] == 1 and card["attempts"] == 1
    assert card["due_at"] == old_state["due_at"]
    body = {"scope": {}, "entry_ids": [entry_id], "token": group["token"]}
    assert client.post(DUPLICATES + "/archive", json=body).json() == {"archived": 1}
    assert client.post(DUPLICATES + "/archive", json=body).status_code == 409
    assert (
        client.get("/bank/entries").json()["total"]
        == client.get("/bank/stats").json()["total"]
        == 1
    )
    assert len(asyncio.run(store.list_notebook_navigation())) == 1
    assert repo.overview("UTC")["total"] == 1
    assert repo.overview("UTC")["reviewed_today"] == today
    assert repo.analytics("UTC")["totals"]["reviews"] == 1
    assert entry_id not in repo.queue("UTC", now=old_state["due_at"] + 1)
    assert not repo.is_visible(entry_id)
    assert client.delete(f"/bank/entries/{entry_id}").status_code == 404
    with pytest.raises(LookupError):
        repo.review(entry_id, "r2", reviewed["version"], "good", "4")
    reopened = PracticeStore(SQLiteSessionStore(store.db_path).db_path)
    assert reopened.state(entry_id) == old_state
    assert asyncio.run(store.list_assessment_attempts("study")) == before
    (archived,) = client.get(DUPLICATES + "/archived").json()
    restore = {"entry_id": entry_id, "duplicate_archived_at": archived["duplicate_archived_at"]}
    assert client.post(DUPLICATES + "/restore", json=restore).status_code == 200
    assert client.post(DUPLICATES + "/restore", json=restore).status_code == 409
    assert repo.state(entry_id) == old_state
    assert entry_id in repo.queue("UTC", now=old_state["due_at"] + 1)
    assert repo.review(entry_id, "r1", 0, "again", "3") == reviewed
    assert client.get("/bank/stats").json()["total"] == 2


@pytest.mark.parametrize("change", ["edit", "review", "new_copy", "recycle"])
def test_duplicate_archive_rejects_stale_preview_even_when_keeper_changes(bank, change):
    store, repo, client = bank
    keep = seed(store)
    other = seed(store, question_id="second")
    (group,) = client.post(DUPLICATES + "/preview", json={}).json()
    if change == "edit":
        seed(store, correct_answer="A")
    elif change == "review":
        repo.review(keep["id"], "concurrent", 0, "good", "B")
    elif change == "new_copy":
        seed(store, question_id="third")
    else:
        with repo.connect() as db:
            db.execute("UPDATE sessions SET deleted_at=1 WHERE id='lesson'")
    body = {"scope": {}, "entry_ids": [other["id"]], "token": group["token"]}
    assert client.post(DUPLICATES + "/archive", json=body).status_code == 409
    with repo.connect() as db:
        assert (
            db.execute(
                "SELECT COUNT(*) FROM notebook_entries WHERE duplicate_archived_at IS NOT NULL"
            ).fetchone()[0]
            == 0
        )


def test_duplicate_archive_upgrades_existing_bank_and_keeps_tags(bank):
    store, repo, client = bank
    a, b = seed(store, material_id="m1"), seed(store, question_id="b", material_id="m1")
    seed(store, question_id="outside")
    category = asyncio.run(store.create_category("Exam"))
    for item in [a, b]:
        asyncio.run(store.add_entry_to_category(item["id"], category["id"]))
    with repo.connect() as db:
        db.execute("ALTER TABLE notebook_entries DROP COLUMN duplicate_archived_at")
    SQLiteSessionStore(store.db_path)
    scope = {"category_id": category["id"], "mistakes_only": True}
    (group,) = client.post(DUPLICATES + "/preview", json=scope).json()
    assert len(group["cards"]) == 2
    body = {"scope": scope, "entry_ids": [a["id"]], "token": group["token"]}
    assert client.post(DUPLICATES + "/archive", json=body).status_code == 200
    assert client.get("/bank/categories").json()[0]["entry_count"] == 1
    assert client.get("/bank/materials").json()[0]["entry_count"] == 1
    assert client.get("/bank/entries", params=scope).json()["total"] == 1
    (archived,) = client.get(DUPLICATES + "/archived").json()
    assert client.post(
        DUPLICATES + "/restore",
        json={"entry_id": a["id"], "duplicate_archived_at": archived["duplicate_archived_at"]},
    ).is_success
    assert client.get("/bank/categories").json()[0]["entry_count"] == 2


def test_duplicate_preview_matches_existing_import_and_skips_missing_keys(bank):
    store, repo, client = bank
    q = normalize_question({"question": "Calculate x", "answer": "7"})
    repo.commit_import(repo.stage_import("exam.json", "bank", [q]))
    seed(
        store,
        question="Calculate x",
        correct_answer="7",
        options={},
        question_type=q["question_type"],
    )
    for i in range(2):
        seed(store, question_id=f"blank{i}", correct_answer="")
    (group,) = client.post(DUPLICATES + "/preview", json={}).json()
    assert group["question"] == "Calculate x"
    assert group["cards"][0]["source"] == "import"
    assert group["cards"][0]["graded"] == 0
    assert group["cards"][0]["attempts"] == 0
    assert client.post(DUPLICATES + "/preview", json={"unknown_filter": True}).status_code == 422
