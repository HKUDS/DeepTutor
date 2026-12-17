"""Install the signed, app-managed Manim environment."""

from __future__ import annotations

import base64
import errno
import hashlib
import json
import logging
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
from threading import Lock, Thread

from deeptutor.runtime.home import get_runtime_data_root

logger = logging.getLogger(__name__)
RELEASES = "https://github.com/HKUDS/DeepTutor/releases/download"
PUBLIC_KEY = b"MCowBQYDK2VwAyEAWr7LxwSX7g8M/wUrkuDILFGpKDuiijEhXFKK6tmDJu0="
FORMAT = 1
MAX_ARCHIVE_BYTES = 2 * 1024**3
_job_lock = Lock()
_job = ""


def target() -> str | None:
    machine = platform.machine().lower()
    arch = {"amd64": "x64", "x86_64": "x64", "aarch64": "arm64", "arm64": "arm64"}.get(machine)
    system = {"win32": "windows", "darwin": "macos", "linux": "linux"}.get(sys.platform)
    if system and arch and (system != "windows" or arch == "x64"):
        return f"{system}-{arch}"
    return None


def root() -> Path:
    return get_runtime_data_root() / "system" / "renderers" / "manim"


def managed_python() -> Path | None:
    try:
        name = (root() / "active").read_text().strip()
        if len(name) == 64 and all(char in "0123456789abcdef" for char in name):
            directory = root() / name
            if (directory / "format").read_text().strip() == str(FORMAT):
                python = directory / ("python.exe" if os.name == "nt" else "bin/python")
                if python.is_file():
                    return python
    except OSError:
        pass
    return None


def install_state() -> str:
    with _job_lock:
        local = _job
    if local == "installing":
        return local
    lock_path = root() / "active.lock"
    if lock_path.is_file():
        from deeptutor.services.session.migration_lock import exclusive_lock

        try:
            with exclusive_lock(lock_path, blocking=False):
                pass
        except BlockingIOError:
            return "installing"
    return local


def start_install() -> None:
    global _job
    with _job_lock:
        if _job == "installing":
            return
        _job = "installing"
        Thread(target=_run_job, name="manim-install", daemon=True).start()


def _run_job() -> None:
    global _job
    import httpx

    from deeptutor.services.config.catalog_lock import catalog_lock

    try:
        with catalog_lock(root() / "active"):
            for staging in root().glob(".download-*"):
                if staging.is_dir() and not staging.is_symlink():
                    shutil.rmtree(staging)
            if not managed_python() or not _healthy():
                _install()
    except Exception as exc:
        logger.exception("Manim component installation failed")
        if isinstance(exc, OSError) and exc.errno == errno.ENOSPC:
            state = "disk_space"
        elif isinstance(exc, PermissionError):
            state = "permission_denied"
        elif isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 404:
            state = "download_unavailable"
        elif isinstance(exc, httpx.HTTPError):
            state = "download_failed"
        else:
            state = "failed"
    else:
        state = "ready"
    with _job_lock:
        _job = state


def _healthy() -> bool:
    from deeptutor.services.manim_runtime import manim_runtime_issues

    return manim_runtime_issues() == []


def verify_manifest(raw: bytes, expected_target: str) -> dict:
    from cryptography.hazmat.primitives.serialization import load_der_public_key

    envelope = json.loads(raw)
    payload = base64.b64decode(envelope["payload"], validate=True)
    key = load_der_public_key(base64.b64decode(PUBLIC_KEY))
    key.verify(base64.b64decode(envelope["signature"], validate=True), payload)
    manifest = json.loads(payload)
    digest = manifest["sha256"]
    size = manifest["size"]
    if (
        manifest["format"] != FORMAT or manifest["target"] != expected_target
        or len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest)
        or type(size) is not int or not 0 < size <= MAX_ARCHIVE_BYTES
    ):
        raise ValueError("Invalid Manim release manifest")
    return manifest


