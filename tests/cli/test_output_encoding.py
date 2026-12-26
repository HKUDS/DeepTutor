"""CLI output that is piped or redirected on a legacy Windows code page."""

from __future__ import annotations

import io
import sys

import pytest

from deeptutor_cli import main as cli_main


def _code_page_stream() -> io.TextIOWrapper:
    """The stdout Windows gives a piped or redirected process on a cp1252 system."""
    return io.TextIOWrapper(io.BytesIO(), encoding="cp1252", errors="strict")


def test_redirected_output_replaces_text_outside_the_code_page(monkeypatch) -> None:
    """``deeptutor skill --help > file`` raised UnicodeEncodeError on cp1252 and
    exited 1, because the help held Chinese text. Model replies with CJK text
    or emoji failed the same way under ``deeptutor run``. The output keeps its
    code page and gets ``?`` for what it cannot represent, as ``deeptutor
    start`` does since #702."""
    import typer

    stdout = _code_page_stream()
    monkeypatch.setattr(sys, "stdout", stdout)
    monkeypatch.setattr(sys, "stderr", _code_page_stream())
    monkeypatch.setattr(sys, "argv", ["deeptutor"])
    # ``app()`` installs Typer's exception hook; restore it after the test.
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)

    reply = typer.Typer()

    @reply.command()
    def say() -> None:
        print("answer: 模型回复 ✓")

    monkeypatch.setattr(cli_main, "app", reply)

    with pytest.raises(SystemExit) as exit_info:
        cli_main.main()

    assert exit_info.value.code == 0
    stdout.flush()
    text = stdout.buffer.getvalue().decode("cp1252")
    assert text.startswith("answer: ")
    # Characters outside cp1252 were replaced, not fatal.
    assert "?" in text
