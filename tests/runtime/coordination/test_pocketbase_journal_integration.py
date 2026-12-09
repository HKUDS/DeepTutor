import asyncio
import os
import secrets
import socket
import sqlite3
import subprocess
import time

import pytest


@pytest.mark.skipif(
    not os.getenv("DEEPTUTOR_TEST_POCKETBASE"), reason="requires a PocketBase 0.22 binary"
)
def test_pocketbase_replays_partial_worker_loss_journal(tmp_path, monkeypatch):
    import httpx
    from pocketbase import PocketBase

    from deeptutor.runtime.coordination import MemoryCoordinator
    from deeptutor.runtime.coordination.recovery import TurnRecoveryService
    from deeptutor.services.session.pocketbase_store import PocketBaseSessionStore
    from scripts import pb_setup

    executable = os.environ["DEEPTUTOR_TEST_POCKETBASE"]
    email = "test@example.org"
    password = secrets.token_hex(16)
    db = str(tmp_path / "pb_data")
    subprocess.run([executable, "migrate", "up", "--dir", db], check=True)
    subprocess.run([executable, "admin", "create", email, password, "--dir", db], check=True)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        address = f"127.0.0.1:{sock.getsockname()[1]}"
    url = f"http://{address}"
    server = subprocess.Popen(
        [executable, "serve", "--http", address, "--dir", db],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        with httpx.Client(base_url=url, trust_env=False) as http:
            for _ in range(100):
                try:
                    if http.get("/api/health").is_success:
                        break
                except httpx.ConnectError:
                    pass
                time.sleep(0.05)
            auth = http.post(
                "/api/admins/auth-with-password", json={"identity": email, "password": password}
            )
            auth.raise_for_status()
        client = PocketBase(url)
        client.auth_store.save(auth.json()["token"])
        monkeypatch.setattr(pb_setup, "_get_client", lambda: client)
        monkeypatch.setattr(pb_setup, "POCKETBASE_BASE_URL", url)
        monkeypatch.setattr(pb_setup, "ADMIN_EMAIL", email)
        monkeypatch.setattr(pb_setup, "ADMIN_PASSWORD", password)

        def create_collection(pb, name, schema, existing):
            for field in schema.get("schema", []):
                if field["type"] == "json":
                    field["options"] = {"maxSize": 1048576}
            indexes = schema.get("indexes", [])
            pb.collections.create(
                {**schema, "indexes": [sql for sql in indexes if " WHERE " not in sql]}
            )
            with sqlite3.connect(tmp_path / "pb_data/data.db") as conn:
                for sql in indexes:
                    if " WHERE " in sql:
                        conn.execute(sql)

        monkeypatch.setattr(pb_setup, "_create_if_missing", create_collection)
        pb_setup.main()
        monkeypatch.setattr("deeptutor.services.pocketbase_client.get_pb_client", lambda: client)

        async def exercise():
            store = PocketBaseSessionStore()
            session = await store.create_session()
            turn = await store.begin_turn(session["id"], "chat")
            turn_id = turn["id"]
            with sqlite3.connect(tmp_path / "pb_data/data.db") as conn:
                conn.execute("""CREATE TRIGGER reject_done BEFORE INSERT ON turn_events
                    WHEN NEW.type = 'done' BEGIN SELECT RAISE(ABORT, 'journal offline'); END""")
            assert await TurnRecoveryService(MemoryCoordinator(), store).recover_once() == 0
            with sqlite3.connect(tmp_path / "pb_data/data.db") as conn:
                assert conn.execute("SELECT type, seq FROM turn_events").fetchall() == [
                    ("error", 1)
                ]
                conn.execute("DROP TRIGGER reject_done")
            restarted = PocketBaseSessionStore()
            assert [
                (event["seq"], event["type"]) for event in await restarted.get_events(turn_id)
            ] == [(1, "error"), (2, "done")]
            assert await restarted.get_events(turn_id, 2) == []
            with sqlite3.connect(tmp_path / "pb_data/data.db") as conn:
                assert conn.execute("SELECT count(*) FROM turn_events").fetchone() == (2,)

        asyncio.run(exercise())
    finally:
        server.terminate()
        server.wait(timeout=10)
