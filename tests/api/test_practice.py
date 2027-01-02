"""Practice must preserve source evidence while imports/reviews are retry safe."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import io
import json
import sqlite3
import tempfile

from fastapi import FastAPI
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook
from openpyxl.chart import BarChart, Reference
import pytest

from deeptutor.api.routers import practice, question_notebook
from deeptutor.core.assessment import ASSESSMENT_SOURCES
from deeptutor.services.practice.exporting import export_questions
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


def test_question_bank_editor_round_trips_explicit_keys_over_matching_text(bank):
    _, _, client = bank
    payload = {
        "question": "Pick two",
        "question_type": "multi_choice",
        "options": {"A": "Alpha", "B": "A,C", "C": "Gamma"},
        "correct_answer": "A,C",
    }
    # Plain import keeps its existing interpretation.
    assert normalize_question(payload)["correct_answer"] == "B"
    created = client.post("/practice/questions", json=payload)
    assert created.status_code == 201 and created.json()["correct_answer"] == "A,C"
    entry_id = created.json()["id"]
    updated = client.put(
        f"/practice/questions/{entry_id}", json={**payload, "correct_answer": "C,A"}
    )
    assert updated.status_code == 200 and updated.json()["correct_answer"] == "A,C"
    assert client.get(f"/bank/entries/{entry_id}").json()["correct_answer"] == "A,C"


@pytest.mark.parametrize(
    ("kind", "reference", "pick", "correct"),
    [
        ("choice", "A C", "A,C", True),
        ("choice", "A C", "B", False),
        ("choice", "A,C", "B", True),
        ("multi_choice", "A: Alpha", "A", True),
        ("multi_choice", "(A) Alpha", "A", True),
        ("multi_choice", "A: Gamma", "A", None),
    ],
)
def test_question_bank_legacy_reference_and_submitted_keys_agree(
    bank, kind, reference, pick, correct
):
    store, _, client = bank
    entry = seed(
        store,
        question_type=kind,
        options={"A": "Alpha", "B": "A,C", "C": "Gamma"},
        correct_answer=reference,
        result="ungraded",
    )
    endpoint = f"/practice/questions/{entry['id']}"
    check = client.post(endpoint + "/check?question_bank=true", json={"answer": pick})
    assert check.json() == {"correct": correct}
    review = client.post(
        endpoint + "/review?question_bank=true",
        json={
            "request_id": "legacy_bank_00001",
            "version": 0,
            "answer": pick,
            "rating": "good" if correct else "again",
        },
    )
    assert review.status_code == 200 and review.json()["correct"] is correct
    assert client.get(f"/bank/entries/{entry['id']}").json()["correct_answer"] == reference


def test_question_bank_editor_saves_a_legacy_prefixed_reference(bank):
    store, _, client = bank
    entry = seed(
        store,
        question_type="multi_choice",
        correct_answer="A: Alpha",
        options={"A": "Alpha", "B": "Beta"},
        result="ungraded",
    )
    entry_id = entry["id"]
    saved = client.put(
        f"/practice/questions/{entry_id}",
        json={
            "question": entry["question"],
            "question_type": entry["question_type"],
            "options": entry["options"],
            "correct_answer": entry["correct_answer"],
        },
    )
    assert saved.status_code == 200 and saved.json()["correct_answer"] == "A"
    assert client.get(f"/bank/entries/{entry_id}").json()["correct_answer"] == "A"


@pytest.mark.parametrize(
    ("reference", "pick", "bank_correct", "practice_correct"),
    [
        ("C", "B", False, False),
        ("C", "C", True, True),
        ("O", "C", True, True),
        ("C. O", "C", True, True),
    ],
)
def test_question_bank_check_and_saved_review_share_scoped_choice_grading(
    bank, reference, pick, bank_correct, practice_correct
):
    store, _, client = bank
    entry = seed(
        store,
        options={"A": "H", "B": "C", "C": "O"},
        correct_answer=reference,
        result="ungraded",
    )
    endpoint = f"/practice/questions/{entry['id']}"
    for version, (query, correct) in enumerate(
        [("?question_bank=true", bank_correct), ("", practice_correct)]
    ):
        assert client.post(endpoint + "/check" + query, json={"answer": pick}).json() == {
            "correct": correct
        }
        payload = {
            "request_id": f"review_mode_0000{version}",
            "version": version,
            "rating": "good" if correct else "again",
            "answer": pick,
        }
        if not correct:
            rejected = client.post(endpoint + "/review" + query, json={**payload, "rating": "good"})
            assert rejected.status_code == 422
        saved = client.post(endpoint + "/review" + query, json=payload)
        assert saved.status_code == 200 and saved.json()["correct"] is correct
        assert client.post(endpoint + "/review" + query, json=payload).json() == saved.json()
        other_query = "" if query else "?question_bank=true"
        assert client.post(endpoint + "/review" + other_query, json=payload).status_code == 409
    assert client.get(f"/bank/entries/{entry['id']}").json()["correct_answer"] == reference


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


def test_multiple_select_exact_set_grading_after_notebook_save(bank):
    """B's option text reading "A,C" must not hijack the A,C key set."""
    store, repo, client = bank
    entry = seed(
        store,
        question_type="multiple_select",
        options={"A": "alpha", "B": "A,C", "C": "gamma", "D": "delta"},
        correct_answer="A,C",
        user_answer="B",
    )
    endpoint = f"/practice/questions/{entry['id']}/check"
    assert client.post(endpoint, json={"answer": "A,C"}).json() == {"correct": True}
    assert client.post(endpoint, json={"answer": "C,A"}).json() == {"correct": True}
    assert client.post(endpoint, json={"answer": "B"}).json() == {"correct": False}


