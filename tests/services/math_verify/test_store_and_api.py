"""Tests for SQLite/PocketBase update_message_metadata and math-verify REST endpoints."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from deeptutor.api.routers import math_verify as math_verify_router
from deeptutor.services.math_verify import METADATA_KEY, get_math_verify_coordinator
from deeptutor.services.session import pocketbase_store as pb_mod
from deeptutor.services.session.sqlite_store import SQLiteSessionStore


@pytest.mark.asyncio
async def test_sqlite_store_get_message_and_update_metadata(tmp_path: Path) -> None:
    store = SQLiteSessionStore(db_path=tmp_path / "sessions.db")
    session = await store.create_session(title="Math Test")
    sid = session["id"]

    user_mid = await store.add_message(sid, "user", "Check identity")
    asst_mid = await store.add_message(
        sid,
        "assistant",
        "$(a+b)^2 = a^2 + 2ab + b^2$",
        capability="chat",
        metadata={"existing_key": "preserved", "provider_response_state": {"secret": 1}},
    )

    loaded = await store.get_message(sid, asst_mid)
    assert loaded is not None
    assert loaded["id"] == asst_mid
    assert loaded["role"] == "assistant"
    # Private provider keys are redacted while public keys remain intact
    assert loaded["metadata"] == {"existing_key": "preserved"}

    updated = await store.update_message_metadata(
        asst_mid,
        {METADATA_KEY: {"version": 1, "status": "done", "summary": {"valid": 1}}},
        session_id=sid,
    )
    assert updated is True

    # Shallow merge preserves unrelated metadata keys (including persisted private keys internally)
    reloaded = await store.get_message(sid, asst_mid)
    assert reloaded is not None
    assert reloaded["metadata"]["existing_key"] == "preserved"
    assert reloaded["metadata"][METADATA_KEY]["status"] == "done"

    # Wrong session_id is rejected
    wrong = await store.update_message_metadata(
        asst_mid,
        {METADATA_KEY: {"status": "tampered"}},
        session_id="other-session",
    )
    assert wrong is False
    assert await store.get_message("other-session", user_mid) is None


@pytest.mark.asyncio
async def test_pocketbase_store_update_message_metadata_mocked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    record = SimpleNamespace(
        id="pbmsg0000000001",
        session_id="pbsess000000001",
        role="assistant",
        content="$1+1=2$",
        capability="chat",
        events_json=[],
        attachments_json=[],
        metadata_json={"keep": True},
        msg_created_at=100.0,
    )
    patched_payloads: list[tuple[str, dict[str, Any]]] = []

    class _FakeMessagesCollection:
        def get_one(self, mid: str) -> Any:
            if mid != record.id:
                raise RuntimeError("not found")
            return record

        def update(self, mid: str, data: dict[str, Any]) -> Any:
            patched_payloads.append((mid, data))
            record.metadata_json = data["metadata_json"]
            return record

    class _FakePB:
        def collection(self, name: str) -> Any:
            assert name == "messages"
            return _FakeMessagesCollection()

    monkeypatch.setattr(pb_mod, "_pb", lambda: _FakePB())
    monkeypatch.setattr(pb_mod, "_current_user_id", lambda: "u1")
    monkeypatch.setattr(
        pb_mod,
        "_find_session_record",
        lambda _pb, sid, uid: (
            SimpleNamespace(id="srec1") if sid == record.session_id and uid == "u1" else None
        ),
    )

    store = pb_mod.PocketBaseSessionStore.__new__(pb_mod.PocketBaseSessionStore)
    store.store_scope = None
    ok = await store.update_message_metadata(
        record.id,
        {METADATA_KEY: {"status": "pending"}},
        session_id=record.session_id,
    )
    assert ok is True
    assert len(patched_payloads) == 1
    assert record.metadata_json == {"keep": True, METADATA_KEY: {"status": "pending"}}

    # Cross-session mismatch rejected without mutating
    denied = await store.update_message_metadata(
        record.id,
        {METADATA_KEY: {"status": "hacked"}},
        session_id="pbsess999999999",
    )
    assert denied is False


@pytest.mark.asyncio
async def test_math_verify_rest_get_and_post_endpoints(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = SQLiteSessionStore(db_path=tmp_path / "api_sessions.db")
    session = await store.create_session(title="API Test")
    sid = session["id"]
    user_mid = await store.add_message(sid, "user", "Verify please")
    asst_mid = await store.add_message(
        sid,
        "assistant",
        "Result: $(a+b)^2 = a^2 + 2ab + b^2$ and $(a+b)^2 = a^2 + b^2$.",
        capability="chat",
    )

    monkeypatch.setattr(math_verify_router, "get_session_store", lambda: store)

    app = FastAPI()
    app.include_router(math_verify_router.router, prefix="/api/sessions")

    try:
        with TestClient(app) as client:
            # Initially no verification record
            r0 = client.get(f"/api/sessions/{sid}/messages/{asst_mid}/math-verify")
            assert r0.status_code == 200
            assert r0.json()["math_verify"] is None

            # User messages cannot be verified
            r_user = client.post(f"/api/sessions/{sid}/messages/{user_mid}/math-verify")
            assert r_user.status_code == 400

            # Unknown message -> 404
            r_missing = client.get(f"/api/sessions/{sid}/messages/99999/math-verify")
            assert r_missing.status_code == 404

            # Trigger manual verification -> returns pending immediately, then poll until done
            r_post = client.post(f"/api/sessions/{sid}/messages/{asst_mid}/math-verify")
            assert r_post.status_code == 200
            assert r_post.json()["math_verify"]["status"] in {"pending", "running", "done"}

            body = None
            for _ in range(60):
                r_poll = client.get(f"/api/sessions/{sid}/messages/{asst_mid}/math-verify")
                assert r_poll.status_code == 200
                body = r_poll.json()["math_verify"]
                if body and body["status"] in {"done", "failed"}:
                    break
                import time as _time

                _time.sleep(0.05)

            assert body is not None
            assert body["status"] == "done"
            assert body["trigger"] == "manual"
            assert body["summary"]["valid"] == 1
            assert body["summary"]["invalid"] == 1
            client.portal.call(get_math_verify_coordinator().shutdown)
    finally:
        await get_math_verify_coordinator().shutdown()
