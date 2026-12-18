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
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from threading import Lock, Thread
from uuid import uuid4

from deeptutor.runtime.home import get_runtime_data_root

logger = logging.getLogger(__name__)
RELEASES = "https://github.com/HKUDS/DeepTutor/releases/download"
PUBLIC_KEY = b"MCowBQYDK2VwAyEAWr7LxwSX7g8M/wUrkuDILFGpKDuiijEhXFKK6tmDJu0="
FORMAT = 1
MAX_ARCHIVE_BYTES = 2 * 1024**3
_INSTALL_DIRECTORY = re.compile(r"[0-9a-f]{64}(?:-[0-9a-f]{32})?")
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


def _component_python(directory: Path) -> Path:
    return directory / ("python.exe" if os.name == "nt" else "bin/python")


def _marked(directory: Path) -> bool:
    try:
        return not directory.is_symlink() and (directory / "format").read_text().strip() == str(
            FORMAT
        )
    except (OSError, UnicodeError):
        return False


def _active_name(parent: Path) -> str:
    try:
        name = (parent / "active").read_text().strip()
    except (OSError, UnicodeError):
        return ""
    return name if _INSTALL_DIRECTORY.fullmatch(name) else ""


def managed_directory() -> Path | None:
    parent = root()
    name = _active_name(parent)
    return parent / name if name else None


def managed_python() -> Path | None:
    directory = managed_directory()
    if directory is not None and _marked(directory):
        python = _component_python(directory)
        if python.is_file():
            return python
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
            directory = managed_directory()
            for candidate in root().iterdir():
                if (
                    candidate != directory
                    and _INSTALL_DIRECTORY.fullmatch(candidate.name)
                    and candidate.is_dir()
                    and not candidate.is_symlink()
                    and (candidate / ".installing").is_file()
                    and not (candidate / "format").exists()
                ):
                    shutil.rmtree(candidate)
            if directory is None or not component_ready(directory, refresh=True):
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


def component_ready(directory: Path, *, refresh: bool = False) -> bool:
    if not _marked(directory):
        return False
    try:
        _check_runtime(directory, refresh=refresh)
    except (OSError, RuntimeError):
        return False
    return True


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
        manifest["format"] != FORMAT
        or manifest["target"] != expected_target
        or len(digest) != 64
        or any(char not in "0123456789abcdef" for char in digest)
        or type(size) is not int
        or not 0 < size <= MAX_ARCHIVE_BYTES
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
    with httpx.Client(follow_redirects=True, timeout=30) as client:
        with client.stream("GET", asset + ".json") as response:
            response.raise_for_status()
            raw = bytearray()
            for chunk in response.iter_bytes():
                raw.extend(chunk)
                if len(raw) > 8192:
                    raise ValueError("Oversized Manim manifest")
        manifest = verify_manifest(bytes(raw), edition)
        if _activate_cached(parent, manifest["sha256"]):
            _clear_cached_archive(parent, manifest["sha256"])
            return
        archive = download_archive(client, asset + ".tar.gz", parent, manifest)
    install_archive(parent, archive, manifest["sha256"])
    _clear_cached_archive(parent, manifest["sha256"])


def _clear_cached_archive(parent: Path, digest: str) -> None:
    cache = parent / "downloads"
    if cache.is_symlink():
        return
    for suffix in (".tar.gz", ".tar.gz.part"):
        archive = cache / (digest + suffix)
        try:
            archive.unlink(missing_ok=True)
        except OSError:
            logger.warning("Could not remove installed Manim archive: %s", archive, exc_info=True)


def _matches_archive(path: Path, size: int, digest: str) -> bool:
    if path.stat().st_size != size:
        return False
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest() == digest


def _check_disk_space(parent: Path, size: int, remaining: int) -> None:
    # Keep the previous 4x allowance for a fresh install, including the archive.
    if shutil.disk_usage(parent).free < 3 * size + remaining:
        raise OSError(errno.ENOSPC, "Insufficient space for Manim")


def download_archive(client, url: str, parent: Path, manifest: dict) -> Path:
    size, digest = manifest["size"], manifest["sha256"]
    cache = parent / "downloads"
    if cache.is_symlink():
        raise ValueError("Invalid Manim download cache")
    cache.mkdir(exist_ok=True)
    archive = cache / f"{digest}.tar.gz"
    partial = cache / f"{digest}.tar.gz.part"
    for path in cache.iterdir():
        if re.fullmatch(r"[0-9a-f]{64}\.tar\.gz(?:\.part)?", path.name) and (
            path.is_symlink() or (path not in (archive, partial) and path.is_file())
        ):
            path.unlink()
    if archive.is_file():
        if _matches_archive(archive, size, digest):
            _check_disk_space(parent, size, 0)
            return archive
        archive.unlink()

    # Bound the full-download fallback for a bad range or a failed digest.
    for _ in range(2):
        offset = partial.stat().st_size if partial.is_file() else 0
        if offset > size:
            partial.unlink()
            offset = 0
        if offset < size:
            _check_disk_space(parent, size, size - offset)
            if not _download_remaining(client, url, partial, size, offset):
                partial.unlink(missing_ok=True)
                continue
        if partial.stat().st_size < size:
            import httpx

            raise httpx.ReadError("Manim archive ended before the signed size")
        if _matches_archive(partial, size, digest):
            _check_disk_space(parent, size, 0)
            partial.replace(archive)
            return archive
        partial.unlink()
    raise ValueError("Manim download verification failed")


