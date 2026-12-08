"""Question bank export (#3373): files the import endpoint can read back."""

import asyncio
import csv
import io

from fastapi import FastAPI
from fastapi.testclient import TestClient
from openpyxl import load_workbook
import pytest

from deeptutor.api.routers import practice, question_notebook
from deeptutor.services.practice.importing import preview
from deeptutor.services.session.sqlite_store import SQLiteSessionStore


@pytest.fixture
def bank(tmp_path, monkeypatch):
    store = SQLiteSessionStore(tmp_path / "export.db")
    for module in (practice, question_notebook):
        monkeypatch.setattr(module, "get_sqlite_session_store", lambda: store)
    app = FastAPI()
    app.include_router(question_notebook.router, prefix="/bank")
    with TestClient(app) as client:
        yield store, client


def seed(store, *items, category=""):
    """Add entries the way the question generator stores them; return their ids."""

    async def run():
        await store.ensure_notebook_session("lesson", "Lesson")
        await store.upsert_notebook_entries("lesson", list(items))
        created = await store.create_category(category) if category else None
        ids = []
        for item in items:
            entry = await store.find_notebook_entry("lesson", item["question_id"])
            ids.append(entry["id"])
            if created:
                await store.add_entry_to_category(entry["id"], created["id"])
        return ids

    return asyncio.run(run())


GENERATED = [
    {
        "question_id": "choice1",
        "question": "Which is prime? $p$",
        "question_type": "choice",
        "options": {"A": "4", "B": "5", "C": "6", "D": "8"},
        "correct_answer": "B",
        "explanation": "5 has no divisors but 1 and itself.",
        "user_answer": "A",
        "is_correct": False,
    },
    {
        "question_id": "concept1",
        "question": "The derivative of $x^2$ is $2x$.",
        "question_type": "concept",
        "options": {},
        "correct_answer": "true",
        "user_answer": "true",
        "is_correct": True,
    },
    {
        "question_id": "blank1",
        "question": "水的化学式是 ____。",
        "question_type": "fill_in_blank",
        "options": {},
        "correct_answer": "H2O",
    },
    {
        "question_id": "written1",
        "question": "Explain $\\frac{d}{dx}\\sin x$.",
        "question_type": "written",
        "options": {},
        "correct_answer": "=cos x, by the limit definition",
        "difficulty": "hard",
    },
]


def reimport(content: bytes, filename: str) -> dict:
    return preview(content, filename)


@pytest.mark.parametrize("fmt", ["csv", "xlsx"])
def test_exported_generator_questions_import_back_unchanged(bank, fmt):
    store, client = bank
    seed(store, *GENERATED, category="Calculus")

    response = client.get("/bank/entries/export", params={"format": fmt})

    assert response.status_code == 200
    assert f'filename="question-bank.{fmt}"' in response.headers["content-disposition"]
    parsed = reimport(response.content, f"question-bank.{fmt}")
    assert parsed["errors"] == []
    by_question = {q["question"]: q for q in parsed["questions"]}
    choice = by_question["Which is prime? $p$"]
    assert choice["question_type"] == "single_choice"
    assert choice["options"] == {"A": "4", "B": "5", "C": "6", "D": "8"}
    assert choice["correct_answer"] == "B"
    assert choice["explanation"] == "5 has no divisors but 1 and itself."
    assert choice["user_answer"] == "A"
    assert choice["tags"] == ["Calculus"]
    assert by_question["The derivative of $x^2$ is $2x$."]["question_type"] == "true_false"
    assert by_question["The derivative of $x^2$ is $2x$."]["correct_answer"] == "T"
    assert by_question["水的化学式是 ____。"]["question_type"] == "fill_blank"
    written = by_question["Explain $\\frac{d}{dx}\\sin x$."]
    assert written["question_type"] == "short_answer"
    assert written["correct_answer"] == "=cos x, by the limit definition"
    assert written["difficulty"] == "hard"


