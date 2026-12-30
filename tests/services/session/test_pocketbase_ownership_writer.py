"""Exercise the new-session writer without an application or a configured server."""

from contextlib import contextmanager
from contextvars import Context
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
import time
from unittest.mock import Mock

import httpx
import pytest

from deeptutor.multi_user.context import reset_current_user, set_current_user
from deeptutor.multi_user.models import CurrentUser, UserScope
from deeptutor.services.session.pocketbase_ownership_schema import add_ownership_relations
from deeptutor.services.session.pocketbase_ownership_writer import write_new_session_turn
from deeptutor.services.workspace.context import WorkspaceScope, workspace_context


def _request(http, method, path, **kwargs):
    response = http.request(method, path, **kwargs)
    assert not response.is_error, (method, path, response.status_code, response.text)
    return response.json()


def _provision(http, client):
    fields = {
        "sessions": {
            "text": "session_id user_id title status",
            "json": "preferences_json",
            "number": "deleted_at session_created_at session_updated_at",
        },
        "messages": {
            "text": "session_id role content capability",
            "number": "msg_created_at",
        },
        "turns": {
            "text": "turn_id session_id capability status owner_id assistant_message_id",
            "number": "turn_created_at turn_updated_at state_version",
        },
        "turn_events": {
            "text": "turn_id session_id type content",
            "number": "seq event_timestamp",
            "json": "metadata_json",
        },
    }
    indexes = {
        "turns": [
            "CREATE UNIQUE INDEX idx_turns_turn_id ON turns (turn_id)",
            "CREATE UNIQUE INDEX idx_turns_one_active_session ON turns (session_id) "
            "WHERE status = 'queued' OR status = 'running' OR status = 'waiting_input'",
            "CREATE UNIQUE INDEX idx_turns_assistant_message ON turns (assistant_message_id) "
            "WHERE assistant_message_id != ''",
        ],
        "turn_events": [
            "CREATE UNIQUE INDEX idx_turn_events_turn_seq ON turn_events (turn_id, seq)"
        ],
    }
    for collection, types in fields.items():
        _request(
            http,
            "POST",
            "/api/collections",
            json={
                "name": collection,
                "type": "base",
                "schema": [
                    {
                        "name": field,
                        "type": kind,
                        **({"options": {"maxSize": 1_000_000}} if kind == "json" else {}),
                    }
                    for kind, names in types.items()
                    for field in names.split()
                ],
                "indexes": indexes.get(collection, []),
            },
        )
    add_ownership_relations(client)