def test_source_key_change_invalidates_open_question(bank):
    store, repo, _ = bank
    entry = seed(store)
    seed(store, correct_answer="A")
    with pytest.raises(ReviewConflict):
        repo.review(entry["id"], "stale", 0, "good", "A")


def test_mastery_queue_scopes_before_limit_and_reviews_original_once(bank):
    store, repo, client = bank
    quiz = {
        "source": "mastery_path",
        "assessment_type": "quiz",
        "mastery_path_id": "path-a",
        "knowledge_point_id": "point",
        "result": "incorrect",
    }
    other = seed(store, **{**quiz, "mastery_path_id": "path-b"})
    seed(store, question_id="evidence", **{**quiz, "assessment_type": "qualitative"})
    seed(store, question_id="void", **{**quiz, "result": "voided"})
    original = seed(store, question_id="due", **quiz)
    with repo.connect() as conn:
        conn.execute("UPDATE practice_review_state SET due_at=100")
    seed(store, question_id="future", **quiz)

    assert client.get("/practice/queue?limit=1").json()[0]["entry"]["id"] == other["id"]
    url = "/practice/queue?mastery_path_id=path-a&limit=1"
    [card] = client.get(url).json()
    assert card["entry"]["id"] == original["id"]
    assert card["entry"]["options"] == original["options"]
    assert client.get("/practice/queue?mastery_path_id=").status_code == 422
    question = f"/practice/questions/{original['id']}"
    assert client.post(f"{question}/check", json={"answer": "B"}).json() == {"correct": True}
    payload = {
        "request_id": "mastery_review_00001",
        "version": card["state"]["version"],
        "rating": "good",
        "answer": "B",
    }
    for _ in range(2):
        assert client.post(f"{question}/review", json=payload).status_code == 200
    assert client.get(url).json() == []
    assert repo.state(original["id"])["review_count"] == 1
    assert repo.state(other["id"])["review_count"] == 0
    summary = client.get("/practice/summary").json()
    assert summary["reviewed_today"] == 1
    assert summary["total"] == 5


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
        client.put(
            f"/practice/questions/{old['id']}", json={"question": "Hidden", "correct_answer": "A"}
        ).status_code
        == 404
    )
    assert client.post("/practice/export", json={"format": "json"}).status_code == 404
    assert (
        client.post(
            "/practice/export", json={"format": "csv", "entry_ids": [old["id"]]}
        ).status_code
        == 404
    )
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


@pytest.mark.parametrize(
    ("kind", "answer", "expected"),
    [
        ("single_choice", "A", "A"),
        ("single_choice", "a", "A"),
        ("multi_choice", "B", "B"),
        # Text that is not itself a key still names its option.
        ("single_choice", "AB", "C"),
    ],
)
def test_answer_key_wins_over_an_option_whose_text_is_a_letter(kind, answer, expected):
    row = normalize_question(
        {
            "question": "Which blood type?",
            "question_type": kind,
            "A": "B",
            "B": "A",
            "C": "AB",
            "D": "O",
            "answer": answer,
        }
    )
    assert row["correct_answer"] == expected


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


@pytest.mark.parametrize(
    ("filename", "data", "expected"),
    [
        (
            "quiz.tsv",
            "question\tanswer\nPick one, 'A', 'B', or 'C'\tA\n",
            "Pick one, 'A', 'B', or 'C'",
        ),
        ("quiz.csv", "题干;答案;备注,可选\nChoose, 'A', or 'B';A;note\n", "Choose, 'A', or 'B'"),
        (
            "quiz.csv",
            "question,answer\nPick one; 'A'; 'B'; or 'C',A\n",
            "Pick one; 'A'; 'B'; or 'C'",
        ),
        ("quiz.csv", "question;answer\n" + "x" * 9000 + ";A\n", "x" * 9000),
    ],
)
def test_import_keeps_the_header_delimiter_despite_question_text(filename, data, expected):
    parsed = preview(data.encode(), filename)
    assert not parsed["errors"]
    [item] = parsed["questions"]
    assert item["question"] == expected
    assert item["correct_answer"] == "A"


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


