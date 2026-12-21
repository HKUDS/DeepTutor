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

    item = trash["batches"][0]["items"][0]
    restored = files.restore_entry(
        service, binding, trash["batches"][0]["batch"], item["slot"], "题库"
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
        files.restore_entry(service, binding, "20200101-000000", "no-such-slot")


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


# ── root destination (regression: #review root 400) ─────────────────────────


def test_upload_into_workspace_root(workspace_service) -> None:
    """The workspace root is a legitimate upload target, not a stray ``.``.

    ``_normalise_relative`` rejects ``"."`` because a file path may never be
    empty; the *destination directory* default is the root, so it must bypass
    that normalisation instead of failing with "cannot leave the workspace".
    """
    service, _ = workspace_service
    binding = service.current_binding(ensure_output=True)
    file_grants.grant_files(binding.workspace_id)

    saved = files.save_upload(service, binding, ".", "root.md", "根目录".encode("utf-8"))
    assert saved["path"] == "root.md"
    assert (binding.root / "root.md").read_text(encoding="utf-8") == "根目录"

    # The empty string is the history-file default and must behave the same.
    saved_blank = files.save_upload(service, binding, "", "root2.md", b"x")
    assert saved_blank["path"] == "root2.md"


def test_restore_into_workspace_root(workspace_service) -> None:
    """Restoring with the default destination returns to the original folder."""
    service, _ = workspace_service
    binding = service.current_binding(ensure_output=True)
    file_grants.grant_files(binding.workspace_id)
    (binding.root / "loose.md").write_text("root file", encoding="utf-8")

    trashed = files.trash_entry(service, binding, "loose.md")
    assert (binding.root / "loose.md").exists() is False

    item = files.list_trash(service, binding)["batches"][0]["items"][0]
    restored = files.restore_entry(service, binding, trashed["batch"], item["slot"])
    assert restored["path"] == "loose.md"
    assert (binding.root / "loose.md").read_text(encoding="utf-8") == "root file"


def test_restore_returns_to_original_subfolder(workspace_service) -> None:
    """A deleted file goes back where it came from, not to the browse folder."""
    service, _ = workspace_service
    binding = service.current_binding(ensure_output=True)
    file_grants.grant_files(binding.workspace_id)
    (binding.root / "题库").mkdir()
    (binding.root / "题库" / "真题.md").write_text("题目", encoding="utf-8")

    trashed = files.trash_entry(service, binding, "题库/真题.md")
    assert trashed["trash_path"].startswith(".deeptutor/trash/")
    # The entry lives in its own slot; the original path is recorded in the
    # batch manifest so restore knows where it came from.
    assert "/entries/" in trashed["trash_path"]
    item = files.list_trash(service, binding)["batches"][0]["items"][0]
    assert item["original"] == "题库/真题.md"

    item = files.list_trash(service, binding)["batches"][0]["items"][0]
    restored = files.restore_entry(service, binding, trashed["batch"], item["slot"])
    assert restored["path"] == "题库/真题.md"
    assert (binding.root / "题库" / "真题.md").read_text(encoding="utf-8") == "题目"


def test_same_name_in_two_folders_does_not_collide(workspace_service) -> None:
    service, _ = workspace_service
    binding = service.current_binding(ensure_output=True)
    file_grants.grant_files(binding.workspace_id)
    for folder in ("甲", "乙"):
        (binding.root / folder).mkdir()
        (binding.root / folder / "同名.md").write_text(folder, encoding="utf-8")

    first = files.trash_entry(service, binding, "甲/同名.md")
    second = files.trash_entry(service, binding, "乙/同名.md")

    assert first["trash_path"] != second["trash_path"]
    listing = files.list_managed_entries(service, binding, "甲")
    assert listing["entries"] == []


def test_trash_listing_exposes_original_path(workspace_service) -> None:
    service, _ = workspace_service
    binding = service.current_binding(ensure_output=True)
    file_grants.grant_files(binding.workspace_id)
    (binding.root / "notes").mkdir()
    (binding.root / "notes" / "a.md").write_text("x", encoding="utf-8")
    files.trash_entry(service, binding, "notes/a.md")

    trash = files.list_trash(service, binding)
    item = trash["batches"][0]["items"][0]
    assert item["original"] == "notes/a.md"
    assert item["slot"]


def test_restore_keeps_original_name(workspace_service) -> None:
    """A restore uses the recorded name, never a trash-side suffix."""
    service, _ = workspace_service
    binding = service.current_binding(ensure_output=True)
    file_grants.grant_files(binding.workspace_id)
    (binding.root / "dup.md").write_text("v1", encoding="utf-8")

    trashed = files.trash_entry(service, binding, "dup.md")
    item = files.list_trash(service, binding)["batches"][0]["items"][0]
    restored = files.restore_entry(service, binding, trashed["batch"], item["slot"])

    assert restored["name"] == "dup.md"
    assert (binding.root / "dup.md").read_text(encoding="utf-8") == "v1"


def test_preview_refuses_database_suffix(workspace_service) -> None:
    """The listing hides ``.db``; the preview must refuse it too."""
    service, _ = workspace_service
    binding = service.current_binding(ensure_output=True)

    with pytest.raises(files.FileManagerError, match="file type|Database"):
        files.read_managed_text(service, binding, "cache.sqlite3")


# ── folder trash / restore (regression: folders vanished from trash) ─────────


def test_trash_empty_folder_appears_and_restores(workspace_service) -> None:
    """An empty folder must be listed and restorable, not silently dropped."""
    service, _ = workspace_service
    binding = service.current_binding(ensure_output=True)
    file_grants.grant_files(binding.workspace_id)
    (binding.root / "空文件夹").mkdir()

    trashed = files.trash_entry(service, binding, "空文件夹")
    assert "空文件夹" in trashed["trash_path"]

    trash = files.list_trash(service, binding)
    items = [i for b in trash["batches"] for i in b["items"]]
    assert len(items) == 1
    assert items[0]["original"] == "空文件夹"
    assert items[0]["kind"] == "directory"

    restored = files.restore_entry(service, binding, trashed["batch"], items[0]["slot"])
    assert restored["path"] == "空文件夹"
    assert (binding.root / "空文件夹").is_dir()


def test_trash_folder_with_children_restores_whole(workspace_service) -> None:
    """A deleted folder is one trash row, and restoring it brings the tree back."""
    service, _ = workspace_service
    binding = service.current_binding(ensure_output=True)
    file_grants.grant_files(binding.workspace_id)
    (binding.root / "题库").mkdir()
    (binding.root / "题库" / "真题.md").write_text("题目", encoding="utf-8")
    (binding.root / "题库" / "解析.md").write_text("解析", encoding="utf-8")

    trashed = files.trash_entry(service, binding, "题库")
    assert (binding.root / "题库").exists() is False

    trash = files.list_trash(service, binding)
    items = [i for b in trash["batches"] for i in b["items"]]
    # One row for the folder — its children are not listed separately.
    assert len(items) == 1
    assert items[0]["original"] == "题库"
    assert items[0]["kind"] == "directory"

    restored = files.restore_entry(service, binding, trashed["batch"], items[0]["slot"])
    assert restored["path"] == "题库"
    assert (binding.root / "题库" / "真题.md").read_text(encoding="utf-8") == "题目"
    assert (binding.root / "题库" / "解析.md").read_text(encoding="utf-8") == "解析"


def test_restore_recreates_missing_parent_folder(workspace_service) -> None:
    """Restoring a file whose parent was trashed must not 400 on the missing dir."""
    service, _ = workspace_service
    binding = service.current_binding(ensure_output=True)
    file_grants.grant_files(binding.workspace_id)
    (binding.root / "外").mkdir()
    (binding.root / "外" / "内").mkdir()
    (binding.root / "外" / "内" / "a.md").write_text("x", encoding="utf-8")

    # Trash the file, then trash the whole parent tree.
    trashed_file = files.trash_entry(service, binding, "外/内/a.md")
    files.trash_entry(service, binding, "外")
    assert (binding.root / "外").exists() is False

    # The file's own slot must still restore, rebuilding the missing parents.
    restored = files.restore_entry(service, binding, trashed_file["batch"], trashed_file["slot"])
    assert restored["path"] == "外/内/a.md"
    assert (binding.root / "外" / "内" / "a.md").read_text(encoding="utf-8") == "x"


def test_each_delete_in_a_batch_is_its_own_row(workspace_service) -> None:
    """Two same-named files deleted in one second stay distinguishable."""
    service, _ = workspace_service
    binding = service.current_binding(ensure_output=True)
    file_grants.grant_files(binding.workspace_id)
    for folder in ("甲", "乙"):
        (binding.root / folder).mkdir()
        (binding.root / folder / "同名.md").write_text(folder, encoding="utf-8")

    first = files.trash_entry(service, binding, "甲/同名.md")
    second = files.trash_entry(service, binding, "乙/同名.md")
    assert first["slot"] != second["slot"]

    items = [
        i
        for b in files.list_trash(service, binding)["batches"]
        if b["batch"] == first["batch"]
        for i in b["items"]
    ]
    assert sorted(i["original"] for i in items) == ["乙/同名.md", "甲/同名.md"]
    # Restore one and leave the other alone.
    target = next(i for i in items if i["original"] == "甲/同名.md")
    files.restore_entry(service, binding, first["batch"], target["slot"])
    assert (binding.root / "甲" / "同名.md").read_text(encoding="utf-8") == "甲"
    assert (binding.root / "乙" / "同名.md").exists() is False


@pytest.mark.parametrize("name", ["report.1", "data.2", "v1.10", "a.b.c", "正常.md"])
def test_restore_keeps_names_that_look_like_collision_suffixes(
    workspace_service, name: str
) -> None:
    """A trailing ``.N`` is part of the name, not a trash collision marker.

    Once slot directories carry the identity, the trash never appends ``.1`` /
    ``.2``; stripping a numeric tail would corrupt ``report.1`` or ``v1.10``.
    """
    service, _ = workspace_service
    binding = service.current_binding(ensure_output=True)
    file_grants.grant_files(binding.workspace_id)
    (binding.root / name).write_text("payload", encoding="utf-8")

    trashed = files.trash_entry(service, binding, name)
    item = next(
        item
        for batch in files.list_trash(service, binding)["batches"]
        if batch["batch"] == trashed["batch"]
        for item in batch["items"]
    )
    restored = files.restore_entry(service, binding, trashed["batch"], item["slot"])

    assert restored["name"] == name
    assert (binding.root / name).read_text(encoding="utf-8") == "payload"