def _download_remaining(client, url: str, partial: Path, size: int, offset: int) -> bool:
    headers = {"Accept-Encoding": "identity"}
    if offset:
        headers["Range"] = f"bytes={offset}-"
    with client.stream("GET", url, headers=headers) as response:
        if offset and response.status_code == 416:
            return False
        response.raise_for_status()
        if response.headers.get("Content-Encoding", "identity").lower() != "identity":
            return False
        if response.status_code == 206:
            if (
                not offset
                or response.headers.get("Content-Range") != f"bytes {offset}-{size - 1}/{size}"
            ):
                return False
        elif response.status_code == 200:
            offset = 0
        else:
            return False
        with partial.open("ab" if offset else "wb") as output:
            _check_disk_space(partial.parent, size, size - offset)
            received = offset
            for chunk in response.iter_raw():
                received += len(chunk)
                if received > size:
                    break
                output.write(chunk)
            else:
                return True
        partial.unlink()
        raise ValueError("Manim download exceeds the signed size")


def _activate_cached(parent: Path, digest: str) -> bool:
    for candidate in sorted(parent.glob(f"{digest}*")):
        if not _INSTALL_DIRECTORY.fullmatch(candidate.name):
            continue
        if component_ready(candidate, refresh=True):
            try:
                _validate_video(candidate)
            except (OSError, RuntimeError, subprocess.SubprocessError):
                logger.warning("Cached Manim component failed validation: %s", candidate)
                continue
            _activate(parent, candidate)
            return True
    return False


def install_archive(parent: Path, archive: Path, digest: str) -> None:
    # Conda rewrites absolute prefixes, so the new component stays in this
    # directory after installation. Keep old directories usable by live turns.
    destination = parent / digest
    if destination.exists() or destination.is_symlink():
        destination = parent / f"{digest}-{uuid4().hex}"
    destination.mkdir()
    try:
        (destination / ".installing").touch()
        with tarfile.open(archive, "r:gz") as bundle:
            bundle.extractall(destination, filter="data")
        prepare_runtime(destination)
        (destination / "format").write_text(str(FORMAT))
        (destination / ".installing").unlink()
        _activate(parent, destination)
    except BaseException:
        shutil.rmtree(destination, ignore_errors=True)
        raise


def _activate(parent: Path, destination: Path) -> None:
    pointer = parent / ".active.new"
    pointer.write_text(destination.name)
    pointer.replace(parent / "active")


def _check_runtime(directory: Path, *, refresh: bool) -> str:
    from deeptutor.services.manim_runtime import external_runtime, manim_runtime_issues

    runtime = external_runtime(_component_python(directory), directory)
    issues = manim_runtime_issues(runtime, include_tools=False, refresh=refresh)
    if issues:
        raise RuntimeError("; ".join(issues))
    for tool in ("ffmpeg", "latex", "dvisvgm", "ffprobe"):
        executable = shutil.which(tool, path=runtime.env["PATH"])
        if executable is None or not Path(executable).resolve().is_relative_to(directory.resolve()):
            raise RuntimeError(f"The renderer bundle is missing {tool}")
    return executable


def prepare_runtime(directory: Path) -> None:
    from deeptutor.services.manim_runtime import external_runtime

    runtime = external_runtime(_component_python(directory), directory)
    unpack = directory / (
        "Scripts/conda-unpack-script.py" if os.name == "nt" else "bin/conda-unpack"
    )
    subprocess.run([runtime.python, "-s", str(unpack)], env=runtime.env, check=True, timeout=300)
    _validate_video(directory)


def _validate_video(directory: Path) -> None:
    from deeptutor.services.manim_runtime import external_runtime

    ffprobe = _check_runtime(directory, refresh=True)
    runtime = external_runtime(_component_python(directory), directory)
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
            cwd=scratch,
            env=runtime.env,
            check=True,
            timeout=120,
        )
        video = next(Path(scratch).rglob("Check.mp4"), None)
        if video is None:
            raise RuntimeError("Manim did not produce the validation video")
        result = subprocess.run(
            [
                ffprobe,
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=codec_type",
                "-of",
                "csv=p=0",
                str(video),
            ],
            env=runtime.env,
            check=True,
            capture_output=True,
            timeout=15,
        )
        if result.stdout.strip() != b"video":
            raise RuntimeError("Manim validation output contains no video stream")