def test_skip_invalid_partial_import_across_csv_xlsx_json_and_exam(bank):
    store, repo, client = bank
    csv_data = "question,answer\ngood csv,yes\nbad csv,\n".encode()
    blocked = client.post(
        "/practice/import/preview",
        files={"file": ("rows.csv", csv_data)},
        data={"skip_invalid": "false"},
    ).json()
    assert blocked["token"] is None and blocked["valid"] == 1 and len(blocked["errors"]) == 1

    partial = client.post(
        "/practice/import/preview",
        files={"file": ("rows.csv", csv_data)},
        data={"skip_invalid": "true"},
    ).json()
    assert partial["token"] and partial["valid"] == 1 and len(partial["errors"]) == 1
    committed = client.post("/practice/import/commit", json={"token": partial["token"]}).json()
    assert committed == {"created": 1, "duplicates": 0, "skipped_invalid": 1, "total": 2}
    assert (
        client.post("/practice/import/commit", json={"token": partial["token"]}).json() == committed
    )

    book = Workbook()
    book.active.append(["question", "answer"])
    book.active.append(["valid xlsx", "42"])
    book.active.append(["=1+1", "2"])
    buf = io.BytesIO()
    book.save(buf)
    book.close()
    xlsx_preview = client.post(
        "/practice/import/preview",
        files={"file": ("rows.xlsx", buf.getvalue())},
        data={"skip_invalid": "true"},
    ).json()
    assert xlsx_preview["token"] and xlsx_preview["valid"] == 1
    assert xlsx_preview["errors"][0]["row"] == 3

    json_data = json.dumps([{"question": "valid json", "answer": "ok"}, "not-an-object"]).encode()
    json_preview = client.post(
        "/practice/import/preview",
        files={"file": ("rows.json", json_data)},
        data={"skip_invalid": "true"},
    ).json()
    assert json_preview["token"] and json_preview["valid"] == 1
    assert json_preview["errors"][0]["row"] == 2

    md_data = "1. Exam valid?\n2. Broken\nA. One\nA. Two\n".encode()
    md_preview = client.post(
        "/practice/import/preview",
        files={"file": ("paper.md", md_data)},
        data={"skip_invalid": "true"},
    ).json()
    assert md_preview["token"] and md_preview["exam"] is True
    assert md_preview["valid"] == 1 and md_preview["missing_answers"] == 1
    assert len(md_preview["errors"]) == 1
    assert repo.overview("UTC")["total"] == 1
    assert asyncio.run(store.list_notebook_entries())["total"] == 1


def test_manual_create_edit_conflict_and_preserves_review_state(bank):
    store, repo, client = bank
    missing = client.post(
        "/practice/questions",
        json={"question": "Empty answer", "question_type": "short_answer", "correct_answer": ""},
    )
    assert missing.status_code == 422

    created = client.post(
        "/practice/questions",
        json={
            "question": "Select primes",
            "question_type": "multi_choice",
            "options": {"A": "2", "B": "3", "C": "4"},
            "correct_answer": "A,B",
            "explanation": "2 and 3 are prime",
            "tags": ["Math", "Prime"],
        },
    )
    assert created.status_code == 201
    item = created.json()
    assert item["source"] == "manual"
    assert item["origin_type"] == "manual"
    assert item["result"] == "ungraded"
    assert {c["name"] for c in item["categories"]} == {"Math", "Prime"}
    manual = client.get("/bank/entries", params={"source": "manual"}).json()
    assert [row["id"] for row in manual["items"]] == [item["id"]]
    assert client.get("/bank/entries", params={"source": "import"}).json()["total"] == 0

    reviewed = repo.review(item["id"], "manual_review_0001", 0, "again", "A")
    before_state = repo.state(item["id"])
    assert reviewed["correct"] is False

    stale = client.put(
        f"/practice/questions/{item['id']}",
        json={
            "question": "Stale edit",
            "question_type": "multi_choice",
            "options": {"A": "2", "B": "3", "C": "4"},
            "correct_answer": "A,B",
            "updated_at": item["updated_at"] - 1,
        },
    )
    assert stale.status_code == 409

    edited = client.put(
        f"/practice/questions/{item['id']}",
        json={
            "question": "Select prime numbers",
            "question_type": "multi_choice",
            "options": {"A": "2", "B": "3", "C": "4"},
            "correct_answer": "A,B",
            "explanation": "Updated explanation",
            "tags": ["math", "Number Theory"],
            "updated_at": item["updated_at"],
        },
    )
    assert edited.status_code == 200
    updated = edited.json()
    assert updated["question"] == "Select prime numbers"
    assert updated["explanation"] == "Updated explanation"
    assert {c["name"] for c in updated["categories"]} == {"Math", "Number Theory"}
    assert updated["created_at"] == item["created_at"]
    assert repo.state(item["id"])["review_count"] == before_state["review_count"]
    assert repo.state(item["id"])["first_wrong_at"] == before_state["first_wrong_at"]

    # An imported exam question without an answer may keep an empty answer on edit.
    md = "1. Pending answer question\n".encode()
    prev = client.post("/practice/import/preview", files={"file": ("exam.md", md)}).json()
    client.post("/practice/import/commit", json={"token": prev["token"]})
    pending = [
        row
        for row in asyncio.run(store.list_notebook_entries())["items"]
        if row["question"] == "Pending answer question"
    ][0]
    keep_empty = client.put(
        f"/practice/questions/{pending['id']}",
        json={
            "question": "Pending answer question (clarified)",
            "question_type": "short_answer",
            "correct_answer": "",
            "updated_at": pending["updated_at"],
        },
    )
    assert keep_empty.status_code == 200
    assert keep_empty.json()["correct_answer"] == ""


