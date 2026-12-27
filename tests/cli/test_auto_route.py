"""CLI Auto flags for non-interactive ``deeptutor run``."""

from __future__ import annotations

import re

from typer.testing import CliRunner

from deeptutor.app import TurnRequest
from deeptutor_cli.common import build_turn_request
from deeptutor_cli.main import app

runner = CliRunner()


def _install_fake_runtime(monkeypatch, captured_requests: list[TurnRequest]) -> None:
    async def _start_turn(self, request):  # noqa: ANN001
        if isinstance(request, dict):
            request = TurnRequest(**request)
        captured_requests.append(request)
        return {"id": request.session_id or "session-1"}, {
            "id": "turn-1",
            "capability": request.capability,
        }

    async def _stream_turn(self, turn_id: str, after_seq: int = 0):  # noqa: ANN001
        yield {"type": "session", "turn_id": turn_id, "seq": after_seq}
        yield {
            "type": "done",
            "metadata": {
                "capability_route": {
                    "auto_routed": True,
                    "capability": "deep_question",
                    "outcome": "route",
                }
            },
        }

    monkeypatch.setattr("deeptutor.app.facade.DeepTutorApp.start_turn", _start_turn)
    monkeypatch.setattr("deeptutor.app.facade.DeepTutorApp.stream_turn", _stream_turn)


def test_build_turn_request_defaults_auto_off() -> None:
    request = build_turn_request(
        content="Please generate 3 quiz questions",
        capability="chat",
        session_id=None,
        tools=[],
        knowledge_bases=[],
        language="en",
        config_items=[],
        config_json=None,
        notebook_refs=[],
        history_refs=[],
    )
    assert request.auto_route is None
    assert request.allow_auto_route_confirm is False
    assert request.entry_kind == "cli"


def test_run_auto_route_and_yes_flags_are_passed(monkeypatch) -> None:
    captured: list[TurnRequest] = []
    _install_fake_runtime(monkeypatch, captured)

    result = runner.invoke(
        app,
        [
            "run",
            "chat",
            "write a deep research report on transformers",
            "--auto-route",
            "--yes",
            "--format",
            "json",
        ],
    )

    assert result.exit_code == 0, result.output
    assert captured[0].auto_route is True
    assert captured[0].allow_auto_route_confirm is True
    assert captured[0].entry_kind == "cli"


def test_run_without_auto_route_keeps_auto_omitted(monkeypatch) -> None:
    captured: list[TurnRequest] = []
    _install_fake_runtime(monkeypatch, captured)

    result = runner.invoke(
        app,
        ["run", "chat", "Please generate 3 quiz questions", "--format", "json"],
    )

    assert result.exit_code == 0, result.output
    assert captured[0].auto_route is None
    assert captured[0].allow_auto_route_confirm is False


def test_run_help_documents_auto_route_flags() -> None:
    result = runner.invoke(app, ["run", "--help"])
    assert result.exit_code == 0, result.output
    plain = re.sub(r"\x1b\[[0-9;]*m", "", result.output)
    assert "--auto-route" in plain
    assert "--yes" in plain


def test_run_rich_output_prints_executed_capability_when_auto_switches(monkeypatch) -> None:
    captured: list[TurnRequest] = []
    _install_fake_runtime(monkeypatch, captured)

    result = runner.invoke(
        app,
        ["run", "chat", "Please generate 3 quiz questions", "--auto-route"],
    )

    assert result.exit_code == 0, result.output
    assert "deep_question" in result.output
