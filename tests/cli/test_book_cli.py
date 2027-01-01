from __future__ import annotations

import pytest
from typer.testing import CliRunner

from deeptutor_cli.main import app

runner = CliRunner()


class _FakeEngine:
    def load_book(self, book_id: str) -> object | None:
        return object() if book_id == "book-1" else None

    def kb_drift_report(self, book_id: str) -> dict:
        return {"book_id": book_id, "has_drift": False}

    def log_health(self, book_id: str) -> dict:
        return {"book_id": book_id, "total_entries": 0}


@pytest.mark.parametrize(("book_id", "exit_code"), [("book-1", 0), ("missing", 1)])
def test_book_health_exit_code(monkeypatch, book_id: str, exit_code: int) -> None:
    monkeypatch.setattr("deeptutor.book.get_book_engine", _FakeEngine)

    result = runner.invoke(app, ["book", "health", book_id])

    assert result.exit_code == exit_code, result.output
    if exit_code:
        assert result.stdout == ""
        assert "Book missing not found." in result.stderr