def test_export_csv_json_anki_filters_selection_and_roundtrip(bank):
    import csv as csv_mod

    store, _, client = bank
    assert client.post("/practice/export", json={"format": "csv"}).status_code == 404

    # Cross both the bank's 60-item page and the export cursor's 100-row batch.
    asyncio.run(store.ensure_notebook_session("lesson", "Lesson"))
    bulk = [
        dict(
            question_id=f"bulk-{idx}",
            question=f"Question {idx}",
            question_type="short_answer",
            options={},
            correct_answer=str(idx),
            user_answer="wrong",
            is_correct=False,
        )
        for idx in range(125)
    ]
    asyncio.run(store.upsert_notebook_entries("lesson", bulk))
    special = seed(
        store,
        question_id="special-1",
        question="=1+1 formula?",
        question_type="multi_choice",
        options={"A": "-5", "B": "2"},
        correct_answer="A,B",
        explanation="Check negative and formula",
        source="manual",
        is_correct=True,
        result="correct",
    )
    cat_id = client.post("/bank/categories", json={"name": "alpha, beta"}).json()["id"]
    client.post(f"/bank/entries/{special['id']}/categories", json={"category_id": cat_id})

    json_resp = client.post("/practice/export", json={"format": "json"})
    assert json_resp.status_code == 200
    assert json_resp.headers["cache-control"] == "no-store"
    assert 'filename="question-bank.json"' in json_resp.headers["content-disposition"]
    exported_json = json_resp.json()
    assert len(exported_json) == 126
    assert {row["question"] for row in exported_json} == {
        special["question"],
        *(row["question"] for row in bulk),
    }
    assert all("session_id" not in row and "origin_ref" not in row for row in exported_json)

    # Selection only narrows the active filter.
    narrowed = client.post(
        "/practice/export",
        json={"format": "json", "mistakes_only": True, "entry_ids": [special["id"]]},
    )
    assert narrowed.status_code == 404

    csv_resp = client.post(
        "/practice/export",
        json={"format": "csv", "source": "manual", "entry_ids": [special["id"]]},
    )
    assert csv_resp.status_code == 200
    assert 'filename="question-bank.csv"' in csv_resp.headers["content-disposition"]
    rows = list(csv_mod.DictReader(io.StringIO(csv_resp.content.decode("utf-8-sig"))))
    assert len(rows) == 1
    assert rows[0]["question"] == "'=1+1 formula?"
    assert rows[0]["A"] == "'-5"
    roundtripped = preview(csv_resp.content, "question-bank.csv")
    assert roundtripped["errors"] == []
    assert roundtripped["questions"][0]["question"] == "=1+1 formula?"
    assert roundtripped["questions"][0]["options"] == {"A": "-5", "B": "2"}
    assert roundtripped["questions"][0]["tags"] == ["alpha, beta"]

    anki_resp = client.post(
        "/practice/export",
        json={"format": "anki", "source": "manual", "entry_ids": [special["id"]]},
    )
    assert anki_resp.status_code == 200
    assert 'filename="question-bank.txt"' in anki_resp.headers["content-disposition"]
    anki_text = anki_resp.content.decode("utf-8")
    assert "#separator:tab" in anki_text
    assert "DeepTutor::Question Bank" in anki_text
    assert "A. -5" in anki_text and "B. 2" in anki_text


@pytest.mark.parametrize(
    ("kind", "answer", "expected_type", "expected_answer"),
    [
        ("choice", "B. Earth", "single_choice", "B"),
        ("multiple-choice", "(B) Earth", "single_choice", "B"),
        ("tf", "true", "true_false", "T"),
        ("fill-in-the-blank", "9", "fill_blank", "9"),
        ("programming", "print(1)", "short_answer", "print(1)"),
    ],
)
def test_exported_quiz_aliases_can_be_reimported(
    bank, kind, answer, expected_type, expected_answer
):
    store, _, client = bank
    options = {"A": "Sun", "B": "Earth"} if "choice" in kind else {}
    seed(store, question_type=kind, options=options, correct_answer=answer)
    for fmt in ("json", "csv", "xlsx"):
        export = client.post("/practice/export", json={"format": fmt})
        result = preview(export.content, f"bank.{fmt}")
        assert not result["errors"]
        (row,) = result["questions"]
        assert (row["question_type"], row["correct_answer"]) == (expected_type, expected_answer)


