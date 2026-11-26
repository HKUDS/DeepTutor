"""Workspace file manager: grant bookkeeping and write-side safety.

Covers the explicit-grant model, path confinement, the protected-surface
refusals, upload limits and the soft-delete/restore round trip. Fixtures
mirror ``test_content_workspace``: a private ``PathService`` per test so no
real account tree is touched.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from deeptutor.multi_user.context import reset_current_user, set_current_user
from deeptutor.multi_user.models import CurrentUser, UserScope
from deeptutor.services.path_service import PathService
from deeptutor.services.workspace import ContentWorkspaceService, WorkspaceError, file_grants, files


@pytest.fixture
def workspace_service(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from deeptutor.services.workspace import service as service_module

    paths = PathService(workspace_root=tmp_path / "runtime")
    paths.ensure_all_directories()
    monkeypatch.setattr(service_module, "get_path_service", lambda: paths)
    monkeypatch.delenv("DEEPTUTOR_WORKSPACE_ROOT", raising=False)
    monkeypatch.delenv("DEEPTUTOR_WORKSPACE_ALLOWED_ROOTS", raising=False)

    from deeptutor.services.workspace import file_grants as grants_module

    monkeypatch.setattr(grants_module, "get_path_service", lambda: paths)
    return ContentWorkspaceService(), paths


@pytest.fixture(autouse=True)
def _user(tmp_path: Path):
    token = set_current_user(
        CurrentUser(
            id="u_files_test",
            username="files-test",
            role="admin",
            scope=UserScope("admin", "u_files_test", tmp_path),
        )
    )
    yield
    reset_current_user(token)


# ── grants ──────────────────────────────────────────────────────────────────


def test_write_without_grant_is_refused(workspace_service) -> None:
    service, _ = workspace_service
    binding = service.current_binding(ensure_output=True)

    with pytest.raises(file_grants.FileGrantError, match="not enabled"):
        file_grants.require_file_grant(binding.workspace_id)


def test_grant_round_trip(workspace_service) -> None:
    service, _ = workspace_service
    binding = service.current_binding(ensure_output=True)

    assert file_grants.grant_status(binding.workspace_id)["granted"] is False
    granted = file_grants.grant_files(binding.workspace_id)

    assert granted["granted"] is True
    assert file_grants.has_file_grant(binding.workspace_id) is True
    file_grants.require_file_grant(binding.workspace_id)  # no raise

    revoked = file_grants.revoke_files(binding.workspace_id)
    assert revoked["granted"] is False
    with pytest.raises(file_grants.FileGrantError):
        file_grants.require_file_grant(binding.workspace_id)


def test_grant_is_per_workspace(workspace_service, tmp_path: Path) -> None:
    service, _ = workspace_service
    first = service.current_binding(ensure_output=True)
    other = tmp_path / "second-workspace"
    other.mkdir()
    second = service.set_workspace(other)

    file_grants.grant_files(first.workspace_id)

    assert file_grants.has_file_grant(first.workspace_id) is True
    assert file_grants.has_file_grant(second.workspace_id) is False


# ── listing ─────────────────────────────────────────────────────────────────


def test_listing_hides_protected_entries(workspace_service) -> None:
    service, _ = workspace_service
    binding = service.current_binding(ensure_output=True)

    (binding.root / "notes").mkdir()
    (binding.root / "notes" / "a.md").write_text("hello", encoding="utf-8")
    (binding.root / ".deeptutor").mkdir(exist_ok=True)
    (binding.root / ".deeptutor" / "session.db").write_bytes(b"db")
    (binding.root / "legacy.db").write_bytes(b"db")
    (binding.root / "skills").mkdir()
    (binding.root / "skills" / "probe.md").write_text("skill", encoding="utf-8")

    listing = files.list_managed_entries(service, binding, ".")

    names = {row["name"] for row in listing["entries"]}
    assert "notes" in names
    assert ".deeptutor" not in names
    assert "legacy.db" not in names
    assert "skills" not in names


# ── create folder ───────────────────────────────────────────────────────────


def test_create_folder_requires_grant_then_works(workspace_service) -> None:
    service, _ = workspace_service
    binding = service.current_binding(ensure_output=True)

    with pytest.raises(file_grants.FileGrantError):
        files.create_folder(service, binding, "题库/历年")
    file_grants.grant_files(binding.workspace_id)

    created = files.create_folder(service, binding, "题库/历年")

    assert created["kind"] == "directory"
    assert (binding.root / "题库" / "历年").is_dir()


def test_create_folder_refuses_escaping_paths(workspace_service) -> None:
    service, _ = workspace_service
    binding = service.current_binding(ensure_output=True)
    file_grants.grant_files(binding.workspace_id)

    with pytest.raises(files.FileManagerError, match="internal|cannot leave"):
        files.create_folder(service, binding, ".deeptutor/escape")
    with pytest.raises(files.FileManagerError, match="cannot leave"):
        files.create_folder(service, binding, "../outside")
    with pytest.raises(files.FileManagerError, match="cannot leave"):
        files.create_folder(service, binding, "a/b/c.txt/../..")


def test_create_folder_refuses_duplicate(workspace_service) -> None:
    service, _ = workspace_service
    binding = service.current_binding(ensure_output=True)
    file_grants.grant_files(binding.workspace_id)
    (binding.root / "notes").mkdir()

    with pytest.raises(files.FileManagerError, match="already exists"):
        files.create_folder(service, binding, "notes")


# ── upload ──────────────────────────────────────────────────────────────────


def test_upload_round_trip_and_overwrite(workspace_service) -> None:
    service, _ = workspace_service
    binding = service.current_binding(ensure_output=True)
    file_grants.grant_files(binding.workspace_id)
    (binding.root / "题库").mkdir()

    saved = files.save_upload(service, binding, "题库", "总汇.md", "第一版".encode("utf-8"))
    assert saved["size_bytes"] == len("第一版".encode("utf-8"))

    files.save_upload(service, binding, "题库", "总汇.md", "第二版更长".encode("utf-8"))
    assert (binding.root / "题库" / "总汇.md").read_text(encoding="utf-8") == "第二版更长"


def test_upload_rejects_oversize_and_bad_names(workspace_service) -> None:
    service, _ = workspace_service
    binding = service.current_binding(ensure_output=True)
    file_grants.grant_files(binding.workspace_id)

    with pytest.raises(files.FileManagerError, match="50 MB"):
        files.save_upload(service, binding, ".", "big.bin", b"x" * (50 * 1024 * 1024 + 1))
    with pytest.raises(files.FileManagerError, match="path separators"):
        files.save_upload(service, binding, ".", "a/b.txt", b"x")
    with pytest.raises(files.FileManagerError, match="file type"):
        files.save_upload(service, binding, ".", "dump.db", b"x")


def test_upload_targets_must_exist(workspace_service) -> None:
    service, _ = workspace_service
    binding = service.current_binding(ensure_output=True)
    file_grants.grant_files(binding.workspace_id)

    with pytest.raises(files.FileManagerError, match="does not exist"):
        files.save_upload(service, binding, "missing-dir", "a.md", b"x")


# ── rename ──────────────────────────────────────────────────────────────────


def test_rename_keeps_directory_and_refuses_collisions(workspace_service) -> None:
    service, _ = workspace_service
    binding = service.current_binding(ensure_output=True)
    file_grants.grant_files(binding.workspace_id)
    (binding.root / "旧名").mkdir()
    (binding.root / "已有").mkdir()

    renamed = files.rename_entry(service, binding, "旧名", "新名")
    assert renamed["path"] == "新名"
    assert (binding.root / "新名").is_dir() is True
    assert (binding.root / "旧名").exists() is False

    with pytest.raises(files.FileManagerError, match="already exists"):
        files.rename_entry(service, binding, "新名", "已有")


def test_rename_cannot_target_protected_suffix(workspace_service) -> None:
    service, _ = workspace_service
    binding = service.current_binding(ensure_output=True)
    file_grants.grant_files(binding.workspace_id)
    (binding.root / "a.txt").write_text("x", encoding="utf-8")

    with pytest.raises(files.FileManagerError, match="file type"):
        files.rename_entry(service, binding, "a.txt", "a.db")


# ── soft delete and restore ─────────────────────────────────────────────────


def test_trash_and_restore_round_trip(workspace_service) -> None:
    service, _ = workspace_service
    binding = service.current_binding(ensure_output=True)
    file_grants.grant_files(binding.workspace_id)
    (binding.root / "题库").mkdir()
    (binding.root / "题库" / "真题.md").write_text("题目", encoding="utf-8")

    trashed = files.trash_entry(service, binding, "题库/真题.md")
    assert trashed["trashed"] is True
    assert (binding.root / "题库" / "真题.md").exists() is False

    listing = files.list_managed_entries(service, binding, "题库")
    assert listing["entries"] == []

    trash = files.list_trash(service, binding)
    assert len(trash["batches"]) == 1
    assert trash["batches"][0]["items"][0]["name"] == "真题.md"

    restored = files.restore_entry(
        service, binding, trash["batches"][0]["batch"], "真题.md", "题库"
    )
    assert restored["path"] == "题库/真题.md"
    assert (binding.root / "题库" / "真题.md").read_text(encoding="utf-8") == "题目"


def test_trash_refuses_protected_paths(workspace_service) -> None:
    service, _ = workspace_service
    binding = service.current_binding(ensure_output=True)
    file_grants.grant_files(binding.workspace_id)
    (binding.root / ".deeptutor").mkdir(exist_ok=True)
    (binding.root / "cache.db").write_bytes(b"db")

    with pytest.raises(files.FileManagerError, match="internal"):
        files.trash_entry(service, binding, ".deeptutor/data")
    with pytest.raises(files.FileManagerError, match="file type|Database"):
        files.trash_entry(service, binding, "cache.db")


def test_restore_rejects_bad_batch(workspace_service) -> None:
    service, _ = workspace_service
    binding = service.current_binding(ensure_output=True)
    file_grants.grant_files(binding.workspace_id)

    with pytest.raises(files.FileManagerError, match="invalid"):
        files.restore_entry(service, binding, "../../etc", "x")
    with pytest.raises(files.FileManagerError, match="no longer exists|invalid"):
        files.restore_entry(service, binding, "20200101-000000", "no-such-file")


# ── preview ─────────────────────────────────────────────────────────────────


def test_preview_reads_managed_text_only(workspace_service) -> None:
    service, _ = workspace_service
    binding = service.current_binding(ensure_output=True)
    (binding.root / "note.md").write_text("内容", encoding="utf-8")
    (binding.root / ".deeptutor").mkdir(exist_ok=True)
    (binding.root / ".deeptutor" / "secret.md").write_text("secret", encoding="utf-8")

    payload = files.read_managed_text(service, binding, "note.md")
    assert "内容" in str(payload.get("content", ""))

    with pytest.raises(files.FileManagerError, match="internal"):
        files.read_managed_text(service, binding, ".deeptutor/secret.md")