def _install() -> None:
    import httpx

    from deeptutor.__version__ import __version__

    edition = target()
    if not edition:
        raise ValueError("Unsupported Manim platform")
    parent = root()
    asset = f"{RELEASES}/v{__version__}/deeptutor-manim-{edition}"
    with tempfile.TemporaryDirectory(dir=parent, prefix=".download-") as staging:
        archive = Path(staging) / "runtime.tar.gz"
        with httpx.Client(follow_redirects=True, timeout=30) as client:
            with client.stream("GET", asset + ".json") as response:
                response.raise_for_status()
                raw = bytearray()
                for chunk in response.iter_bytes():
                    raw.extend(chunk)
                    if len(raw) > 8192:
                        raise ValueError("Oversized Manim manifest")
            manifest = verify_manifest(bytes(raw), edition)
            size = manifest["size"]
            if shutil.disk_usage(parent).free < 4 * size:
                raise OSError(errno.ENOSPC, "Insufficient space for Manim")
            digest = hashlib.sha256()
            received = 0
            with client.stream("GET", asset + ".tar.gz") as response, archive.open("wb") as out:
                response.raise_for_status()
                for chunk in response.iter_bytes():
                    received += len(chunk)
                    if received > size:
                        raise ValueError("Manim download exceeds the signed size")
                    digest.update(chunk)
                    out.write(chunk)
            if received != size or digest.hexdigest() != manifest["sha256"]:
                raise ValueError("Manim download verification failed")
        destination = parent / manifest["sha256"]
        if (destination / "format").is_file():
            _activate(parent, destination)
            return
        # Conda rewrites prefixes. Extract to an inactive path and relocate in
        # its final directory before exposing it to running turns.
        extracted = Path(staging) / "runtime"
        extracted.mkdir()
        with tarfile.open(archive, "r:gz") as bundle:
            bundle.extractall(extracted, filter="data")
        if destination.exists():
            shutil.rmtree(destination)
        extracted.rename(destination)
        try:
            prepare_runtime(destination)
            (destination / "format").write_text(str(FORMAT))
            _activate(parent, destination)
        except BaseException:
            shutil.rmtree(destination, ignore_errors=True)
            raise


def _activate(parent: Path, destination: Path) -> None:
    pointer = parent / ".active.new"
    pointer.write_text(destination.name)
    pointer.replace(parent / "active")


def prepare_runtime(directory: Path) -> None:
    from deeptutor.services.manim_runtime import external_runtime, manim_runtime_issues

    windows = os.name == "nt"
    runtime = external_runtime(directory / ("python.exe" if windows else "bin/python"), directory)
    unpack = directory / ("Scripts/conda-unpack-script.py" if windows else "bin/conda-unpack")
    # conda-pack places its progress module alongside this trusted script.
    subprocess.run([runtime.python, "-s", str(unpack)], env=runtime.env, check=True, timeout=300)
    issues = manim_runtime_issues(runtime)
    if issues:
        raise RuntimeError("; ".join(issues))
    if not shutil.which("ffprobe", path=runtime.env["PATH"]):
        raise RuntimeError("The renderer bundle is missing ffprobe")
    with tempfile.TemporaryDirectory() as scratch:
        scene = Path(scratch) / "scene.py"
        scene.write_text(
            "from manim import *\n"
            "class Check(Scene):\n"
            "    def construct(self):\n"
            "        self.add(Text('中文').shift(UP), MathTex(r'\\frac{x^2}{1+x_1}'))\n"
            "        self.wait(0.2)\n",
            encoding="utf-8",
        )
        subprocess.run(
            runtime.command("-m", "manim", "-ql", "--format", "mp4", str(scene), "Check"),
            cwd=scratch, env=runtime.env, check=True, timeout=120,
        )
        if not any(Path(scratch).rglob("Check.mp4")):
            raise RuntimeError("Manim did not produce the validation video")