def test_export_xlsx_keeps_every_value_as_text_and_roundtrips(bank):
    store, _, client = bank
    assert client.post("/practice/export", json={"format": "xlsx"}).status_code == 404
    entry = seed(
        store,
        question="=1+1",
        question_type="multi_choice",
        options={"A": "-5", "B": "#N/A", "C": "007"},
        correct_answer="A,C",
        explanation="Stray characters: \x0crac{1}{2}\ufffe",
    )
    cat_id = client.post("/bank/categories", json={"name": "alpha, beta"}).json()["id"]
    client.post(f"/bank/entries/{entry['id']}/categories", json={"category_id": cat_id})

    response = client.post("/practice/export", json={"format": "xlsx"})
    assert response.status_code == 200
    assert response.headers["content-type"].endswith("spreadsheetml.sheet")
    assert 'filename="question-bank.xlsx"' in response.headers["content-disposition"]
    header, row = load_workbook(io.BytesIO(response.content)).active.iter_rows()
    cells = dict(zip([cell.value for cell in header], row, strict=True))
    for column, value in {"question": "=1+1", "A": "-5", "B": "#N/A", "C": "007"}.items():
        assert (cells[column].value, cells[column].data_type) == (value, "s")

    result = preview(response.content, "question-bank.xlsx")
    assert result["errors"] == []
    (question,) = result["questions"]
    assert question["question"] == "=1+1"
    assert question["options"] == {"A": "-5", "B": "#N/A", "C": "007"}
    assert question["correct_answer"] == "A,C"
    assert question["explanation"] == "Stray characters: rac{1}{2}"
    assert question["user_answer"] == "A"
    assert question["tags"] == ["alpha, beta"]


def test_export_markdown_reads_as_an_exam_and_can_be_reimported(bank):
    store, _, client = bank
    assert client.post("/practice/export", json={"format": "md"}).status_code == 404
    questions = [
        ("Which number is prime?", "single_choice", {"A": "9", "B": "11"}, "B", "11 = 1 × 11"),
        ("Which are even?", "multi_choice", {"A": "2", "B": "3", "C": "4"}, "A,C", ""),
        ("The Earth is flat.", "true_false", {"T": "True", "F": "False"}, "F", ""),
        ("Solve $x^2 = 81$\nfor $x > 0$.", "short_answer", {}, "9", "Take the root."),
        ("Why is the sky blue?", "short_answer", {}, "", ""),
    ]
    for n, (question, kind, options, answer, explanation) in enumerate(questions):
        seed(
            store,
            question_id=f"q{n}",
            question=question,
            question_type=kind,
            options=options,
            correct_answer=answer,
            explanation=explanation,
        )

    response = client.post("/practice/export", json={"format": "md", "sort": "oldest"})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/markdown")
    assert 'filename="question-bank.md"' in response.headers["content-disposition"]
    assert response.text.startswith(
        "**1.** Which number is prime?\n\n- A. 9\n- B. 11\n\n"
        "**Answer:** B\n\n**Explanation:** 11 = 1 × 11\n\n**2.** Which are even?\n"
    )

    # A question without an answer gets no empty "Answer:" line.
    assert response.text.endswith("**5.** Why is the sky blue?\n\n")

    result = preview(response.content, "question-bank.md")
    assert result["errors"] == []
    keys = ("question", "question_type", "options", "correct_answer", "explanation")
    assert [tuple(row[key] for key in keys) for row in result["questions"]] == questions


def test_export_markdown_keeps_code_blocks_apart(bank):
    store, _, client = bank
    code = "```py\nprint(1)\n```"
    seed(
        store,
        question=f"{code}\nWhat does it print?",
        options={"A": code, "B": "Nothing\x00"},
        correct_answer="A",
        explanation=code,
    )
    text = client.post("/practice/export", json={"format": "md"}).text
    # A fence only opens a code block at the start of a line.
    assert text == (
        f"**1.**\n\n{code}\nWhat does it print?\n\n"
        "- A.\n\n  ```py\n  print(1)\n  ```\n- B. Nothing\n\n"
        f"**Answer:** A\n\n**Explanation:**\n\n{code}\n\n"
    )


def test_failed_xlsx_export_leaves_no_temporary_file(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))

    def rows():
        yield {"id": 1, "options": {}, "tags": [], "correct_answer": "4", "question": "2 + 2?"}
        raise sqlite3.OperationalError("disk I/O error")

    with pytest.raises(sqlite3.OperationalError):
        export_questions(rows(), "xlsx")
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "choices",
    [
        {"options": {"A": "Paris", " a ": "Rome", "B": "London"}},
        {"options": {"A": "Paris", "B": "London"}, "A": "Rome"},
        {"A": "Paris", "选项A": "Rome", "B": "London"},
        {"A": "Paris", " a ": "Rome", "B": "London"},
    ],
)
def test_import_rejects_conflicting_option_labels_without_losing_other_rows(choices):
    question = {"question": "Capital of France?", "answer": "A"}
    valid = {**question, "options": {"a": "Paris", "B": "London"}, "A": " Paris "}
    data = json.dumps([{**question, **choices}, valid]).encode()
    result = preview(data, "bank.json")
    assert [error["row"] for error in result["errors"]] == [1]
    assert "option A" in result["errors"][0]["message"]
    (saved,) = result["questions"]
    assert saved["options"] == {"A": "Paris", "B": "London"}