def test_multi_key_choice_answer_exports_as_multi_choice(bank):
    store, client = bank
    seed(
        store,
        {
            "question_id": "multi",
            "question": "Pick the primes",
            "question_type": "choice",
            "options": {"A": "2", "B": "3", "C": "4"},
            "correct_answer": "A,B",
        },
    )

    response = client.get("/bank/entries/export", params={"format": "csv"})

    (question,) = reimport(response.content, "question-bank.csv")["questions"]
    assert question["question_type"] == "multi_choice"
    assert question["correct_answer"] == "A,B"


def test_xlsx_keeps_a_leading_equals_sign_as_text_not_a_formula(bank):
    store, client = bank
    seed(store, GENERATED[3])

    response = client.get("/bank/entries/export", params={"format": "xlsx"})

    sheet = load_workbook(io.BytesIO(response.content)).active
    cells = [cell for row in sheet.iter_rows() for cell in row]
    assert not any(cell.data_type == "f" for cell in cells)
    assert "=cos x, by the limit definition" in [cell.value for cell in cells]


def test_csv_carries_review_columns_the_importer_ignores(bank):
    store, client = bank
    seed(store, GENERATED[0])

    response = client.get("/bank/entries/export", params={"format": "csv"})

    rows = list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"))))
    assert rows[0]["is_correct"] == "false"
    assert rows[0]["resolved"] == "false"
    assert rows[0]["created_at"].endswith("Z")


def test_ids_export_only_the_selected_entries(bank):
    store, client = bank
    ids = seed(store, *GENERATED)

    response = client.get(
        "/bank/entries/export", params={"format": "csv", "ids": f"{ids[0]},{ids[2]}"}
    )

    questions = {q["question"] for q in reimport(response.content, "q.csv")["questions"]}
    assert questions == {"Which is prime? $p$", "水的化学式是 ____。"}


def test_filters_match_the_list_endpoint(bank):
    store, client = bank
    seed(store, *GENERATED)

    response = client.get("/bank/entries/export", params={"format": "csv", "is_correct": "true"})

    questions = [q["question"] for q in reimport(response.content, "q.csv")["questions"]]
    assert questions == ["The derivative of $x^2$ is $2x$."]


def test_export_reads_every_page_of_a_large_bank(bank):
    store, client = bank
    seed(
        store,
        *(
            {
                "question_id": f"q{n}",
                "question": f"Question {n}",
                "question_type": "short_answer",
                "options": {},
                "correct_answer": str(n),
            }
            for n in range(205)
        ),
    )

    response = client.get("/bank/entries/export", params={"format": "csv"})

    assert len(reimport(response.content, "q.csv")["questions"]) == 205


def test_export_over_the_limit_asks_to_narrow_the_filter(bank, monkeypatch):
    store, client = bank
    monkeypatch.setattr(question_notebook, "EXPORT_LIMIT", 2)
    seed(store, *GENERATED[:3])

    response = client.get("/bank/entries/export", params={"format": "csv"})

    assert response.status_code == 422
    assert "narrow the filter" in response.json()["detail"]


def test_selection_over_the_limit_is_rejected(bank, monkeypatch):
    _, client = bank
    monkeypatch.setattr(question_notebook, "EXPORT_SELECTION_LIMIT", 2)

    response = client.get("/bank/entries/export", params={"format": "csv", "ids": "1,2,3"})

    assert response.status_code == 422
    assert "selected questions" in response.json()["detail"]


def test_markdown_lists_each_question_with_options_and_answer(bank):
    store, client = bank
    seed(store, GENERATED[0], category="Calculus")

    response = client.get("/bank/entries/export", params={"format": "md"})

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/markdown")
    text = response.text
    assert "Which is prime? $p$" in text
    assert "- **B.** 5" in text
    assert "**Answer:** B" in text
    assert "5 has no divisors but 1 and itself." in text
    assert "Calculus" in text


def test_empty_bank_exports_a_header_only_csv(bank):
    _, client = bank

    response = client.get("/bank/entries/export", params={"format": "csv"})

    rows = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))
    assert rows[0][0] == "question"
    assert len(rows) == 1


def test_unknown_format_is_rejected(bank):
    _, client = bank

    response = client.get("/bank/entries/export", params={"format": "pdf"})

    assert response.status_code == 422
