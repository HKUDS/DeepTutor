"""HTTP surface tests for the workspace file manager router.

The production mount (``server.json``, auth=admin) is verified separately by
asserting the manifest row; here the router runs under an explicit
``require_admin`` dependency so the admin gate is exercised, with a local
``AUTH_ENABLED=false`` path covering the single-user deployment shape.
"""

from __future__ import annotations

import importlib
import json
from pathlib import Path

import pytest

from deeptutor.services.path_service import PathService
from deeptutor.services.workspace import ContentWorkspaceService

try:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
except Exception:  # pragma: no cover - optional in the CLI-only package
    FastAPI = None
    TestClient = None

pytestmark = pytest.mark.skipif(
    FastAPI is None or TestClient is None, reason="fastapi not installed"
)


def test_manifest_registers_admin_gated_file_routes() -> None:
    """The router must be mounted admin-gated — a plain include would leak it."""
    import deeptutor

    manifest = json.loads(
        (Path(deeptutor.__file__).parent / "modules" / "manifests" / "server.json").read_text(
            encoding="utf-8"
        )
    )
    row = next(
        (
            route
            for route in manifest["routes"]
            if route["reference"] == "deeptutor.api.routers.workspace_files:router"
        ),
        None,
    )
    assert row is not None, "workspace_files router missing from server manifest"
    assert row["auth"] == "admin"
    assert row["options"]["prefix"] == "/api/settings/workspace"


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    module = importlib.import_module("deeptutor.api.routers.workspace_files")
    service_module = importlib.import_module("deeptutor.services.workspace.service")
    grants_module = importlib.import_module("deeptutor.services.workspace.file_grants")
    context_module = importlib.import_module("deeptutor.multi_user.context")
    paths_module = importlib.import_module("deeptutor.multi_user.paths")
    models_module = importlib.import_module("deeptutor.multi_user.models")
    paths = PathService(workspace_root=tmp_path / "runtime")
    paths.ensure_all_directories()
    service = ContentWorkspaceService()

    # A workspace id derives from the caller's user id, so pin one admin user
    # for the whole test. Without this, each TestClient request resolved a
    # freshly-built local admin and the second call saw a different workspace
    # id than the one the grant was written for.
    #
    # ``from ... import get_current_user`` binds a copy in each consuming
    # module, so patch every module that resolved the name rather than only
    # the context module.
    user = models_module.CurrentUser(
        id="u_file_router_test",
        username="file-router-test",
        role="admin",
        scope=models_module.UserScope("admin", "u_file_router_test", tmp_path),
    )
    for target in (context_module, service_module, grants_module):
        if hasattr(target, "get_current_user"):
            monkeypatch.setattr(target, "get_current_user", lambda: user)

    # ``file_grants`` resolves its settings path through
    # ``multi_user.paths.get_account_path_service`` (imported under the alias
    # ``get_path_service``), while the workspace service uses the
    # ``services.path_service`` accessor. Both must point at this test's
    # temporary root or the grant is written somewhere the write path never
    # reads.
    monkeypatch.setattr(paths_module, "get_account_path_service", lambda: paths)
    monkeypatch.setattr(grants_module, "get_path_service", lambda: paths)
    monkeypatch.setattr(module, "get_content_workspace_service", lambda: service)
    monkeypatch.setattr(service_module, "get_path_service", lambda: paths)
    monkeypatch.setattr(grants_module, "get_path_service", lambda: paths)
    monkeypatch.delenv("DEEPTUTOR_WORKSPACE_ROOT", raising=False)
    monkeypatch.delenv("DEEPTUTOR_WORKSPACE_ALLOWED_ROOTS", raising=False)

    app = FastAPI()
    from fastapi import Depends

    from deeptutor.api.routers.auth import require_admin

    app.include_router(
        module.router,
        prefix="/api/settings/workspace",
        dependencies=[Depends(require_admin)],
    )
    return TestClient(app, raise_server_exceptions=False), service


