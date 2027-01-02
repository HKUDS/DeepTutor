"""Reject a release image whose /app payload was packed as empty files.

The linux/arm64 image for 1.7.4 kept the directory tree and shipped thousands
of 0-byte files, including entrypoint.sh (#2907). This checks the OCI archive
produced by the release build, before that archive is pushed.
"""

from __future__ import annotations

import gzip
import io
import json
from pathlib import Path
import sys
import tarfile

IMAGE_INDEX_TYPES = {
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
}
IMAGE_MANIFEST_TYPES = {
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json",
}
GZIP_LAYER_SUFFIXES = ("+gzip", ".gzip")
TAR_LAYER_SUFFIXES = ("tar", "tar+gzip")
REQUIRED_BYTES = {
    "app/entrypoint.sh": 1000,
    "app/deeptutor/api/run_server.py": 1,
    "app/requirements.txt": 1,
}
REQUIRED_ARCHITECTURES = ("amd64", "arm64")


class ImageArchiveError(Exception):
    """The archive is readable and its payload failed the emptiness check."""


def normalize_member(name: str) -> str:
    normalized = name.replace("\\", "/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    return normalized.lstrip("/")


def _app_member(name: str) -> str:
    normalized = normalize_member(name)
    if normalized == "app" or normalized.startswith("app/"):
        return normalized
    return ""


def _layer_record(info: tarfile.TarInfo) -> tuple[str, str, int] | None:
    """Classify one tar entry.

    A whiteout names something to hide in lower layers. An opaque marker hides
    every child of its directory in lower layers. Replacing ``/app`` writes
    ``.wh.app`` in the parent directory, which is the archive root rather than
    a path under ``app/``; a root opaque marker hides that tree too. Files
    added by this same layer are returned separately so those markers cannot
    hide them.
    """
    name = normalize_member(info.name)
    if not name:
        return None
    parent, _, base = name.rpartition("/")
    if base == ".wh..wh..opq":
        if not parent:
            return ("opaque", "app", 0)
        tracked = _app_member(parent)
        return ("opaque", tracked, 0) if tracked else None
    if base.startswith(".wh."):
        deleted = base[4:]
        if not deleted:
            return None
        target = f"{parent}/{deleted}" if parent else deleted
        tracked = _app_member(target)
        return ("whiteout", tracked, 0) if tracked else None
    if info.isdir():
        return None
    tracked = _app_member(name)
    return ("file", tracked, info.size) if tracked else None


def _hide_lower(files: dict[str, int], prefixes: list[str], additions: dict[str, int]) -> None:
    for key in list(files):
        if key in additions:
            continue
        if any(key == prefix or key.startswith(f"{prefix}/") for prefix in prefixes):
            del files[key]


def apply_layer(files: dict[str, int], stream: io.BufferedIOBase, media_type: str) -> None:
    """Apply one OCI layer. Whiteouts hide lower layers only.

    A directory whiteout removes that directory's descendants from earlier
    layers. A file added in this layer stays even when the same layer also
    carries a whiteout or an opaque marker for it, and even when that marker
    is the last tar entry. See OCI image-spec layer whiteouts.
    """
    gzip_file = None
    if any(media_type.endswith(suffix) for suffix in GZIP_LAYER_SUFFIXES):
        gzip_file = gzip.GzipFile(fileobj=stream)
        layer: io.BufferedIOBase = gzip_file
    elif media_type.endswith("tar"):
        layer = stream
    else:
        return
    additions: dict[str, int] = {}
    hidden: list[str] = []
    try:
        with tarfile.open(fileobj=layer, mode="r|") as archive:
            for info in archive:
                record = _layer_record(info)
                if record is None:
                    continue
                kind, path, size = record
                if kind == "file":
                    additions[path] = size
                else:
                    hidden.append(path)
    finally:
        if gzip_file is not None:
            gzip_file.close()
    _hide_lower(files, hidden, additions)
    files.update(additions)


def _blob(archive: tarfile.TarFile, digest: str) -> io.BufferedIOBase:
    if not digest.startswith("sha256:"):
        raise ImageArchiveError(f"unsupported digest {digest}")
    member_name = f"blobs/sha256/{digest.split(':', 1)[1]}"
    try:
        member = archive.getmember(member_name)
    except KeyError as exc:
        raise ImageArchiveError(f"missing blob {digest}") from exc
    extracted = archive.extractfile(member)
    if extracted is None:
        raise ImageArchiveError(f"missing blob {digest}")
    return extracted


def _json_blob(archive: tarfile.TarFile, digest: str) -> dict:
    with _blob(archive, digest) as stream:
        return json.loads(stream.read().decode("utf-8"))


def _walk_manifest(
    archive: tarfile.TarFile,
    document: dict,
    platforms: dict[str, dict[str, int]],
) -> None:
    media_type = document.get("mediaType", "")
    if media_type in IMAGE_INDEX_TYPES or "manifests" in document and "layers" not in document:
        for entry in document.get("manifests", []):
            nested = _json_blob(archive, entry["digest"])
            nested.setdefault("mediaType", entry.get("mediaType", ""))
            if "platform" not in nested and "platform" in entry:
                nested["platform"] = entry["platform"]
            _walk_manifest(archive, nested, platforms)
        return
    if media_type and media_type not in IMAGE_MANIFEST_TYPES and "layers" not in document:
        return
    platform = document.get("platform") or {}
    if platform.get("os") != "linux":
        return
    architecture = platform.get("architecture")
    if architecture not in REQUIRED_ARCHITECTURES:
        return
    files: dict[str, int] = {}
    for layer in document.get("layers", []):
        layer_type = layer.get("mediaType", "")
        if not any(layer_type.endswith(suffix) for suffix in TAR_LAYER_SUFFIXES):
            continue
        with _blob(archive, layer["digest"]) as stream:
            apply_layer(files, stream, layer_type)
    current = platforms.get(architecture)
    if current and "app/entrypoint.sh" in current and "app/entrypoint.sh" not in files:
        return
    platforms[architecture] = files


def platforms_in_archive(archive: tarfile.TarFile) -> dict[str, dict[str, int]]:
    try:
        index_member = archive.getmember("index.json")
    except KeyError as exc:
        raise ImageArchiveError("archive has no index.json; expected an OCI image layout") from exc
    extracted = archive.extractfile(index_member)
    if extracted is None:
        raise ImageArchiveError("archive has no index.json; expected an OCI image layout")
    index = json.loads(extracted.read().decode("utf-8"))
    platforms: dict[str, dict[str, int]] = {}
    _walk_manifest(archive, index, platforms)
    return platforms


def assert_platform_payload(architecture: str, files: dict[str, int]) -> None:
    label = f"linux/{architecture}"
    for path, minimum in REQUIRED_BYTES.items():
        size = files.get(path)
        if size is None:
            raise ImageArchiveError(f"{label} is missing {path}")
        if size < minimum:
            raise ImageArchiveError(f"{label} {path} is {size} bytes; expected at least {minimum}")
    empty = sorted(
        path
        for path, size in files.items()
        if path.startswith("app/deeptutor/") and size == 0 and not path.endswith("/__init__.py")
    )
    if empty:
        sample = ", ".join(empty[:5])
        raise ImageArchiveError(
            f"{label} has {len(empty)} empty files under app/deeptutor ({sample})"
        )


def check_image_archive(path: Path) -> None:
    with tarfile.open(path, "r") as archive:
        platforms = platforms_in_archive(archive)
    for architecture in REQUIRED_ARCHITECTURES:
        files = platforms.get(architecture)
        if files is None:
            raise ImageArchiveError(f"archive has no linux/{architecture} image")
        assert_platform_payload(architecture, files)


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: assert_image_archive_nonempty.py IMAGE.oci.tar", file=sys.stderr)
        return 2
    try:
        check_image_archive(Path(sys.argv[1]))
    except ImageArchiveError as exc:
        print(f"image archive rejected: {exc}", file=sys.stderr)
        return 1
    print("image archive contains non-empty linux/amd64 and linux/arm64 payloads")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