def test_import_rejects_conflicting_or_ambiguous_choice_text():
    row = {"question": "Pick one", "question_type": "choice", "options": {"A": "Sun", "B": "Earth"}}
    with pytest.raises(ValueError, match="existing option keys"):
        normalize_question({**row, "answer": "B. Sun"})
    with pytest.raises(ValueError, match="existing option keys"):
        normalize_question({**row, "options": {"A": "Earth", "B": "Earth"}, "answer": "Earth"})


def test_anki_reexport_escapes_html_and_keeps_stable_note_id_after_edit(bank):
    _, _, client = bank
    draft = {
        "question": "<b>What is 2 + 2?</b>",
        "correct_answer": "4",
        "explanation": "Two\tplus\ntwo",
        "tags": ["Basic math"],
    }
    created = client.post("/practice/questions", json=draft).json()

    def note():
        result = client.post("/practice/export", json={"format": "anki"})
        assert result.status_code == 200
        (row,) = [line for line in result.text.splitlines() if not line.startswith("#")]
        return row.split("\t")

    front, back, deck, tags, guid = note()
    assert "&lt;b&gt;" in front and "<b>" not in front
    assert "4" in back and "two" in back and "Basic-math" in tags
    assert deck == "DeepTutor::Question Bank" and guid
    draft["question"] = "What is two plus two?"
    assert client.put(f"/practice/questions/{created['id']}", json=draft).status_code == 200
    again = note()
    assert again[0] != front and again[-1] == guid


def test_unreviewed_question_edit_invalidates_open_attempt_without_adding_mistake(bank):
    _, repo, client = bank
    draft = {"question": "2 + 2?", "question_type": "short_answer", "correct_answer": "4"}
    entry = client.post("/practice/questions", json=draft).json()
    entry_id = entry["id"]
    assert repo.state(entry_id)["version"] == 0
    draft["question_type"] = "fill_blank"
    edit = client.put(f"/practice/questions/{entry_id}", json=draft)
    assert edit.status_code == 200
    state = repo.state(entry_id)
    assert state["version"] == 1 and state["review_count"] == 0
    assert state["is_mistake"] == 0 and entry_id in repo.queue("UTC")
    with pytest.raises(ReviewConflict):
        repo.review(entry_id, "before_edit", 0, "good", "4")
    assert repo.review(entry_id, "after_edit", 1, "good", "4")["review_count"] == 1


def test_import_edit_keeps_deduplication_atomic_and_preserves_pending_answers(bank):
    _, repo, client = bank
    payload = preview(b"1. First?\n2. Second?\n", "exam.md")["questions"]
    token = repo.stage_import("exam.md", "bank", payload)
    assert repo.commit_import(token)["created"] == 2
    entries = client.get("/bank/entries").json()["items"]
    first = next(row for row in entries if row["question"] == "First?")
    url = f"/practice/questions/{first['id']}"
    draft = {"question": "Second?", "correct_answer": "", "tags": ["review"]}
    assert client.put(url, json=draft).status_code == 409
    assert client.get(f"/bank/entries/{first['id']}").json()["question"] == "First?"
    draft["question"] = "Edited?"
    assert client.put(url, json=draft).status_code == 200
    for fmt in ("json", "csv"):
        export = client.post("/practice/export", json={"format": fmt})
        parsed = preview(export.content, f"bank.{fmt}")
        assert not parsed["errors"]
        assert {row["question"] for row in parsed["questions"]} == {"Edited?", "Second?"}
        assert all(row["correct_answer"] == "" for row in parsed["questions"])
        token = repo.stage_import(f"bank.{fmt}", "bank", parsed["questions"])
        assert repo.commit_import(token) == {"created": 0, "duplicates": 2, "total": 2}
    token = repo.stage_import("exam.md", "bank", payload)
    assert repo.commit_import(token) == {"created": 1, "duplicates": 1, "total": 2}


@pytest.mark.parametrize(
    ("kind", "options", "answer", "expected"),
    [
        ("single_choice", ["B", "A", "AB", "O"], "A", "A"),
        ("single_choice", ["B", "A", "AB", "O"], "a", "A"),
        ("multi_choice", ["B", "A", "AB", "O"], "B", "B"),
        # Several keys without a separator are keys too.
        ("multi_choice", ["AB", "BC", "AC", "BD"], "AB", "A,B"),
        ("multi_choice", ["AB", "BC", "AC", "BD"], "BD", "B,D"),
        # Text that does not name keys still finds its option.
        ("single_choice", ["B", "A", "AB", "O"], "AB", "C"),
        ("single_choice", ["b", "a", "c", "d"], "a", "A"),
        ("multi_choice", ["Aa", "AB", "aa", "BB"], "BB", "D"),
        ("multi_choice", [".", ",", ";", "?"], ",", "B"),
    ],
)
def test_answer_keys_win_over_matching_option_text(kind, options, answer, expected):
    row = normalize_question(
        {"question": "Q?", "question_type": kind, "options": options, "answer": answer}
    )
    assert row["correct_answer"] == expected


