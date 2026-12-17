import base64
import json
import threading

import pytest
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from deeptutor.services import manim_install
from deeptutor.services.session.migration_lock import exclusive_lock


def test_renderer_manifest_binds_the_archive_to_the_platform(monkeypatch):
    signing_key = Ed25519PrivateKey.generate()
    public_key = signing_key.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
    monkeypatch.setattr(manim_install, "PUBLIC_KEY", base64.b64encode(public_key))
    manifest = {"format": manim_install.FORMAT, "target": "linux-x64", "size": 10, "sha256": "a" * 64}
    payload = json.dumps(manifest).encode()
    envelope = {
        "payload": base64.b64encode(payload).decode(),
        "signature": base64.b64encode(signing_key.sign(payload)).decode(),
    }
    assert manim_install.verify_manifest(json.dumps(envelope).encode(), "linux-x64") == manifest
    with pytest.raises(ValueError):
        manim_install.verify_manifest(json.dumps(envelope).encode(), "linux-arm64")
    envelope["payload"] = base64.b64encode(payload.replace(b"10", b"11")).decode()
    with pytest.raises(InvalidSignature):
        manim_install.verify_manifest(json.dumps(envelope).encode(), "linux-x64")


def test_status_detects_a_job_that_holds_the_installation_lock(tmp_path, monkeypatch):
    monkeypatch.setattr(manim_install, "root", lambda: tmp_path)
    monkeypatch.setattr(manim_install, "_job", "")
    locked = threading.Event()
    release = threading.Event()

    def install():
        with exclusive_lock(tmp_path / "active.lock"):
            locked.set()
            release.wait(timeout=5)

    worker = threading.Thread(target=install)
    worker.start()
    try:
        assert locked.wait(timeout=5)
        assert manim_install.install_state() == "installing"
    finally:
        release.set()
        worker.join()
    assert manim_install.install_state() == ""
