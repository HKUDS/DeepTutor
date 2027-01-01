"""``--format`` takes only the documented values."""

from __future__ import annotations

import pytest
from typer.testing import CliRunner

from deeptutor_cli.main import app

runner = CliRunner()


@pytest.mark.parametrize(
    "arguments",
    [
        ["run", "chat", "hello"],
        ["session", "show", "missing"],
        ["notebook", "show", "missing"],
        ["kb", "list"],
        ["kb", "search", "missing", "query"],
        ["kb", "eval", "missing", "--dataset", "missing.jsonl"],
        ["kb", "eval-diff", "before.json", "after.json"],
    ],
)
def test_unknown_format_is_rejected(arguments: list[str]) -> None:
    result = runner.invoke(app, [*arguments, "--format", "xml"])
    assert result.exit_code == 2