def test_duplicate_preview_ignores_multi_choice_order_but_not_membership(bank):
    store, _, client = bank
    ids = []
    for idx, answer in enumerate(("A,C", "C,A", "B,C", "A,unknown")):
        row = seed(
            store,
            question_id=f"multi-{idx}",
            question_type="multi_choice",
            options={"A": "one", "B": "two", "C": "three"},
            correct_answer=answer,
        )
        ids.append(row["id"])
    (group,) = client.post(DUPLICATES + "/preview", json={}).json()
    assert [card["id"] for card in group["cards"]] == ids[:2]


def test_similar_preview_is_opt_in_and_revalidates_both_cards(bank, monkeypatch):
    from deeptutor.services.embedding.client import EmbeddingClient

    store, _, client = bank
    one = seed(store, question="What is the sum of two and two?")
    two = seed(store, question_id="two", question="Add two to two.")
    seed(store, question_id="other", question="Different answer", correct_answer="A")
    seed(store, question_id="different", question="A dissimilar question")
    calls = []

    async def embed(self, texts):
        calls.append(texts)
        return [[0.0, 1.0] if t.startswith("A dissimilar") else [1.0, 0.0] for t in texts]

    monkeypatch.setattr(EmbeddingClient, "__init__", lambda self: None)
    monkeypatch.setattr(EmbeddingClient, "embed", embed)
    assert client.post(DUPLICATES + "/preview", json={}).json() == []
    url = DUPLICATES + "/preview?similar=true"
    assert client.post(url, json={"search": "Add two"}).json() == []
    assert not calls
    (group,) = client.post(url, json={}).json()
    assert calls == [[one["question"], two["question"], "A dissimilar question"]]
    assert group["similarity"] == 1.0
    assert [c["question"] for c in group["cards"]] == [one["question"], two["question"]]
    archive = DUPLICATES + "/archive"
    payload = {"scope": {}, "token": group["token"], "entry_ids": [one["id"]], "keep_id": two["id"]}
    assert client.get(DUPLICATES + "/archived").json() == []
    assert client.post(archive, json={**payload, "keep_id": one["id"]}).status_code == 409
    assert (
        client.post(archive, json={**payload, "entry_ids": [one["id"], two["id"]]}).status_code
        == 409
    )
    seed(store, question_id="two", question="Two plus two?")
    assert client.post(archive, json=payload).status_code == 409
    (new,) = client.post(url, json={}).json()
    assert client.post(archive, json={**payload, "token": new["token"]}).status_code == 200
    assert len(calls) == 2
    assert [c["id"] for c in client.get(DUPLICATES + "/archived").json()] == [one["id"]]


def test_similar_preview_bounds_scope_and_fails_closed(bank, monkeypatch):
    from deeptutor.services.embedding.client import EmbeddingClient

    store, _, client = bank
    seed(store)
    seed(store, question_id="another", question="Compute 2+2")
    monkeypatch.setattr(EmbeddingClient, "__init__", lambda self: None)

    async def invalid(self, texts):
        return [[1.0], [float("nan")]]

    monkeypatch.setattr(EmbeddingClient, "embed", invalid)
    url = DUPLICATES + "/preview?similar=true"
    assert client.post(url, json={}).status_code == 422
    monkeypatch.setattr(practice.duplicates, "_MAX_SIMILAR", 1)
    assert "Narrow" in client.post(url, json={}).json()["detail"]
    assert client.get(DUPLICATES + "/archived").json() == []


