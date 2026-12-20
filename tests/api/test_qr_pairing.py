"""Tests for 60-second burn-after-use QR pairing, Tailscale overlay, and device revocation."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from deeptutor.api.routers.auth import AUTH_COOKIE_NAME
from deeptutor.api.routers.auth import router as auth_router
from deeptutor.multi_user.qr_pairing import (
    QR_PAIRING_TTL_SECONDS,
    QRPairingError,
    QRPairingRejected,
    QRPairingStore,
    build_pairing_url,
    discover_mobile_endpoints,
    evaluate_secure_context,
    is_tun_fake_ip,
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

    # Loopback, TUN Fake-IP (198.18.0.0/15), link-local, and embedded credentials are always rejected
    with pytest.raises(QRPairingError):
        validate_pairing_endpoint("http://127.0.0.1:18820", allow_private_overlay=True)
    with pytest.raises(QRPairingError):
        validate_pairing_endpoint("http://198.18.0.1:3782", allow_private_overlay=True)
    with pytest.raises(QRPairingError):
        validate_pairing_endpoint("http://198.19.12.34:3782", allow_private_overlay=True)
    with pytest.raises(QRPairingError):
        validate_pairing_endpoint("http://169.254.1.10:3782", allow_private_overlay=True)
    with pytest.raises(QRPairingError):
        validate_pairing_endpoint("https://user:pass@tutor.example.com")

    assert is_tun_fake_ip("198.18.0.1") is True
    assert is_tun_fake_ip("172.16.235.167") is False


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
    assert challenge.to_pairing_url() == build_pairing_url(
        "http://100.88.10.2:18820", challenge.pair_code
    )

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
    assert created_body["pairing_url"] == (
        f"https://home-mac.tail9999.ts.net/pair?code={payload['pair_code']}"
    )
    assert created_body["secure_context"]["is_secure_context"] is True
    assert created_body["secure_context"]["crypto_subtle_ready"] is True
    assert created_body["secure_context"]["microphone_ready"] is True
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
    assert redeemed.cookies.get(AUTH_COOKIE_NAME)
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


def test_discover_mobile_endpoints_prioritizes_tailscale_then_en0_and_strips_tun(
    monkeypatch,
) -> None:
    import deeptutor.multi_user.mobile_discovery as md

    monkeypatch.setattr(
        md,
        "_detect_tailscale_status",
        lambda: {"running": False, "dns_name": "", "ipv4": ""},
    )
    monkeypatch.setattr(md, "_detect_en0_ipv4", lambda: "172.16.235.167")
    monkeypatch.setattr(
        md,
        "_detect_interface_ipv4s",
        lambda: (["172.16.235.167", "10.0.0.9"], ["198.18.0.1"]),
    )
    monkeypatch.setattr(md, "_detect_default_route_ip", lambda: "198.18.0.1")

    lan_only = discover_mobile_endpoints(frontend_port=3782)
    assert lan_only["recommended_endpoint"] == "http://172.16.235.167:3782"
    assert lan_only["tun_hijack_detected"] is True
    assert lan_only["rejected_tun_ips"] == ["198.18.0.1"]
    assert all("198.18." not in c["origin"] for c in lan_only["candidates"])
    assert lan_only["secure_context"]["is_secure_context"] is False
    assert lan_only["secure_context"]["crypto_subtle_ready"] is False
    assert lan_only["secure_context"]["microphone_ready"] is False

    # When Tailscale is active, https://*.ts.net wins over plain HTTP LAN
    monkeypatch.setattr(
        md,
        "_detect_tailscale_status",
        lambda: {
            "running": True,
            "dns_name": "study-mac.tail1234.ts.net",
            "ipv4": "100.88.10.2",
        },
    )
    ts_active = discover_mobile_endpoints(frontend_port=3782)
    assert ts_active["recommended_endpoint"] == "https://study-mac.tail1234.ts.net"
    assert ts_active["secure_context"]["is_secure_context"] is True
    assert ts_active["secure_context"]["tailscale_https"] is True

    tun_eval = evaluate_secure_context("http://198.18.0.1:3782")
    assert tun_eval["transport"] == "tun_fake_ip"
    assert tun_eval["is_secure_context"] is False


def test_qr_pairing_endpoints_api_route(monkeypatch) -> None:
    import deeptutor.multi_user.qr_pairing as qp

    monkeypatch.setattr("deeptutor.api.routers.auth.AUTH_ENABLED", False)
    monkeypatch.setattr(
        qp,
        "discover_mobile_endpoints",
        lambda **_: {
            "recommended_endpoint": "http://172.16.235.167:3782",
            "frontend_port": 3782,
            "candidates": [],
            "tailscale": {"running": False, "dns_name": "", "ipv4": ""},
            "wifi_en0_ip": "172.16.235.167",
            "tun_hijack_detected": True,
            "rejected_tun_ips": ["198.18.0.1"],
            "secure_context": evaluate_secure_context("http://172.16.235.167:3782"),
        },
    )

    app = FastAPI()
    app.include_router(auth_router, prefix="/api/auth")
    client = TestClient(app)

    res = client.get("/api/auth/qr-pairing/endpoints")
    assert res.status_code == 200
    data = res.json()
    assert data["recommended_endpoint"] == "http://172.16.235.167:3782"
    assert data["tun_hijack_detected"] is True
    assert data["rejected_tun_ips"] == ["198.18.0.1"]


def test_qr_pairing_auth_enabled_jwt_verification_and_revocation(
    tmp_path: Path, monkeypatch
) -> None:
    from deeptutor.api.routers import auth as auth_router_mod
    from deeptutor.multi_user import qr_pairing as qp
    from deeptutor.services import auth as auth_service

    store = QRPairingStore(db_path=tmp_path / "auth_qr.sqlite3")
    monkeypatch.setattr(qp, "get_qr_pairing_store", lambda: store)
    monkeypatch.setattr(qp, "load_or_create_auth_secret", lambda: "unit-test-auth-secret")
    monkeypatch.setattr(auth_service, "AUTH_ENABLED", True)
    monkeypatch.setattr(auth_service, "POCKETBASE_ENABLED", False)
    monkeypatch.setattr(auth_service, "AUTH_SECRET", "unit-test-auth-secret")
    monkeypatch.setattr(auth_service, "TOKEN_EXPIRE_HOURS", 24)
    monkeypatch.setattr(auth_router_mod, "AUTH_ENABLED", True)
    monkeypatch.setattr(auth_router_mod, "POCKETBASE_ENABLED", False)

    admin_token = auth_service.create_token("owner", "admin", "u-owner")
    app = FastAPI()
    app.include_router(auth_router, prefix="/api/auth")
    client = TestClient(app)

    created = client.post(
        "/api/auth/qr-pairing",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={
            "endpoint": "https://home-mac.tail9999.ts.net",
            "allow_private_overlay": True,
            "device_label": "iPad Pro",
        },
    )
    assert created.status_code == 200
    pair_code = created.json()["qr_payload"]["pair_code"]

    redeemed = client.post(
        "/api/auth/qr-pairing/redeem",
        json={
            "pair_code": pair_code,
            "device_pubkey": "p256-mobile-enclave-pubkey-abcdef0123456789",
            "device_name": "iPad Pro",
        },
    )
    assert redeemed.status_code == 200
    mobile_token = redeemed.json()["access_token"]
    device_id = redeemed.json()["device"]["device_id"]
    assert device_id.startswith("qrdev_")

    # Under AUTH_ENABLED=True, the QR-paired JWT must pass decode_token and authenticate API calls
    decoded = auth_service.decode_token(mobile_token)
    assert decoded is not None
    assert decoded.user_id == "u-owner"
    assert decoded.device_credential_id == device_id

    authed_devices = client.get(
        "/api/auth/qr-pairing/devices",
        headers={"Authorization": f"Bearer {mobile_token}"},
    )
    assert authed_devices.status_code == 200
    assert any(d["device_id"] == device_id for d in authed_devices.json()["devices"])

    # Revoking the device immediately invalidates active QR-paired JWTs
    revoked = client.post(
        f"/api/auth/qr-pairing/devices/{device_id}/revoke",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert revoked.status_code == 200
    assert auth_service.decode_token(mobile_token) is None

    rejected = client.get(
        "/api/auth/qr-pairing/devices",
        headers={"Authorization": f"Bearer {mobile_token}"},
    )
    assert rejected.status_code == 401


def test_qr_pairing_non_admin_student_access_and_tenant_isolation(
    tmp_path: Path, monkeypatch
) -> None:
    from deeptutor.api.routers import auth as auth_router_mod
    from deeptutor.multi_user import qr_pairing as qp
    from deeptutor.services import auth as auth_service

    store = QRPairingStore(db_path=tmp_path / "student_qr.sqlite3")
    monkeypatch.setattr(qp, "get_qr_pairing_store", lambda: store)
    monkeypatch.setattr(qp, "load_or_create_auth_secret", lambda: "unit-test-auth-secret")
    monkeypatch.setattr(
        qp,
        "discover_mobile_endpoints",
        lambda **_: {
            "recommended_endpoint": "https://study-mac.tail1234.ts.net",
            "frontend_port": 18820,
            "candidates": [],
            "tailscale": {
                "running": True,
                "dns_name": "study-mac.tail1234.ts.net",
                "ipv4": "100.88.10.2",
            },
            "wifi_en0_ip": "172.16.235.167",
            "tun_hijack_detected": True,
            "rejected_tun_ips": ["198.18.0.1"],
            "secure_context": evaluate_secure_context("https://study-mac.tail1234.ts.net"),
        },
    )
    monkeypatch.setattr(auth_service, "AUTH_ENABLED", True)
    monkeypatch.setattr(auth_service, "POCKETBASE_ENABLED", False)
    monkeypatch.setattr(auth_service, "AUTH_SECRET", "unit-test-auth-secret")
    monkeypatch.setattr(auth_service, "TOKEN_EXPIRE_HOURS", 24)
    monkeypatch.setattr(auth_router_mod, "AUTH_ENABLED", True)
    monkeypatch.setattr(auth_router_mod, "POCKETBASE_ENABLED", False)

    student1_token = auth_service.create_token("student1", "user", "u-student-1")
    student2_token = auth_service.create_token("student2", "user", "u-student-2")

    app = FastAPI()
    app.include_router(auth_router, prefix="/api/auth")
    client = TestClient(app)

    # Non-admin student can discover endpoints and generate a 60s QR code without 403
    ep_res = client.get(
        "/api/auth/qr-pairing/endpoints",
        headers={"Authorization": f"Bearer {student1_token}"},
    )
    assert ep_res.status_code == 200
    assert ep_res.json()["recommended_endpoint"] == "https://study-mac.tail1234.ts.net"

    created = client.post(
        "/api/auth/qr-pairing",
        headers={"Authorization": f"Bearer {student1_token}"},
        json={
            "endpoint": "https://study-mac.tail1234.ts.net",
            "allow_private_overlay": True,
            "device_label": "Student iPad",
        },
    )
    assert created.status_code == 200
    pair_code = created.json()["qr_payload"]["pair_code"]

    redeemed = client.post(
        "/api/auth/qr-pairing/redeem",
        json={
            "pair_code": pair_code,
            "device_pubkey": "student-ipad-ed25519-pubkey-0123456789abcdef",
            "device_name": "Student iPad",
        },
    )
    assert redeemed.status_code == 200
    device_id = redeemed.json()["device"]["device_id"]

    # Student 1 sees their own device; Student 2 cannot list or revoke Student 1's device
    s1_devices = client.get(
        "/api/auth/qr-pairing/devices",
        headers={"Authorization": f"Bearer {student1_token}"},
    )
    assert s1_devices.status_code == 200
    assert [d["device_id"] for d in s1_devices.json()["devices"]] == [device_id]

    s2_devices = client.get(
        "/api/auth/qr-pairing/devices",
        headers={"Authorization": f"Bearer {student2_token}"},
    )
    assert s2_devices.status_code == 200
    assert s2_devices.json()["devices"] == []

    s2_revoke = client.post(
        f"/api/auth/qr-pairing/devices/{device_id}/revoke",
        headers={"Authorization": f"Bearer {student2_token}"},
    )
    assert s2_revoke.status_code == 404

    # Student 1 can revoke their own device
    s1_revoke = client.post(
        f"/api/auth/qr-pairing/devices/{device_id}/revoke",
        headers={"Authorization": f"Bearer {student1_token}"},
    )
    assert s1_revoke.status_code == 200
    assert s1_revoke.json()["revoked"] is True
