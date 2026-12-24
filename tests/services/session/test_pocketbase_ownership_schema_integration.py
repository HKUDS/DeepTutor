"""Opt-in schema and relation-query checks against a disposable PocketBase 0.22."""

import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
import time

import pytest

from deeptutor.services.session.pocketbase_ownership_schema import add_ownership_relations


@pytest.mark.integration
@pytest.mark.skipif(
    not os.getenv("DEEPTUTOR_TEST_POCKETBASE"), reason="requires a PocketBase 0.22 binary"
)
def test_real_pocketbase_ownership_schema_and_scoped_relation_queries(tmp_path):
    import httpx
    from pocketbase import PocketBase

    source = Path(os.environ["DEEPTUTOR_TEST_POCKETBASE"]).resolve(strict=True)
    binary_dir = tmp_path / "bin"
    binary_dir.mkdir()
    # PocketBase discovers optional hooks and migrations beside its executable.
    executable = str(shutil.copy2(source, binary_dir / source.name))
    env = {"HOME": str(tmp_path), "PATH": os.defpath}
    version = subprocess.run(
        [executable, "--version"],
        cwd=tmp_path,
        env=env,
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert re.search(r"\bv?0\.22\.\d+\b", version.stdout), version.stdout

    data_dir = str(tmp_path / "pb_data")
    email = f"test-{secrets.token_hex(8)}@example.invalid"
    password = secrets.token_hex(16)
    subprocess.run(
        [executable, "migrate", "up", "--dir", data_dir],
        cwd=tmp_path,
        env=env,
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=30,
    )
    subprocess.run(
        [executable, "admin", "create", email, password, "--dir", data_dir],
        cwd=tmp_path,
        env=env,
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=30,
    )
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        address = f"127.0.0.1:{sock.getsockname()[1]}"

    log_path = tmp_path / "server.log"
    with log_path.open("w") as log:
        server = subprocess.Popen(
            [executable, "serve", "--http", address, "--dir", data_dir],
            cwd=tmp_path,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            # Do not contact a pre-existing service if our chosen port was taken.
            for _ in range(200):
                if server.poll() is not None:
                    pytest.fail(f"PocketBase exited before startup: {log_path.read_text()}")
                if "Server started at" in log_path.read_text():
                    break
                time.sleep(0.05)
            else:
                pytest.fail(f"PocketBase did not start: {log_path.read_text()}")

            url = f"http://{address}"
            with httpx.Client(base_url=url, trust_env=False, timeout=10) as http:
                auth = http.post(
                    "/api/admins/auth-with-password",
                    json={"identity": email, "password": password},
                )
                auth.raise_for_status()
                token = auth.json()["token"]
                http.headers["Authorization"] = token
                client = PocketBase(url, trust_env=False)
                client.auth_store.save(token)
                try:
                    _exercise_ownership_schema(http, client)
                finally:
                    client.http_client.close()
        finally:
            server.terminate()
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=10)


def _exercise_ownership_schema(http, client):
    collections = {
        "sessions": ["session_id", "user_id", "workspace_id", "body"],
        "messages": ["session_id", "body"],
        "turns": ["session_id", "body"],
        "turn_events": ["turn_id", "body"],
    }
    relations = {
        "messages": ("session_ref", "sessions"),
        "turns": ("session_ref", "sessions"),
        "turn_events": ("turn_ref", "turns"),
    }

    def request(method, path, **kwargs):
        response = http.request(method, path, **kwargs)
        response.raise_for_status()
        return response.json()

    def collection(name):
        return request("GET", f"/api/collections/{name}")

    def create(name, data):
        return request("POST", f"/api/collections/{name}/records", json=data)

    def record(name, record_id):
        return request("GET", f"/api/collections/{name}/records/{record_id}")

    for name, fields in collections.items():
        request(
            "POST",
            "/api/collections",
            json={
                "name": name,
                "type": "base",
                "schema": [{"name": field, "type": "text"} for field in fields],
                "indexes": [f"CREATE INDEX idx_{name}_legacy ON {name} ({fields[0]})"],
                "listRule": f'{fields[0]} != ""',
                "viewRule": None,
                "createRule": None,
                "updateRule": None,
                "deleteRule": None,
            },
        )

    scopes = [("alice", "alpha"), ("alice", "beta"), ("bob", "alpha")]
    parents = {
        scope: create(
            "sessions",
            {
                "session_id": "shared-legacy-id",
                "user_id": scope[0],
                "workspace_id": scope[1],
                "body": f"old session {scope}",
            },
        )
        for scope in scopes
    }
    legacy = {name: [] for name in collections}
    legacy["sessions"] = list(parents.values())
    for name in relations:
        key = "turn_id" if name == "turn_events" else "session_id"
        for suffix in ("first", "second"):
            legacy[name].append(
                create(name, {key: "shared-legacy-id", "body": f"old {name} {suffix}"})
            )

    before = {name: collection(name) for name in collections}
    add_ownership_relations(client)
    after = {name: collection(name) for name in collections}
    add_ownership_relations(client)
    assert {name: collection(name) for name in collections} == after

    for name in collections:
        for key in (
            "id",
            "name",
            "type",
            "indexes",
            "listRule",
            "viewRule",
            "createRule",
            "updateRule",
            "deleteRule",
        ):
            assert after[name][key] == before[name][key]
        original_schema = before[name]["schema"]
        if name not in relations:
            assert after[name]["schema"] == original_schema
        else:
            field_name, parent = relations[name]
            assert after[name]["schema"][:-1] == original_schema
            field = after[name]["schema"][-1]
            assert field["id"] and field["name"] == field_name
            assert field["type"] == "relation" and field["required"] is False
            assert field["options"] == {
                "collectionId": before[parent]["id"],
                "cascadeDelete": False,
                "minSelect": 0,
                "maxSelect": 1,
                "displayFields": None,
            }
        for old in legacy[name]:
            current = record(name, old["id"])
            assert {key: current[key] for key in old} == old
            if name in relations:
                assert current[relations[name][0]] in ("", None)

    expected = {name: {} for name in relations}
    for scope, parent in parents.items():
        message = create(
            "messages",
            {"session_id": "shared-legacy-id", "session_ref": parent["id"], "body": "new message"},
        )
        turn = create(
            "turns",
            {"session_id": "shared-legacy-id", "session_ref": parent["id"], "body": "new turn"},
        )
        event = create(
            "turn_events",
            {"turn_id": "shared-legacy-id", "turn_ref": turn["id"], "body": "new event"},
        )
        for name, item in (("messages", message), ("turns", turn), ("turn_events", event)):
            expected[name][scope] = {item["id"]}

    # These are admin API queries, not an application authorization or access-rule test.
    for name in relations:
        prefix = "turn_ref.session_ref" if name == "turn_events" else "session_ref"
        for user in ("alice", "bob"):
            for workspace in ("alpha", "beta"):
                result = request(
                    "GET",
                    f"/api/collections/{name}/records",
                    params={
                        "filter": f'{prefix}.user_id = "{user}" && {prefix}.workspace_id = "{workspace}"',
                        "perPage": 100,
                    },
                )
                assert result["totalItems"] == len(result["items"])
                assert {item["id"] for item in result["items"]} == expected[name].get(
                    (user, workspace), set()
                )