@pytest.mark.parametrize(
    "mode",
    [
        "partial",
        "stale",
        "changed",
        "low",
        "offline",
        "empty",
        "other",
        "voided",
        "hidden",
        "evidence",
        "objective",
    ],
)
def test_mastery_feedback_is_explicit_scoped_and_read_only(bank, monkeypatch, mode):
    from deeptutor.learning import semantic_assessment as semantic

    store, repo, client = bank
    entry = seed(
        store,
        question="Why is there a gradient?",
        correct_answer="Protons move outward.",
        options={},
        question_type="short_answer",
        mastery_path_id="path",
        source="book" if mode == "other" else "mastery_path",
        assessment_type="qualitative" if mode == "evidence" else "quiz",
        result="voided" if mode == "voided" else "partial",
    )
    eid = entry["id"]
    if mode == "hidden":
        with repo.connect() as conn:
            conn.execute("UPDATE notebook_entries SET duplicate_archived_at=1 WHERE id=?", (eid,))
    if mode == "objective":
        eid = seed(
            store,
            question_id="choice",
            mastery_path_id="path",
            source="mastery_path",
            assessment_type="quiz",
        )["id"]
    before = repo.state(eid)
    asked = []

    async def judge(config, items):
        asked.extend(items)
        if mode == "offline":
            raise semantic.AssessmentUnavailable("private provider detail")
        if mode == "changed":
            repo.review(eid, "other_review_00001", before["version"], "hard", "another answer")
        return {
            "review": semantic.Verdict(
                result="partial",
                confidence=0.1 if mode == "low" else 0.95,
                feedback="Good start",
                missing="Give the direction",
                reference_answer="private",
            )
        }

    monkeypatch.setattr(semantic, "judge_answers", judge)
    url = f"/practice/questions/{eid}"
    answer = "   " if mode == "empty" else "Protons move"
    assert client.post(url + "/check", json={"answer": answer}).status_code in (200, 404)
    assert not asked
    response = client.post(
        url + "/feedback",
        json={"answer": answer, "version": before["version"] + int(mode == "stale")},
    )
    expected = {"partial": 200, "hidden": 404, "changed": 409, "stale": 409, "offline": 503}.get(
        mode, 422
    )
    assert response.status_code == expected, response.text
    if mode == "partial":
        assert response.json() == {
            "result": "partial",
            "feedback": "Good start",
            "missing": "Give the direction",
        }
    assert "private" not in response.text
    if mode in ("partial", "low", "offline", "changed"):
        assert asked == [
            {
                "question_id": "review",
                "prompt": entry["question"],
                "expected_answer": entry["correct_answer"],
                "answer": answer,
            }
        ]
    else:
        assert not asked
    if mode != "changed":
        assert repo.state(eid) == before


@pytest.mark.parametrize("fmt", ["json", "csv", "xlsx"])
def test_restore_exported_results_is_opt_in_and_idempotent(bank, fmt):
    store, repo, client = bank
    first = seed(store)
    seed(
        store,
        question_id="q2",
        question="Four?",
        user_answer="B",
        result="correct",
        is_correct=True,
    )
    seed(store, question_id="q3", question="Pending?", user_answer="", result="ungraded")
    with repo.connect() as conn:
        conn.execute("UPDATE notebook_entries SET resolved=1 WHERE id=?", (first["id"],))
    data = client.post("/practice/export", json={"format": fmt}).content
    response = client.post(
        "/practice/import/preview",
        files={"file": ("backup." + fmt, data)},
        data={"target": "restore"},
    )
    staged = response.json()
    assert not staged["errors"], staged

    def commit(token):
        return client.post("/practice/import/commit", json={"token": token}).json()

    result = commit(staged["token"])
    assert result["created"] == 3 and result == commit(staged["token"])
    with repo.connect() as conn:
        rows = {
            r["question"]: r
            for r in conn.execute(
                "SELECT * FROM notebook_entries WHERE origin_type='external_import'"
            )
        }
        wrong = rows["2 + 2?"]
        assert wrong["resolved"] and wrong["user_answer"] == "A" and wrong["result"] == "incorrect"
        assert wrong["created_at"] == pytest.approx(first["created_at"], abs=0.001, rel=0)
        assert rows["Four?"]["is_correct"] and rows["Four?"]["result"] == "correct"
        assert rows["Pending?"]["result"] == "ungraded"
        assert (
            conn.execute(
                "SELECT count(*) FROM practice_review_state WHERE entry_id IN (?,?)",
                (rows["Four?"]["id"], rows["Pending?"]["id"]),
            ).fetchone()[0]
            == 0
        )
        conn.execute("UPDATE notebook_entries SET resolved=0 WHERE id=?", (wrong["id"],))
    staged = client.post(
        "/practice/import/preview",
        files={"file": ("backup." + fmt, data)},
        data={"target": "restore"},
    ).json()
    assert commit(staged["token"])["duplicates"] == 3
    with repo.connect() as conn:
        assert not conn.execute(
            "SELECT resolved FROM notebook_entries WHERE id=?", (wrong["id"],)
        ).fetchone()[0]


@pytest.mark.parametrize(
    "overrides",
    [{"created_at": "NaN"}, {"result": "incorrect"}, {"resolved": "maybe"}, {"created_at": 1e80}],
)
def test_restore_refuses_invalid_grades_without_changing_standard_import(bank, overrides):
    _, repo, client = bank
    data = json.dumps(
        [
            {
                "question": "A?",
                "correct_answer": "Yes",
                "is_correct": True,
                "result": "correct",
                "resolved": True,
                "created_at": 1700000000,
                **overrides,
            }
        ]
    )
    files = {"file": ("questions.json", data)}
    bad = client.post("/practice/import/preview", files=files, data={"target": "restore"}).json()
    assert bad["errors"] and not bad["token"]
    good = client.post("/practice/import/preview", files=files).json()
    assert (
        client.post("/practice/import/commit", json={"token": good["token"]}).json()["created"] == 1
    )
    with repo.connect() as conn:
        row = conn.execute("SELECT result,is_correct,resolved FROM notebook_entries").fetchone()
        assert tuple(row) == ("ungraded", 0, 0)
