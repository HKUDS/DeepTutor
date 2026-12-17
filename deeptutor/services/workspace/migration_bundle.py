"""Validate an untrusted data-migration export ZIP before anything is extracted.

Every entry must be a plain relative file or directory whose name cannot
alias another entry on any supported filesystem. Only files listed in the
manifest are extracted, each one streamed through its SHA-256 check.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
import re
import shutil
import stat
import unicodedata
import zipfile

from deeptutor.services.workspace.models import WorkspaceError

# Compressed upload, total uncompressed size and entry count of one bundle.
MAX_UPLOAD_BYTES = 1024**3
MAX_UNCOMPRESSED_BYTES = 4 * 1024**3
MAX_ENTRIES = 100_000
MAX_MANIFEST_BYTES = 64 * 1024**2
# Scratch space kept free beyond the extracted bytes.
DISK_HEADROOM_BYTES = 64 * 1024**2

_CHUNK = 1024 * 1024
_DIGEST = re.compile(r"[0-9a-f]{64}")
_WINDOWS_RESERVED = re.compile(
    r"(?:CON|PRN|AUX|NUL|COM[0-9¹²³]|LPT[0-9¹²³]|CONIN\$|CONOUT\$)", re.I
)
_WINDOWS_FORBIDDEN = set('<>:"|?*\\') | {chr(code) for code in range(32)}
_REPARSE_POINT = 0x400


class BundleError(WorkspaceError):
    """The ZIP is unreadable, unsafe or does not match its manifest."""


@dataclass(slots=True)
class Bundle:
    version: int
    app_version: str | None
    session_backend: str
    stores: dict[str, int]
    files: dict[str, str]
    pocketbase: bool
    plan: dict = field(default_factory=dict)


def _check_name(name: str) -> None:
    if not name or "\x00" in name:
        raise BundleError("The ZIP contains an entry without a valid name.")
    if "\\" in name:
        raise BundleError(f"The ZIP entry uses a Windows path separator: {name!r}.")
    if name.startswith("/") or re.match(r"[A-Za-z]:", name):
        raise BundleError(f"The ZIP contains an absolute path: {name!r}.")
    for part in name.rstrip("/").split("/"):
        if part in {"", ".", ".."}:
            raise BundleError(f"The ZIP contains an unsafe path: {name!r}.")
        if (
            part.endswith((".", " "))
            or any(char in _WINDOWS_FORBIDDEN for char in part)
            or _WINDOWS_RESERVED.fullmatch(part.split(".")[0].rstrip(" "))
            or len(part.encode("utf-8")) > 255
        ):
            raise BundleError(f"The ZIP contains a name that is not portable: {name!r}.")


def _alias_key(name: str) -> str:
    return unicodedata.normalize("NFC", name.rstrip("/")).casefold()


def safe_members(archive: zipfile.ZipFile) -> dict[str, zipfile.ZipInfo]:
    """Reject the whole archive unless every entry is safe; return its files."""
    entries = archive.infolist()
    if len(entries) > MAX_ENTRIES:
        raise BundleError(f"The ZIP has more than {MAX_ENTRIES:,} entries.")
    total = 0
    seen: set[str] = set()
    parents: set[str] = set()
    files: dict[str, zipfile.ZipInfo] = {}
    for info in entries:
        _check_name(info.filename)
        if info.flag_bits & 0x1:
            raise BundleError("Encrypted ZIP entries are not supported.")
        mode = info.external_attr >> 16
        if (info.create_system == 3 and stat.S_ISLNK(mode)) or (
            info.create_system == 0 and info.external_attr & _REPARSE_POINT
        ):
            raise BundleError(f"The ZIP contains a symbolic link: {info.filename!r}.")
        if info.create_system == 3 and stat.S_IFMT(mode) not in {0, stat.S_IFREG, stat.S_IFDIR}:
            raise BundleError(f"The ZIP contains a special file: {info.filename!r}.")
        key = _alias_key(info.filename)
        if key in seen:
            raise BundleError(f"The ZIP contains colliding names: {info.filename!r}.")
        seen.add(key)
        parts = key.split("/")
        parents.update("/".join(parts[:index]) for index in range(1, len(parts)))
        total += info.file_size
        if total > MAX_UNCOMPRESSED_BYTES:
            raise BundleError("The ZIP expands to more than 4 GiB.")
        if not info.is_dir():
            files[info.filename] = info
    if any(_alias_key(name) in parents for name in files):
        raise BundleError("The ZIP uses one name for both a file and a folder.")
    return files


def _store_path(store: str, relative: str) -> str:
    path = f"{store}/{relative}"
    _check_name(path)
    return path


def read_manifest(archive: zipfile.ZipFile, members: dict[str, zipfile.ZipInfo]) -> Bundle:
    info = members.get("manifest.json")
    if info is None:
        raise BundleError("This ZIP is not a DeepTutor data export (manifest.json is missing).")
    if info.file_size > MAX_MANIFEST_BYTES:
        raise BundleError("The export manifest is too large.")
    try:
        with archive.open(info) as handle:
            manifest = json.loads(handle.read(MAX_MANIFEST_BYTES + 1))
    except (OSError, zipfile.BadZipFile, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BundleError("The export manifest is unreadable.") from exc
    if not isinstance(manifest, dict):
        raise BundleError("The export manifest is invalid.")
    version = manifest.get("version")
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise BundleError("The export manifest version is invalid.")
    if version > 2:
        raise BundleError(
            "This ZIP was made by a newer DeepTutor. Update DeepTutor before importing it."
        )
    hashes = manifest.get("sha256")
    if not isinstance(hashes, dict):
        raise BundleError("The export manifest has no file checksums.")
    # Both versions key checksums by store, then by path inside that store.
    files: dict[str, str] = {}
    for store, listing in hashes.items():
        if not isinstance(store, str) or "/" in store or not isinstance(listing, dict):
            raise BundleError("The export manifest checksums are invalid.")
        for relative, digest in listing.items():
            if not isinstance(relative, str):
                raise BundleError("The export manifest checksums are invalid.")
            files[_store_path(store, relative)] = digest
    if version == 1:
        app_version = None
        backend = "pocketbase" if "pocketbase.json" in members else "sqlite"
        stores: dict[str, int] = {}
    else:
        app_version = manifest.get("app_version")
        backend = manifest.get("session_backend")
        declared = manifest.get("stores")
        if (
            not isinstance(app_version, str)
            or backend not in {"sqlite", "pocketbase"}
            or not isinstance(declared, dict)
        ):
            raise BundleError("The export manifest is missing its version information.")
        stores = {}
        for store, row in declared.items():
            schema = row.get("schema_version") if isinstance(row, dict) else None
            if not isinstance(schema, int) or isinstance(schema, bool):
                raise BundleError("The export manifest store versions are invalid.")
            stores[str(store)] = schema
    if any(
        not isinstance(digest, str) or not _DIGEST.fullmatch(digest) for digest in files.values()
    ):
        raise BundleError("The export manifest checksums are invalid.")
    keys = [_alias_key(path) for path in files]
    if len(set(keys)) != len(keys):
        raise BundleError("The export manifest checksums are invalid.")
    plan = manifest.get("plan")
    return Bundle(
        version=version,
        app_version=app_version,
        session_backend=backend,
        stores=stores,
        files=files,
        # A root PocketBase snapshot marks the backend even when unlisted or
        # mixed with a SQLite database.
        pocketbase=backend == "pocketbase" or "pocketbase.json" in members,
        plan=plan if isinstance(plan, dict) else {},
    )


def assert_free_space(directory: Path, needed: int) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(directory).free < needed + DISK_HEADROOM_BYTES:
        raise WorkspaceError("Not enough free disk space to import this ZIP.")


def verify_and_extract(
    archive: zipfile.ZipFile,
    members: dict[str, zipfile.ZipInfo],
    bundle: Bundle,
    destination: Path,
    *,
    extract: Callable[[str], bool],
) -> int:
    """Check every listed file; write the selected ones below ``destination``.

    Unlisted entries are ignored. Returns the number of extracted bytes.
    """
    missing = sorted(path for path in bundle.files if path not in members)
    if missing:
        raise BundleError(f"The ZIP is missing a file listed in its manifest: {missing[0]}.")
    selected = [path for path in bundle.files if extract(path)]
    assert_free_space(destination, sum(members[path].file_size for path in selected))
    written = 0
    for path, expected in bundle.files.items():
        info = members[path]
        target = destination / path if extract(path) else None
        digest = hashlib.sha256()
        size = 0
        try:
            if target is not None:
                target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as source:
                output = target.open("xb") if target is not None else None
                try:
                    for chunk in iter(lambda: source.read(_CHUNK), b""):
                        size += len(chunk)
                        if size > info.file_size:
                            raise BundleError(f"The ZIP entry is larger than declared: {path}.")
                        digest.update(chunk)
                        if output is not None:
                            output.write(chunk)
                finally:
                    if output is not None:
                        output.close()
        except (zipfile.BadZipFile, EOFError, OSError, ValueError) as exc:
            if isinstance(exc, WorkspaceError):
                raise
            raise BundleError(f"The ZIP is damaged and could not be read: {path}.") from exc
        if digest.hexdigest() != expected:
            raise BundleError(f"A file in the ZIP does not match its checksum: {path}.")
        if target is not None:
            written += size
    return written
