from __future__ import annotations

from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from deeptutor.api.routers import auth, unified_ws
from deeptutor.services.session.protocol import (
    ActiveTurnConflict,
    ResearchOutlineActive,
    ResearchOutlineRejected,
)


class _Turns:
    def __init__(self) -> None:
        self.cancelled: list[tuple[str, str]] = []

    async def cancel_turn_and_wait(self, turn_id: str, *, command_id: str) -> bool:
        self.cancelled.append((turn_id, command_id))
        return True

    async def check_active_turn(self, _session_id: str) -> dict[str, str]:
        return {"turn_id": "turn-1", "status": "recovering", "owner_id": "worker-b"}


@pytest.fixture
def protocol_client(monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, _Turns]:
    turns = _Turns()

    async def allow(_ws):
        return None

    monkeypatch.setattr(auth, "ws_require_auth", allow)
    app = FastAPI()
    app.state.application_container = SimpleNamespace(turns=turns)
    app.include_router(unified_ws.router)
    return TestClient(app), turns


def test_ws_rejects_missing_and_future_protocol_versions(protocol_client) -> None:
    client, _turns = protocol_client
    with client.websocket_connect("/ws") as socket:
        socket.send_json({"type": "ping"})
        missing = socket.receive_json()
        socket.send_json({"type": "ping", "protocol_version": "3.0"})
        future = socket.receive_json()

    for frame in (missing, future):
        assert frame == {
            "type": "protocol_error",
            "error_code": "unsupported_protocol_version",
            "message": "Unsupported or missing protocol_version; expected 2.0.",
            "retryable": False,
            "session_id": "",
            "turn_id": "",
            "protocol_version": "2.0",
        }


def test_ws_versions_heartbeats_active_state_and_command_ack(protocol_client) -> None:
    client, turns = protocol_client
    with client.websocket_connect("/ws") as socket:
        socket.send_json({"type": "ping", "protocol_version": "2.0"})
        assert socket.receive_json() == {"type": "pong", "protocol_version": "2.0"}

        socket.send_json(
            {
                "type": "check_active_turn",
                "session_id": "session-1",
                "protocol_version": "2.0",
            }
        )
        assert socket.receive_json() == {
            "type": "active_turn_info",
            "turn_id": "turn-1",
            "status": "recovering",
            "owner_id": "worker-b",
            "protocol_version": "2.0",
        }

        socket.send_json(
            {
                "type": "cancel_turn",
                "turn_id": "turn-1",
                "command_id": "cancel-1",
                "protocol_version": "2.0",
            }
        )
        assert socket.receive_json() == {
            "type": "command_ack",
            "command_id": "cancel-1",
            "command_type": "cancel_turn",
            "accepted": True,
            "turn_id": "turn-1",
            "error_code": "",
            "message": "",
            "protocol_version": "2.0",
        }

    assert turns.cancelled == [("turn-1", "cancel-1")]


def test_ws_requires_command_ids_for_retryable_mutations(protocol_client) -> None:
    client, turns = protocol_client
    with client.websocket_connect("/ws") as socket:
        socket.send_json(
            {
                "type": "cancel_turn",
                "turn_id": "turn-1",
                "protocol_version": "2.0",
            }
        )
        frame = socket.receive_json()

    assert frame["type"] == "protocol_error"
    assert frame["error_code"] == "invalid_command"
    assert frame["protocol_version"] == "2.0"
    assert turns.cancelled == []