def test_list_then_grant_then_full_cycle(client) -> None:
    http, service = client
    binding = service.current_binding(ensure_output=True)

    listing = http.get("/api/settings/workspace/files")
    assert listing.status_code == 200, listing.text

    # Writing before the grant is refused with the grant message.
    refused = http.post("/api/settings/workspace/files/folders", json={"path": "题库"})
    assert refused.status_code == 403, refused.text
    assert "not enabled" in refused.json()["detail"]

    granted = http.post("/api/settings/workspace/files/grant")
    assert granted.status_code == 200, granted.text
    assert granted.json()["granted"] is True
    # The grant must land on the same workspace the later writes resolve to.
    from deeptutor.services.workspace import file_grants as fg

    expect_id = service.current_binding().workspace_id
    assert granted.json()["workspace_id"] == expect_id, (
        f"grant wrote {granted.json()['workspace_id']}, writes resolve {expect_id}"
    )
    assert fg.has_file_grant(expect_id), "grant not visible to the same account"

    from deeptutor.services.workspace import file_grants as _fg

    grant_file = _fg._grants_file()
    assert grant_file.exists(), f"grant file missing at {grant_file}"
    file_body = grant_file.read_text(encoding="utf-8")

    created = http.post("/api/settings/workspace/files/folders", json={"path": "题库/历年"})
    assert created.status_code == 200, (
        f"{created.text} | grant_file={grant_file} body={file_body} expect_id={expect_id}"
    )
    assert created.status_code == 200
    assert (binding.root / "题库" / "历年").is_dir()

    upload = http.post(
        "/api/settings/workspace/files/upload",
        params={"path": "题库"},
        files={"file": ("总汇.md", "题目内容".encode("utf-8"), "text/markdown")},
    )
    assert upload.status_code == 200
    assert upload.json()["name"] == "总汇.md"

    renamed = http.patch(
        "/api/settings/workspace/files/rename",
        json={"path": "题库/总汇.md", "new_name": "总汇-2024.md"},
    )
    assert renamed.status_code == 200
    assert (binding.root / "题库" / "总汇-2024.md").is_file()

    trashed = http.request(
        "DELETE",
        "/api/settings/workspace/files",
        json={"path": "题库/总汇-2024.md"},
    )
    assert trashed.status_code == 200
    assert trashed.json()["trashed"] is True

    trash = http.get("/api/settings/workspace/files/trash")
    assert trash.status_code == 200
    batch = trash.json()["batches"][0]
    item = batch["items"][0]
    assert item["original"] == "题库/总汇-2024.md"

    # Empty destination restores to the folder it was deleted from.
    restored = http.post(
        "/api/settings/workspace/files/restore",
        json={"batch": batch["batch"], "slot": item["slot"]},
    )
    assert restored.status_code == 200, restored.text
    assert (binding.root / "题库" / "总汇-2024.md").read_text(encoding="utf-8") == "题目内容"

    revoked = http.request("DELETE", "/api/settings/workspace/files/grant")
    assert revoked.status_code == 200
    assert revoked.json()["granted"] is False


def test_preview_and_protection(client) -> None:
    http, service = client
    binding = service.current_binding(ensure_output=True)
    http.post("/api/settings/workspace/files/grant")

    preview = http.get("/api/settings/workspace/files/preview", params={"path": "note.md"})
    assert preview.status_code == 404 or preview.status_code == 400

    (binding.root / "note.md").write_text("内容", encoding="utf-8")
    ok = http.get("/api/settings/workspace/files/preview", params={"path": "note.md"})
    assert ok.status_code == 200
    assert "内容" in ok.json()["content"]

    internal = http.request(
        "DELETE", "/api/settings/workspace/files", json={"path": ".deeptutor/data"}
    )
    assert internal.status_code == 400
    assert "internal" in internal.json()["detail"]


def test_upload_into_workspace_root_via_http(client) -> None:
    """The default upload target is the root; it must not 400."""
    http, service = client
    binding = service.current_binding(ensure_output=True)
    http.post("/api/settings/workspace/files/grant")

    response = http.post(
        "/api/settings/workspace/files/upload",
        params={"path": "."},
        files={"file": ("root.md", b"hello", "text/markdown")},
    )

    assert response.status_code == 200, response.text
    assert response.json()["path"] == "root.md"
    assert (binding.root / "root.md").read_bytes() == b"hello"


def test_upload_rejects_oversize_body_before_buffering(client) -> None:
    """An oversize upload answers 413, not a 50 MB string held in memory."""
    http, service = client
    service.current_binding(ensure_output=True)
    http.post("/api/settings/workspace/files/grant")

    oversize = b"x" * (files_limit() + 1)
    response = http.post(
        "/api/settings/workspace/files/upload",
        params={"path": "."},
        files={"file": ("big.bin", oversize, "application/octet-stream")},
    )

    assert response.status_code == 413
    assert "50 MB" in response.json()["detail"]


def test_upload_conflict_preserves_file_until_overwrite_is_requested(client) -> None:
    http, service = client
    binding = service.current_binding(ensure_output=True)
    http.post("/api/settings/workspace/files/grant")
    endpoint = "/api/settings/workspace/files/upload"
    target = binding.root / "notes.md"

    created = http.post(
        endpoint, params={"overwrite": "false"}, files={"file": ("notes.md", b"original")}
    )
    assert created.status_code == 200, created.text

    conflict = http.post(
        endpoint, params={"overwrite": "false"}, files={"file": ("notes.md", b"updated")}
    )
    assert conflict.status_code == 409, conflict.text
    assert target.read_bytes() == b"original"

    replaced = http.post(
        endpoint, params={"overwrite": "true"}, files={"file": ("notes.md", b"updated")}
    )
    assert replaced.status_code == 200, replaced.text
    assert target.read_bytes() == b"updated"


def files_limit() -> int:
    from deeptutor.services.workspace.files import MAX_UPLOAD_BYTES

    return MAX_UPLOAD_BYTES