@pytest.fixture
def isolated_pocketbase(tmp_path):
    configured = os.environ.get("DEEPTUTOR_TEST_POCKETBASE")
    if not configured:
        pytest.skip("requires an explicit PocketBase 0.22 test binary")
    from pocketbase import PocketBase

    source = Path(configured).resolve(strict=True)
    # Hooks/migrations can be discovered beside the executable; copy only the binary.
    binary_dir = tmp_path / "bin"
    binary_dir.mkdir()
    executable = str(shutil.copy2(source, binary_dir / "pocketbase"))
    isolated = {"cwd": tmp_path, "env": {}}
    version = subprocess.run(
        [executable, "--version"],
        **isolated,
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert re.search(r"\bv?0\.22\.\d+\b", version.stdout), version.stdout

    admin = f"test-{secrets.token_hex(8)}@example.invalid"
    password = secrets.token_hex(16)
    data_dir = ["--dir", str(tmp_path / "pb_data")]
    for args in (["migrate", "up"], ["admin", "create", admin, password]):
        subprocess.run(
            [executable, *args, *data_dir], **isolated, check=True, capture_output=True, timeout=30
        )
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        address = f"127.0.0.1:{sock.getsockname()[1]}"

    log_path = tmp_path / "server.log"
    with log_path.open("w") as log:
        server = subprocess.Popen(
            [executable, "serve", "--http", address, *data_dir],
            **isolated,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            # No request (including auth) unless this subprocess reported startup.
            for _ in range(200):
                if server.poll() is not None:
                    pytest.fail(f"PocketBase exited before startup: {log_path.read_text()}")
                if f"Server started at http://{address}" in log_path.read_text():
                    break
                time.sleep(0.05)
            else:
                pytest.fail(f"PocketBase did not start: {log_path.read_text()}")

            url = f"http://{address}"
            with httpx.Client(base_url=url, trust_env=False, timeout=10) as http:
                auth = _request(
                    http,
                    "POST",
                    "/api/admins/auth-with-password",
                    json={"identity": admin, "password": password},
                )
                http.headers["Authorization"] = auth["token"]
                client = PocketBase(url, trust_env=False, timeout=10)
                client.auth_store.save(auth["token"])
                try:
                    _provision(http, client)
                    yield http, client
                finally:
                    client.http_client.close()
        finally:
            server.terminate()
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=10)


@contextmanager
def _authenticated_scope(tmp_path, *, owner="alice", workspace="alpha", archived=False):
    root = tmp_path / owner
    token = set_current_user(CurrentUser(owner, owner, "user", UserScope("user", owner, root)))
    try:
        with workspace_context(WorkspaceScope(workspace, root, root / workspace, archived)):
            yield
    finally:
        reset_current_user(token)


def _write(client):
    write_new_session_turn(
        client,
        session_id="shared",
        turn_id="first",
        user_content="question",
        assistant_content="answer",
        event_metadata={"sample": "output"},
        worker_id="worker-42",
    )


def test_real_new_session_turn_binds_only_new_records(isolated_pocketbase, tmp_path):
    http, client = isolated_pocketbase

    def create(collection, **data):
        return _request(http, "POST", f"/api/collections/{collection}/records", json=data)

    def related(collection, expression):
        return _request(
            http, "GET", f"/api/collections/{collection}/records", params={"filter": expression}
        )["items"]

    # Same text ID in two other scopes; no authority to claim either parent or child.
    previous = []
    for owner, workspace in (("bob", "alpha"), ("alice", "beta")):
        parent = create(
            "sessions",
            session_id="shared",
            user_id=owner,
            preferences_json={"workspace_id": workspace},
        )
        previous.append(("sessions", parent))
        previous.append(
            (
                "messages",
                create("messages", session_id="shared", role="assistant", session_ref=parent["id"]),
            )
        )
    previous.extend(
        [
            ("messages", create("messages", session_id="shared", role="assistant")),
            ("turns", create("turns", session_id="shared", turn_id="retired")),
            ("turn_events", create("turn_events", session_id="shared", turn_id="first", seq=2)),
        ]
    )

    with _authenticated_scope(tmp_path):
        _write(client)

    [session] = related(
        "sessions",
        'session_id="shared" && user_id="alice" && preferences_json.workspace_id="alpha"',
    )
    sid = session["id"]
    messages = related("messages", f'session_ref="{sid}"')
    assert {(row["role"], row["content"]) for row in messages} == {
        ("user", "question"),
        ("assistant", "answer"),
    }
    assert len(messages) == 2
    [assistant] = [row for row in messages if row["role"] == "assistant"]
    [turn] = related("turns", f'session_ref="{sid}"')
    assert (turn["turn_id"], turn["session_id"], turn["owner_id"]) == (
        "first",
        "shared",
        "worker-42",
    )
    assert turn["assistant_message_id"] == assistant["id"]
    [event] = related("turn_events", f'turn_ref="{turn["id"]}"')
    assert (event["turn_id"], event["session_id"], event["seq"], event["type"]) == (
        "first",
        "shared",
        1,
        "result",
    )
    assert event["metadata_json"] == {"sample": "output"}
    for collection, before in previous:
        assert (
            _request(http, "GET", f"/api/collections/{collection}/records/{before['id']}") == before
        )


@pytest.mark.parametrize("workspace", ["alpha", ""])
def test_real_writer_rejects_existing_same_scope_sessions(isolated_pocketbase, tmp_path, workspace):
    http, client = isolated_pocketbase
    path = "/api/collections/sessions/records"
    # A recycled parent alone is not a new session; in a named workspace also
    # cover duplicate matches, rather than adopting the first result.
    base = {
        "session_id": "shared",
        "user_id": "alice",
        **({"preferences_json": {"workspace_id": workspace}} if workspace else {}),
    }
    recycled = _request(http, "POST", path, json={**base, "deleted_at": 1})
    if workspace:
        _request(http, "POST", path, json=base)

    with _authenticated_scope(tmp_path, workspace=workspace):
        with pytest.raises(ValueError, match="Session ID already exists"):
            _write(client)

    assert _request(http, "GET", f"{path}/{recycled['id']}") == recycled
    assert _request(http, "GET", path)["totalItems"] == (2 if workspace else 1)
    assert _request(http, "GET", "/api/collections/messages/records")["items"] == []


@pytest.mark.parametrize(
    ("change", "rejected_collection", "expected_events"),
    [
        ("deleted session", "sessions", 0),
        ("moved session", "sessions", 0),
        ("changed turn parent", "turns", 0),
        ("changed assistant parent", "messages", 1),
        ("unbound assistant", "messages", 1),
        ("wrong assistant role", "messages", 1),
    ],
)
def test_real_writer_revalidates_the_native_records_before_event_and_link(
    isolated_pocketbase, tmp_path, change, rejected_collection, expected_events
):
    http, client = isolated_pocketbase
    other = _request(
        http,
        "POST",
        "/api/collections/sessions/records",
        json={
            "session_id": "shared",
            "user_id": "bob",
            "preferences_json": {"workspace_id": "alpha"},
        },
    )

    def change_after_create(response, row, config):
        # Fixture-only changes between requests: check detection of persisted
        # divergence, not production concurrency or atomicity.
        if config["method"] != "POST" or response.is_error:
            return row
        if response.request.url.path == "/api/collections/turns/records":
            session = f"/api/collections/sessions/records/{row['session_ref']}"
            if change == "deleted session":
                _request(http, "PATCH", session, json={"deleted_at": 1})
            elif change == "moved session":
                _request(
                    http, "PATCH", session, json={"preferences_json": {"workspace_id": "beta"}}
                )
            elif change == "changed turn parent":
                _request(
                    http,
                    "PATCH",
                    f"{response.request.url.path}/{row['id']}",
                    json={"session_ref": other["id"]},
                )
        if (
            response.request.url.path == "/api/collections/messages/records"
            and row["role"] == "assistant"
        ):
            invalid = {
                "changed assistant parent": {"session_ref": other["id"]},
                "unbound assistant": {"session_ref": ""},
                "wrong assistant role": {"role": "user"},
            }[change]
            _request(http, "PATCH", f"{response.request.url.path}/{row['id']}", json=invalid)
        return row

    client.after_send = change_after_create
    with _authenticated_scope(tmp_path):
        with pytest.raises(ValueError, match=f"Cannot verify {rejected_collection} binding"):
            _write(client)

    [turn] = _request(http, "GET", "/api/collections/turns/records")["items"]
    assert turn["assistant_message_id"] == ""
    assert (
        _request(http, "GET", "/api/collections/turn_events/records")["totalItems"]
        == expected_events
    )
    assert _request(http, "GET", f"/api/collections/sessions/records/{other['id']}") == other


@pytest.mark.parametrize("scope", ["anonymous", "archived", "foreign", "unauthenticated client"])
def test_writer_checks_authenticated_writable_scope_before_any_request(tmp_path, scope):
    client = Mock()
    client.auth_store.token = "" if scope == "unauthenticated client" else "configured"
    with (
        _authenticated_scope(tmp_path, archived=scope == "archived"),
        pytest.raises(ValueError, match="authenticated account and writable workspace"),
    ):
        if scope == "anonymous":
            Context().run(_write, client)
        elif scope == "foreign":
            root = tmp_path / "bob"
            with workspace_context(WorkspaceScope("alpha", root, root / "alpha")):
                _write(client)
        else:
            _write(client)
    client.send.assert_not_called()
