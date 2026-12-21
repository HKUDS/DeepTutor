"""Opt-in native-turn transaction probe; no app or live PocketBase settings are loaded."""

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
from threading import Barrier
import time

import httpx
import pytest

# Only copied into a disposable, loopback-only PocketBase instance by this fixture.
_ROUTE = """
routerAdd("GET", "/probe/ready", (c) => c.json(200, { instance: "__PROBE_INSTANCE__" }));
routerAdd("POST", "/probe/atomic-turn", (c) => {
    const info = $apis.requestInfo(c);
    const { createNativeTurn } = require(__hooks + "/pocketbase_atomic_turn.js");
    const reply = createNativeTurn($app.dao(), {
        accountId: info.admin.id,
        workspaceId: "alpha",
    }, info.data, (tx, sessionRef) => {
        const leases = tx.findRecordsByFilter("probe_leases", "session_ref = {:ref}",
            "", 2, 0, { ref: sessionRef });
        return leases.length === 1 ? leases[0] : null;
    });
    return c.json(reply.status, reply.body);
}, $apis.requireAdminAuth());
"""


@pytest.fixture
def pocketbase(tmp_path):
    yield from serve_pocketbase(tmp_path)


def serve_pocketbase(tmp_path, *, deployment_hooks=None):
    configured = os.getenv("DEEPTUTOR_TEST_POCKETBASE")
    if not configured:
        pytest.skip("requires an explicitly selected PocketBase 0.22.46 binary")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    executable = str(shutil.copy2(Path(configured).resolve(strict=True), bin_dir / "pocketbase"))
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    instance = secrets.token_hex(16)
    (hooks / "probe.pb.js").write_text(
        _ROUTE.replace("__PROBE_INSTANCE__", instance), encoding="utf-8"
    )
    if deployment_hooks is None:
        module = Path(__file__).with_name("pocketbase_atomic_turn.js")
        shutil.copy2(module, hooks / module.name)
    else:
        shutil.copytree(deployment_hooks, hooks, dirs_exist_ok=True)
    for name in ("home", "deeptutor", "migrations", "public"):
        (tmp_path / name).mkdir()
    env = {
        "HOME": str(tmp_path / "home"),
        "DEEPTUTOR_HOME": str(tmp_path / "deeptutor"),
        "PATH": os.defpath,
    }
    cli = [
        executable,
        f"--dir={tmp_path / 'data'}",
        f"--hooksDir={hooks}",
        "--hooksWatch=false",
        "--hooksPool=4",
        "--automigrate=false",
        f"--migrationsDir={tmp_path / 'migrations'}",
        f"--publicDir={tmp_path / 'public'}",
    ]

    def run(*args):
        return subprocess.run(
            [*cli, *args],
            cwd=tmp_path,
            env=env,
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        )

    assert run("--version").stdout.strip() == "pocketbase version 0.22.46"
    email = f"test-{secrets.token_hex(8)}@example.invalid"
    password = secrets.token_hex(16)
    run("migrate", "up")
    run("admin", "create", email, password)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        address = f"127.0.0.1:{sock.getsockname()[1]}"
    log_path = tmp_path / "server.log"
    with log_path.open("w", encoding="utf-8") as log:
        server = subprocess.Popen(
            [*cli, "serve", "--http", address],
            cwd=tmp_path,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            with httpx.Client(base_url=f"http://{address}", trust_env=False, timeout=10) as http:
                # v0.22.46 prints its banner before binding. Require a per-instance
                # response before sending the synthetic admin credentials.
                for _ in range(200):
                    if server.poll() is not None:
                        pytest.fail(f"PocketBase exited before startup: {log_path.read_text()}")
                    if f"Server started at http://{address}" in log_path.read_text():
                        try:
                            ready = http.get("/probe/ready", timeout=0.2)
                        except (httpx.ConnectError, httpx.TimeoutException):
                            pass
                        else:
                            if ready.status_code == 200 and instance in ready.text:
                                break
                    time.sleep(0.05)
                else:
                    pytest.fail(f"PocketBase did not start: {log_path.read_text()}")
                auth = http.post(
                    "/api/admins/auth-with-password", json={"identity": email, "password": password}
                )
                auth.raise_for_status()
                http.headers["Authorization"] = auth.json()["token"]
                yield http, auth.json()["admin"]["id"]
        finally:
            if server.poll() is None:
                server.terminate()
                try:
                    server.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait(timeout=10)


def _collection(http, name, fields, *, parent=None, indexes=()):
    schema = [
        {"name": field, "type": kind, **({"options": {"maxSize": 1024}} if kind == "json" else {})}
        for field, kind in fields.items()
    ]
    if parent is not None:
        schema.append(
            {
                "name": "session_ref",
                "type": "relation",
                "options": {"collectionId": parent, "maxSelect": 1, "cascadeDelete": False},
            }
        )
    response = http.post(
        "/api/collections",
        json={"name": name, "type": "base", "schema": schema, "indexes": indexes},
    )
    assert response.status_code == 200, response.text
    return response.json()["id"]


def _record(http, name, **fields):
    response = http.post(f"/api/collections/{name}/records", json=fields)
    assert response.status_code == 200, response.text
    return response.json()


@pytest.fixture
def scenario(pocketbase):
    http, account = pocketbase
    parent = _collection(
        http,
        "sessions",
        {
            "session_id": "text",
            "user_id": "text",
            "preferences_json": "json",
            "deleted_at": "number",
        },
    )
    _collection(
        http,
        "turns",
        {
            "session_id": "text",
            "request_id": "text",
            "prompt": "text",
            "capability": "text",
            "owner_id": "text",
            "status": "text",
        },
        parent=parent,
        indexes=[
            "CREATE UNIQUE INDEX idx_probe_request ON turns (session_ref, request_id) "
            "WHERE session_ref <> '' AND request_id <> ''",
        ],
    )
    _collection(
        http,
        "probe_leases",
        {
            "user_id": "text",
            "workspace_id": "text",
            "owner_id": "text",
            "fence": "number",
            "expires_ms": "number",
        },
        parent=parent,
        indexes=["CREATE UNIQUE INDEX idx_probe_lease ON probe_leases (session_ref)"],
    )
    session = _record(
        http,
        "sessions",
        session_id="shared-id",
        user_id=account,
        preferences_json={"workspace_id": "alpha"},
    )
    lease = _record(
        http,
        "probe_leases",
        session_ref=session["id"],
        user_id=account,
        workspace_id="alpha",
        owner_id="worker-1",
        fence=7,
        expires_ms=time.time_ns() // 1_000_000 + 60_000,
    )
    request = {
        "session_ref": session["id"],
        "request_id": "request-1",
        "prompt": "Explain momentum",
        "capability": "chat",
        "owner_id": "worker-1",
        "fence": 7,
    }
    return http, account, session, lease, request


def test_atomic_create_persists_native_session_binding(scenario):
    http, _, session, _, request = scenario
    response = http.post("/probe/atomic-turn", json=request)
    assert response.status_code == 201, response.text
    turn = http.get(f"/api/collections/turns/records/{response.json()['id']}")
    turn.raise_for_status()
    saved = turn.json()
    assert saved["session_ref"] == session["id"]
    assert saved["session_id"] == "shared-id"
    assert saved["request_id"] == "request-1"
    assert saved["owner_id"] == "worker-1"
    assert saved["status"] == "running"


def _turns(http):
    response = http.get("/api/collections/turns/records")
    response.raise_for_status()
    data = response.json()
    assert data["totalItems"] == len(data["items"])
    return {row["id"]: row for row in data["items"]}


def test_racing_retries_create_one_turn_and_reject_stale_writer(scenario):
    http, _, session, _, request = scenario
    ready = Barrier(4, timeout=10)

    def submit(fence):
        ready.wait()
        return http.post("/probe/atomic-turn", json={**request, "fence": fence})

    with ThreadPoolExecutor(max_workers=4) as pool:
        replies = list(pool.map(submit, [7, 7, 7, 6]))
    assert sorted(reply.status_code for reply in replies[:3]) == [200, 200, 201], [
        reply.text for reply in replies
    ]
    assert replies[3].status_code == 409, replies[3].text
    assert replies[3].json() == {"error": "lease_unavailable"}
    turn_id = replies[0].json()["id"]
    assert [reply.json() for reply in replies[:3]] == [{"id": turn_id}] * 3
    before = _turns(http)
    assert set(before) == {turn_id}
    assert before[turn_id]["session_ref"] == session["id"]

    for changes in ({"prompt": "Explain energy"}, {"capability": "deep_solve"}):
        conflict = http.post("/probe/atomic-turn", json={**request, **changes})
        assert conflict.status_code == 409, conflict.text
        assert conflict.json() == {"error": "request_conflict"}

    # Bypass the JS lookup and replay the original writable fields via the records API.
    payload = {
        field: before[turn_id][field]
        for field in (
            "session_ref",
            "session_id",
            "request_id",
            "prompt",
            "capability",
            "owner_id",
            "status",
        )
    }
    records_url = "/api/collections/turns/records"
    collision = http.post(records_url, json=payload)
    assert collision.status_code == 400, collision.text
    assert {field: error["code"] for field, error in collision.json()["data"].items()} == {
        "session_ref": "validation_not_unique",
        "request_id": "validation_not_unique",
    }
    assert _turns(http) == before

    control_payload = {**payload, "request_id": "another-request"}
    control = http.post(records_url, json=control_payload)
    assert control.status_code == 200, control.text
    saved = control.json()
    assert {field: saved[field] for field in control_payload} == control_payload
    assert _turns(http) == {**before, saved["id"]: saved}


@pytest.mark.parametrize(
    "change",
    [
        {"expires_ms": 1},
        {"fence": 8},
        {"owner_id": "worker-2"},
        {"user_id": "another-account"},
        {"workspace_id": "beta"},
        None,
    ],
    ids=[
        "expired",
        "advanced-fence",
        "different-worker",
        "lease-account",
        "lease-workspace",
        "missing",
    ],
)
def test_inactive_or_mismatched_lease_cannot_create_or_replay(scenario, change):
    http, _, _, lease, request = scenario
    creation = http.post("/probe/atomic-turn", json=request)
    assert creation.status_code == 201, creation.text
    before = _turns(http)
    url = f"/api/collections/probe_leases/records/{lease['id']}"
    changed = http.delete(url) if change is None else http.patch(url, json=change)
    changed.raise_for_status()
    for request_id in (request["request_id"], "second-request"):
        denied = http.post("/probe/atomic-turn", json={**request, "request_id": request_id})
        assert denied.status_code == 409, denied.text
        assert denied.json() == {"error": "lease_unavailable"}
    assert _turns(http) == before


def test_same_legacy_ids_do_not_select_or_rewrite_other_sessions_or_history(scenario):
    http, account, active, _, request = scenario
    others = [
        _record(
            http,
            "sessions",
            session_id=active["session_id"],
            user_id=user,
            preferences_json={"workspace_id": workspace},
            deleted_at=deleted_at,
        )
        for user, workspace, deleted_at in (
            ("other-account", "alpha", 0),
            (account, "beta", 0),
            (account, "alpha", 1),
        )
    ]
    expiry = time.time_ns() // 1_000_000 + 60_000
    for session in others:
        _record(
            http,
            "probe_leases",
            session_ref=session["id"],
            user_id=session["user_id"],
            workspace_id=session["preferences_json"]["workspace_id"],
            owner_id=request["owner_id"],
            fence=request["fence"],
            expires_ms=expiry,
        )
    # Matching text IDs and semantics alone do not authorize legacy rows for reuse.
    history = {
        "session_id": active["session_id"],
        "request_id": request["request_id"],
        "prompt": request["prompt"],
        "capability": request["capability"],
        "status": "done",
    }
    _record(http, "turns", **history)
    _record(http, "turns", **history)
    _record(http, "turns", **history, session_ref=others[0]["id"])
    before = _turns(http)
    for session in others:
        denied = http.post("/probe/atomic-turn", json={**request, "session_ref": session["id"]})
        assert denied.status_code == 404, denied.text
        assert denied.json() == {"error": "session_unavailable"}
    assert _turns(http) == before

    creation = http.post("/probe/atomic-turn", json=request)
    assert creation.status_code == 201, creation.text
    persisted = _turns(http)
    assert persisted[creation.json()["id"]]["session_ref"] == active["id"]
    assert {key: value for key, value in persisted.items() if key in before} == before
    assert len(persisted) == len(before) + 1

    trashed = http.patch(
        f"/api/collections/sessions/records/{active['id']}", json={"deleted_at": 1}
    )
    trashed.raise_for_status()
    replay = http.post("/probe/atomic-turn", json=request)
    assert replay.status_code == 404, replay.text
    assert replay.json() == {"error": "session_unavailable"}
    assert _turns(http) == persisted