@pytest.mark.parametrize("selected", [False, True])
def test_ws_reports_missing_llm_access(protocol_client, monkeypatch, tmp_path, selected):
    from deeptutor.multi_user.context import set_current_user
    from deeptutor.multi_user.models import CurrentUser, UserScope
    from deeptutor.services.session.sqlite_store import SQLiteSessionStore
    from deeptutor.services.session.turn_runtime import TurnRuntimeManager

    client, turns = protocol_client
    runtime = TurnRuntimeManager(SQLiteSessionStore(tmp_path / "chat.db"))
    monkeypatch.setattr(turns, "start_turn", runtime.start_turn, raising=False)

    async def authenticate(_ws):
        return set_current_user(
            CurrentUser(
                id="learner",
                username="learner",
                role="user",
                scope=UserScope(kind="user", user_id="learner", root=tmp_path),
            )
        )

    monkeypatch.setattr(auth, "ws_require_auth", authenticate)
    monkeypatch.setattr(
        "deeptutor.multi_user.model_access.redacted_model_access",
        lambda _user_id: {"llm": []},
    )
    with client.websocket_connect("/ws") as socket:
        socket.send_json(
            {
                "type": "start_turn",
                "protocol_version": "2.0",
                "content": "Explain photosynthesis",
                "language": "en",
                "auto_route": False,
                **({"llm_selection": {"profile_id": "p", "model_id": "m"}} if selected else {}),
            }
        )
        frame = socket.receive_json()
        socket.send_json({"type": "ping", "protocol_version": "2.0"})
        assert socket.receive_json()["type"] == "pong"

    assert frame["type"] == "protocol_error"
    assert frame["error_code"] == "no_llm_access"
    assert frame["retryable"] is False
    assert "administrator" in frame["message"]


@pytest.mark.parametrize("identified", [False, True])
@pytest.mark.parametrize("hidden", [False, True])
@pytest.mark.parametrize("busy", [False, True])
def test_ws_names_the_refused_start_when_it_carried_an_id(
    protocol_client, identified, hidden, busy
) -> None:
    client, turns = protocol_client

    async def refuse(_payload):
        if busy:
            raise ActiveTurnConflict("Session is busy", turn_id="chat-turn")
        raise RuntimeError("Refused")

    turns.start_turn = refuse
    with client.websocket_connect("/ws") as socket:
        socket.send_json(
            {
                "type": "start_turn",
                "content": "Confirmed outline",
                "session_id": "session-1",
                **({"client_submission_id": "outline-1"} if identified else {}),
                "persist_user_message": not hidden,
                "protocol_version": "2.0",
            }
        )
        frame = socket.receive_json()

    # The code and empty turn_id are what existing clients settle a start on.
    assert (frame["error_code"], frame["turn_id"]) == ("start_turn_rejected", "")
    names = (
        "submission_id",
        "rejection_reason",
        "blocking_turn_id",
        "blocking_submission_id",
    )
    details = {name: frame[name] for name in names if name in frame}
    if not identified:
        assert details == {}
    else:
        assert details == {
            "submission_id": "outline-1",
            "rejection_reason": "active_turn_conflict" if busy else "",
            "blocking_turn_id": "chat-turn" if busy else "",
            "blocking_submission_id": "",
        }


@pytest.mark.parametrize(
    "error",
    [
        ResearchOutlineActive(submission_id="run-1", turn_id="turn-1"),
        ResearchOutlineRejected(
            "Refused",
            reason="research_outline_unconfirmed",
            submission_id="run-1",
            turn_id="turn-1",
        ),
    ],
)
def test_ws_keeps_the_refused_and_the_blocking_research_apart(protocol_client, error) -> None:
    client, turns = protocol_client

    async def refuse(_payload):
        raise error

    turns.start_turn = refuse
    with client.websocket_connect("/ws") as socket:
        socket.send_json(
            {
                "type": "start_turn",
                "content": "Confirmed outline",
                "capability": "deep_research",
                "session_id": "session-1",
                "client_submission_id": "run-2",
                "persist_user_message": False,
                "research_outline_message_id": 7,
                "protocol_version": "2.0",
            }
        )
        frame = socket.receive_json()

    assert (frame["error_code"], frame["turn_id"]) == ("start_turn_rejected", "")
    assert frame["submission_id"] == "run-2"
    assert frame["rejection_reason"] == error.rejection_reason
    assert (frame["blocking_submission_id"], frame["blocking_turn_id"]) == ("run-1", "turn-1")
