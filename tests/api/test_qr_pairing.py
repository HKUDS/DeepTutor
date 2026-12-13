"""Tests for 60-second burn-after-use QR pairing, Tailscale overlay, and device revocation."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from deeptutor.api.routers.auth import router as auth_router
from deeptutor.multi_user.qr_pairing import (
    QR_PAIRING_TTL_SECONDS,
    QRPairingError,
    QRPairingRejected,
    QRPairingStore,
    validate_pairing_endpoint,
)


def test_validate_pairing_endpoint_public_vs_tailscale_overlay() -> None:
    assert validate_pairing_endpoint("https://tutor.example.com") == "https://tutor.example.com"

    # Tailscale CGNAT and .ts.net rejected unless allow_private_overlay=True
    with pytest.raises(QRPairingError):
        validate_pairing_endpoint("http://100.101.102.103:18820", allow_private_overlay=False)
    with pytest.raises(QRPairingError):
        validate_pairing_endpoint("https://my-mac.tail1234.ts.net", allow_private_overlay=False)

    assert (
        validate_pairing_endpoint("http://100.101.102.103:18820", allow_private_overlay=True)
        == "http://100.101.102.103:18820"
    )
    assert (
        validate_pairing_endpoint("https://my-mac.tail1234.ts.net", allow_private_overlay=True)
        == "https://my-mac.tail1234.ts.net"
    )

    # Loopback and embedded credentials are always rejected
    with pytest.raises(QRPairingError):
        validate_pairing_endpoint("http://127.0.0.1:18820", allow_private_overlay=True)
    with pytest.raises(QRPairingError):
        validate_pairing_endpoint("https://user:pass@tutor.example.com")


def test_qr_pairing_60s_ttl_burn_after_use_and_revocation(tmp_path: Path) -> None:
    store = QRPairingStore(db_path=tmp_path / "qr.sqlite3")
    t0 = 1_700_000_000

    challenge = store.create_challenge(
        user_id="owner-1",
        username="owner",
        role="admin",
        endpoint="http://100.88.10.2:18820",
        allow_private_overlay=True,
        now=t0,
        secret="unit-test-secret-material",
    )
    assert challenge.v == 1
    assert challenge.expires_at == t0 + QR_PAIRING_TTL_SECONDS
    assert len(challenge.server_fp) == 64

    # Expired code (> 60s) is rejected
    with pytest.raises(QRPairingRejected):
        store.redeem_challenge(
            pair_code=challenge.pair_code,
            device_pubkey="ed25519-dummy-pubkey-material-123456",
            now=t0 + QR_PAIRING_TTL_SECONDS + 1,
        )

    # Valid redemption within 60s binds device_pubkey_jkt
    device = store.redeem_challenge(
        pair_code=challenge.pair_code,
        device_pubkey="ed25519-dummy-pubkey-material-123456",
        device_name="iPad Pro",
        now=t0 + 15,
    )
    assert device["device_name"] == "iPad Pro"
    assert len(device["device_pubkey_jkt"]) == 64
    assert store.is_device_active(device["device_id"]) is True

    # Immediate replay is rejected (burn-after-use)
    with pytest.raises(QRPairingRejected):
        store.redeem_challenge(
            pair_code=challenge.pair_code,
            device_pubkey="ed25519-dummy-pubkey-material-123456",
            now=t0 + 20,
        )

    # One-click revocation disables the paired device
    assert store.revoke_device(device["device_id"], revoked_by="owner", now=t0 + 30) is True
    assert store.is_device_active(device["device_id"]) is False


def test_qr_pairing_api_roundtrip(tmp_path: Path, monkeypatch) -> None:
    store = QRPairingStore(db_path=tmp_path / "api_qr.sqlite3")
    monkeypatch.setattr("deeptutor.multi_user.qr_pairing.get_qr_pairing_store", lambda: store)
    monkeypatch.setattr(
        "deeptutor.multi_user.qr_pairing.load_or_create_auth_secret",
        lambda: "unit-test-auth-secret",
    )
    monkeypatch.setattr("deeptutor.api.routers.auth.AUTH_ENABLED", False)

    app = FastAPI()
    app.include_router(auth_router, prefix="/api/auth")
    client = TestClient(app)

    created = client.post(
        "/api/auth/qr-pairing",
        json={
            "endpoint": "https://home-mac.tail9999.ts.net",
            "allow_private_overlay": True,
            "device_label": "iPhone Companion",
        },
    )
    assert created.status_code == 200
    created_body = created.json()
    payload = created_body["qr_payload"]
    assert payload["v"] == 1
    assert payload["endpoint"] == "https://home-mac.tail9999.ts.net"
    assert isinstance(created_body.get("qr_svg"), str)
    if created_body["qr_svg"]:
        assert "<svg" in created_body["qr_svg"]

    redeemed = client.post(
        "/api/auth/qr-pairing/redeem",
        json={
            "pair_code": payload["pair_code"],
            "device_pubkey": "p256-mobile-enclave-pubkey-abcdef0123456789",
            "device_name": "iPad Pro",
        },
    )
    assert redeemed.status_code == 200
    body = redeemed.json()
    assert body["access_token"]
    device_id = body["device"]["device_id"]

    # Second redeem fails closed (400)
    replay = client.post(
        "/api/auth/qr-pairing/redeem",
        json={
            "pair_code": payload["pair_code"],
            "device_pubkey": "p256-mobile-enclave-pubkey-abcdef0123456789",
        },
    )
    assert replay.status_code == 400

    # List & revoke device
    listed = client.get("/api/auth/qr-pairing/devices")
    assert listed.status_code == 200
    assert any(d["device_id"] == device_id for d in listed.json()["devices"])

    revoked = client.post(f"/api/auth/qr-pairing/devices/{device_id}/revoke")
    assert revoked.status_code == 200
    assert revoked.json()["revoked"] is True
