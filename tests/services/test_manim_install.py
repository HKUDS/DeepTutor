import base64
import json
import threading

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
import pytest

from deeptutor.services import manim_install
from deeptutor.services.session.migration_lock import exclusive_lock


def test_renderer_manifest_binds_the_archive_to_the_platform(monkeypatch):
    signing_key = Ed25519PrivateKey.generate()
    public_key = signing_key.public_key().public_bytes(
        Encoding.DER, PublicFormat.SubjectPublicKeyInfo
    )
    monkeypatch.setattr(manim_install, "PUBLIC_KEY", base64.b64encode(public_key))
    manifest = {
        "format": manim_install.FORMAT,
        "target": "linux-x64",
        "size": 10,
        "sha256": "a" * 64,
    }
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


@pytest.mark.parametrize("validation_fails", [False, True])
def test_repair_replaces_only_the_active_pointer(tmp_path, monkeypatch, validation_fails):
    import tarfile

    digest = "a" * 64
    old = tmp_path / digest
    old.mkdir()
    (old / "format").write_text(str(manim_install.FORMAT))
    (tmp_path / "active").write_text(digest)
    monkeypatch.setattr(manim_install, "root", lambda: tmp_path)
    monkeypatch.setattr(manim_install, "component_ready", lambda *args, **kwargs: False)
    archive = tmp_path / "test.tar.gz"
    with tarfile.open(archive, "w:gz"):
        pass

    def prepare(directory):
        assert manim_install.managed_directory() == old
        python = manim_install._component_python(directory)
        python.parent.mkdir(parents=True, exist_ok=True)
        python.touch()
        if validation_fails:
            raise RuntimeError("render failed")

    monkeypatch.setattr(manim_install, "prepare_runtime", prepare)
    if validation_fails:
        with pytest.raises(RuntimeError, match="render failed"):
            manim_install.install_archive(tmp_path, archive, digest)
        assert manim_install.managed_directory() == old
        assert list(tmp_path.glob(f"{digest}-*")) == []
    else:
        manim_install.install_archive(tmp_path, archive, digest)
        assert manim_install.managed_directory() != old
        assert manim_install.managed_python().is_file()
    assert old.is_dir()


@pytest.mark.parametrize("resume_status", [206, 200, 416, "bad-range", "bad-hash"])
def test_interrupted_download_resumes_or_falls_back(tmp_path, resume_status):
    import hashlib

    import httpx

    payload = b"renderer archive"
    prefix = payload[:5]
    manifest = {"sha256": hashlib.sha256(payload).hexdigest(), "size": len(payload)}
    requests = []

    class Interrupted(httpx.SyncByteStream):
        def __iter__(self):
            yield prefix
            raise httpx.ReadError("connection dropped")

    def response(request):
        requested_range = request.headers.get("range")
        requests.append(requested_range)
        assert request.headers["accept-encoding"] == "identity"
        headers = {"Content-Range": f"bytes 5-{len(payload) - 1}/{len(payload)}"}
        if len(requests) == 1:
            return httpx.Response(200, stream=Interrupted())
        if not requested_range or resume_status == 200:
            return httpx.Response(200, stream=httpx.ByteStream(payload))
        if resume_status == 416:
            return httpx.Response(416)
        if resume_status == "bad-range":
            headers["Content-Range"] = "bytes 0-1/2"
        suffix = b"x" * (len(payload) - 5) if resume_status == "bad-hash" else payload[5:]
        return httpx.Response(206, headers=headers, stream=httpx.ByteStream(suffix))

    url = "https://example.test/renderer.tar.gz"
    for fail in (True, False):
        with httpx.Client(transport=httpx.MockTransport(response)) as client:
            if fail:
                with pytest.raises(httpx.ReadError):
                    manim_install.download_archive(client, url, tmp_path, manifest)
                assert next(tmp_path.glob("downloads/*.part")).read_bytes() == prefix
            else:
                archive = manim_install.download_archive(client, url, tmp_path, manifest)
                assert archive.read_bytes() == payload
                assert manim_install.download_archive(client, url, tmp_path, manifest) == archive
    expected = [None, "bytes=5-"]
    if resume_status in (416, "bad-range", "bad-hash"):
        expected.append(None)
    assert requests == expected
    assert not list(tmp_path.glob("downloads/*.part"))
