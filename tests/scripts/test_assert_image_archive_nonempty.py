from __future__ import annotations

import gzip
import hashlib
import io
import json
from pathlib import Path
import tarfile

import pytest

from scripts.assert_image_archive_nonempty import (
    ImageArchiveError,
    check_image_archive,
)


def _tar_bytes(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        for name, payload in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(payload)
            archive.addfile(info, io.BytesIO(payload))
    return buffer.getvalue()


def _gzip_tar(files: dict[str, bytes]) -> bytes:
    return gzip.compress(_tar_bytes(files))


def _oci_archive(
    path: Path, platforms: dict[str, list[dict[str, bytes]]], extra_manifests=None
) -> None:
    blobs: dict[str, bytes] = {}

    def add_blob(payload: bytes) -> str:
        digest = hashlib.sha256(payload).hexdigest()
        blobs[digest] = payload
        return f"sha256:{digest}"

    manifests = []
    for architecture, layers in platforms.items():
        layer_descriptors = []
        for files in layers:
            layer = _gzip_tar(files)
            layer_descriptors.append(
                {
                    "mediaType": "application/vnd.oci.image.layer.v1.tar+gzip",
                    "digest": add_blob(layer),
                    "size": len(layer),
                }
            )
        config = add_blob(b"{}")
        manifest = {
            "schemaVersion": 2,
            "mediaType": "application/vnd.oci.image.manifest.v1+json",
            "config": {
                "mediaType": "application/vnd.oci.image.config.v1+json",
                "digest": config,
                "size": 2,
            },
            "layers": layer_descriptors,
        }
        raw = json.dumps(manifest).encode("utf-8")
        manifests.append(
            {
                "mediaType": manifest["mediaType"],
                "digest": add_blob(raw),
                "size": len(raw),
                "platform": {"architecture": architecture, "os": "linux"},
            }
        )
    manifests.extend(extra_manifests or [])
    index = {
        "schemaVersion": 2,
        "mediaType": "application/vnd.oci.image.index.v1+json",
        "manifests": manifests,
    }
    with tarfile.open(path, "w") as archive:
        index_bytes = json.dumps(index).encode("utf-8")
        info = tarfile.TarInfo("index.json")
        info.size = len(index_bytes)
        archive.addfile(info, io.BytesIO(index_bytes))
        layout = b'{"imageLayoutVersion":"1.0.0"}'
        layout_info = tarfile.TarInfo("oci-layout")
        layout_info.size = len(layout)
        archive.addfile(layout_info, io.BytesIO(layout))
        for digest, payload in blobs.items():
            blob_info = tarfile.TarInfo(f"blobs/sha256/{digest}")
            blob_info.size = len(payload)
            archive.addfile(blob_info, io.BytesIO(payload))


def _healthy_files() -> dict[str, bytes]:
    return {
        "app/entrypoint.sh": b"#!/bin/sh\n" + b"echo ready\n" * 120,
        "app/deeptutor/__init__.py": b"",
        "app/deeptutor/api/run_server.py": b"print('ok')\n",
        "app/requirements.txt": b"fastapi\n",
    }


def test_accepts_both_platforms_and_empty_package_init(tmp_path: Path) -> None:
    archive = tmp_path / "image.tar"
    files = _healthy_files()
    _oci_archive(archive, {"amd64": [files], "arm64": [files]})
    check_image_archive(archive)


def test_later_layer_replaces_an_empty_entrypoint(tmp_path: Path) -> None:
    archive = tmp_path / "image.tar"
    empty = {"app/entrypoint.sh": b""}
    _oci_archive(
        archive,
        {"amd64": [empty, _healthy_files()], "arm64": [empty, _healthy_files()]},
    )
    check_image_archive(archive)


def test_rejects_a_zero_byte_arm64_entrypoint(tmp_path: Path) -> None:
    archive = tmp_path / "image.tar"
    broken = _healthy_files()
    broken["app/entrypoint.sh"] = b""
    _oci_archive(archive, {"amd64": [_healthy_files()], "arm64": [broken]})
    with pytest.raises(ImageArchiveError, match="linux/arm64 app/entrypoint.sh is 0 bytes"):
        check_image_archive(archive)


def test_rejects_empty_python_files_other_than_init(tmp_path: Path) -> None:
    archive = tmp_path / "image.tar"
    broken = _healthy_files()
    broken["app/deeptutor/api/routes.py"] = b""
    _oci_archive(archive, {"amd64": [_healthy_files()], "arm64": [broken]})
    with pytest.raises(ImageArchiveError, match="empty files under app/deeptutor"):
        check_image_archive(archive)


def test_rejects_an_archive_missing_arm64(tmp_path: Path) -> None:
    archive = tmp_path / "image.tar"
    _oci_archive(archive, {"amd64": [_healthy_files()]})
    with pytest.raises(ImageArchiveError, match="no linux/arm64"):
        check_image_archive(archive)


def test_directory_whiteout_removes_files_from_the_deleted_directory(tmp_path: Path) -> None:
    archive = tmp_path / "image.tar"
    lower = _healthy_files()
    lower["app/deeptutor/gone/empty.py"] = b""
    upper = {"app/deeptutor/.wh.gone": b""}
    _oci_archive(archive, {"amd64": [lower, upper], "arm64": [lower, upper]})
    check_image_archive(archive)


def test_opaque_marker_keeps_a_file_added_in_the_same_layer(tmp_path: Path) -> None:
    archive = tmp_path / "image.tar"
    lower = _healthy_files()
    lower["app/deeptutor/api/run_server.py"] = b""
    # Insertion order is tar order: the restored file is written, then the marker.
    upper = {
        "app/deeptutor/api/run_server.py": b"print('ok')\n",
        "app/deeptutor/api/.wh..wh..opq": b"",
    }
    _oci_archive(archive, {"amd64": [lower, upper], "arm64": [lower, upper]})
    check_image_archive(archive)


def test_replacing_the_app_directory_drops_files_removed_from_the_lower_layer(
    tmp_path: Path,
) -> None:
    archive = tmp_path / "image.tar"
    lower = _healthy_files()
    lower["app/deeptutor/legacy/empty.py"] = b""
    # The whiteout sits beside app/, and it is the last tar entry. Files this
    # layer writes stay; the empty file from the lower layer does not.
    upper = {**_healthy_files(), ".wh.app": b""}
    _oci_archive(archive, {"amd64": [lower, upper], "arm64": [lower, upper]})
    check_image_archive(archive)


def test_whiteout_keeps_a_file_restored_in_the_same_layer(tmp_path: Path) -> None:
    archive = tmp_path / "image.tar"
    lower = _healthy_files()
    lower["app/deeptutor/api/run_server.py"] = b""
    upper = {
        "app/deeptutor/api/run_server.py": b"print('ok')\n",
        "app/deeptutor/api/.wh.run_server.py": b"",
    }
    _oci_archive(archive, {"amd64": [lower, upper], "arm64": [lower, upper]})
    check_image_archive(archive)


def test_ignores_attestation_manifests_without_a_linux_platform(tmp_path: Path) -> None:
    archive = tmp_path / "image.tar"
    files = _healthy_files()
    note = json.dumps({"mediaType": "application/vnd.in-toto+json"}).encode("utf-8")
    digest = hashlib.sha256(note).hexdigest()
    _oci_archive(
        archive,
        {"amd64": [files], "arm64": [files]},
        extra_manifests=[
            {
                "mediaType": "application/vnd.in-toto+json",
                "digest": f"sha256:{digest}",
                "size": len(note),
            }
        ],
    )
    with tarfile.open(archive, "a") as bundle:
        info = tarfile.TarInfo(f"blobs/sha256/{digest}")
        info.size = len(note)
        bundle.addfile(info, io.BytesIO(note))
    check_image_archive(archive)
