"""Content-workspace settings and authenticated presentation delivery."""

from __future__ import annotations

import asyncio
from pathlib import Path
import tempfile

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from deeptutor.api.desktop_files import (
    browser_file_media_type,
    desktop_file_headers,
    desktop_file_request,
)
from deeptutor.api.routers.auth import require_admin, require_auth
from deeptutor.api.routers.render_storage import router as render_storage_router
from deeptutor.multi_user.context import get_current_user
from deeptutor.multi_user.learning_access import current_learning_policy
from deeptutor.multi_user.partner_access import visible_partners
from deeptutor.multi_user.paths import user_context
from deeptutor.services.auth import TokenPayload
from deeptutor.services.settings.chat_consult import WorkspaceChatDefaults
from deeptutor.services.workspace import (
    WorkspaceError,
    WorkspaceItem,
    get_content_workspace_service,
)
from deeptutor.services.workspace.activity import run_workspace_operation
from deeptutor.services.workspace.models import MAX_WORKSPACE_INSTRUCTIONS_CHARS
from deeptutor.services.workspace.public import (
    public_data_operation,
    public_workspace_error,
    public_workspace_row,
)
from deeptutor.services.workspace.resources import WorkspaceResources

settings_router = APIRouter()
files_router = APIRouter()
files_router.include_router(render_storage_router, dependencies=[Depends(require_admin)])


def _capabilities() -> dict[str, bool]:
    admin = get_current_user().is_admin
    policy = current_learning_policy()
    return {
        "manage_storage": admin,
        "manage_files": admin,
        "manage_resources": policy is None,
        "manage_workspaces": policy is None
        or "chat" in (policy.get("allowed_surfaces") or ["chat", "reading"]),
    }


def _require_storage_access() -> None:
    if not get_current_user().is_admin:
        raise HTTPException(
            status_code=403, detail="Workspace storage is managed by administrators."
        )


def _require_workspace_edit(*, resources: bool = False) -> None:
    capabilities = _capabilities()
    if not capabilities["manage_workspaces"]:
        raise HTTPException(
            status_code=403, detail="Workspace editing is unavailable for this account."
        )
    if resources and not capabilities["manage_resources"]:
        raise HTTPException(
            status_code=403, detail="Workspace resources are managed by the guardian."
        )


def _require_resource_access() -> None:
    if not _capabilities()["manage_resources"]:
        raise HTTPException(
            status_code=403, detail="Workspace resources are managed by the guardian."
        )


@settings_router.get("/folders")
async def list_server_folders(path: str = "") -> dict:
    """Return folders available to the authenticated workspace picker."""
    from deeptutor.services.workspace.folders import browse_folders

    _require_storage_access()
    try:
        return await asyncio.to_thread(browse_folders, get_content_workspace_service(), path)
    except WorkspaceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


class WorkspacePathPayload(BaseModel):
    path: str | None = None


class CreateWorkspacePayload(BaseModel):
    chat_defaults: WorkspaceChatDefaults | None = None
    instructions: str | None = Field(default=None, max_length=MAX_WORKSPACE_INSTRUCTIONS_CHARS)
    resources: WorkspaceResources | None = None
    name: str = Field(min_length=1, max_length=100)
    path: str | None = None


class UpdateWorkspacePayload(BaseModel):
    chat_defaults: WorkspaceChatDefaults | None = None
    instructions: str | None = Field(default=None, max_length=MAX_WORKSPACE_INSTRUCTIONS_CHARS)
    resources: WorkspaceResources | None = None
    name: str | None = Field(default=None, min_length=1, max_length=100)
    archived: bool | None = None


class DataMigrationPayload(BaseModel):
    source_workspace_id: str = ""
    target_workspace_id: str = ""
    features: list[str] = Field(min_length=1)
    include_historical: bool = False
    session_ids: list[str] | None = Field(default=None, min_length=1, max_length=1000)


class KnowledgeMovePayload(BaseModel):
    source_id: str = Field(min_length=1)
    target_workspace_id: str = ""


async def _data_operation(function, *args, **kwargs):
    _assert_migration_access()
    try:
        result = await run_workspace_operation(asyncio.to_thread(function, *args, **kwargs))
        return public_data_operation(result)
    except (WorkspaceError, OSError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=public_workspace_error(exc)) from exc


@settings_router.post("/knowledge-bases/preview-move")
async def preview_knowledge_move(payload: KnowledgeMovePayload) -> dict:
    from deeptutor.services.workspace.kb_move import preview_kb_move

    return await _data_operation(preview_kb_move, payload.source_id, payload.target_workspace_id)


@settings_router.post("/knowledge-bases/move")
async def move_knowledge_base(payload: KnowledgeMovePayload) -> dict:
    from deeptutor.services.workspace.kb_move import move_kb

    return await _data_operation(move_kb, payload.source_id, payload.target_workspace_id)


def _assert_migration_access():
    if current_learning_policy() is not None:
        raise HTTPException(
            status_code=403,
            detail="Data migration and export are managed by the guardian for this learning account.",
        )


@settings_router.get("/data/discover")
async def discover_workspace_data(source_workspace_id: str = "") -> dict:
    from deeptutor.services.workspace.data_migration import discover

    return await _data_operation(discover, source_workspace_id)


@settings_router.post("/data/preview")
async def preview_workspace_data(payload: DataMigrationPayload) -> dict:
    from deeptutor.services.workspace.data_migration import preview

    return await _data_operation(
        preview,
        payload.source_workspace_id,
        payload.target_workspace_id,
        payload.features,
        session_ids=set(payload.session_ids) if payload.session_ids is not None else None,
    )


@settings_router.post("/data/migrate")
async def migrate_workspace_data(payload: DataMigrationPayload) -> dict:
    from deeptutor.services.workspace.data_migration import migrate_data

    return await _data_operation(
        migrate_data,
        payload.source_workspace_id,
        payload.target_workspace_id,
        payload.features,
        session_ids=set(payload.session_ids) if payload.session_ids is not None else None,
    )


@settings_router.post("/data/export")
async def export_workspace_data(payload: DataMigrationPayload) -> dict:
    from deeptutor.services.workspace.data_migration import export_data

    return await _data_operation(
        export_data,
        payload.source_workspace_id,
        payload.features,
        include_historical=payload.include_historical,
    )


@settings_router.get("/data/operations")
async def workspace_data_operations() -> dict:
    _assert_migration_access()
    from deeptutor.services.workspace.data_migration import operations

    return public_data_operation({"operations": await asyncio.to_thread(operations)})


@settings_router.post("/data/operations/{operation_id}/recover")
async def recover_workspace_migration(operation_id: str) -> dict:
    from deeptutor.services.workspace.data_migration import recover_operation

    return await _data_operation(recover_operation, operation_id)


@settings_router.get("/data/exports/{operation_id}")
async def download_workspace_export(operation_id: str) -> FileResponse:
    _assert_migration_access()
    from deeptutor.services.workspace.data_migration import export_path

    try:
        return FileResponse(
            export_path(operation_id),
            media_type="application/zip",
            filename=f"deeptutor-data-{operation_id[:8]}.zip",
        )
    except WorkspaceError as exc:
        raise HTTPException(status_code=404, detail=public_workspace_error(exc)) from exc


class DataImportPayload(BaseModel):
    preview_id: str = Field(min_length=32, max_length=32)
    workspace_name: str = Field(min_length=1, max_length=100)


async def _limited_body(request: Request, limit: int):
    received = 0
    async for chunk in request.stream():
        received += len(chunk)
        if received > limit:
            raise HTTPException(status_code=413, detail="The ZIP is larger than 1 GiB.")
        yield chunk


@settings_router.post(
    "/data/import/preview",
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "multipart/form-data": {
                    "schema": {
                        "type": "object",
                        "required": ["file"],
                        "properties": {"file": {"type": "string", "format": "binary"}},
                    }
                }
            },
        }
    },
)
async def preview_workspace_import(request: Request) -> dict:
    """Validate an export ZIP into a private preview; the body streams to disk."""
    from starlette.datastructures import UploadFile
    from starlette.formparsers import MultiPartException, MultiPartParser

    from deeptutor.services.workspace.data_import import preview_import
    from deeptutor.services.workspace.migration_bundle import MAX_UPLOAD_BYTES, assert_free_space

    _assert_migration_access()
    # Multipart framing adds a little to the file itself.
    limit = MAX_UPLOAD_BYTES + 1024 * 1024
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        raise HTTPException(status_code=413, detail="The ZIP is larger than 1 GiB.")
    if not request.headers.get("content-type", "").startswith("multipart/form-data"):
        raise HTTPException(status_code=415, detail="Upload the ZIP as multipart form data.")
    # The multipart parser spools the file into the system temporary folder.
    try:
        assert_free_space(
            Path(tempfile.gettempdir()), int(declared) if declared.isdigit() else limit
        )
    except WorkspaceError as exc:
        raise HTTPException(status_code=507, detail=str(exc)) from exc
    parser = MultiPartParser(
        request.headers, _limited_body(request, limit), max_files=1, max_fields=0
    )
    try:
        form = await parser.parse()
    except MultiPartException as exc:
        raise HTTPException(status_code=400, detail=exc.message) from exc
    try:
        upload = form.get("file")
        if not isinstance(upload, UploadFile):
            raise HTTPException(status_code=400, detail="Choose a ZIP file to import.")
        return await _data_operation(preview_import, upload.file)
    finally:
        await form.close()


@settings_router.post("/data/import")
async def import_workspace_data(payload: DataImportPayload) -> dict:
    from deeptutor.services.workspace.data_import import import_bundle

    return await _data_operation(import_bundle, payload.preview_id, payload.workspace_name)


@settings_router.get("/registrations")
async def list_workspaces() -> dict:
    capabilities = _capabilities()
    service = get_content_workspace_service()
    try:
        if capabilities["manage_storage"]:
            return {**service.describe_catalog(), "capabilities": capabilities}
        rows = [
            public_workspace_row(row)
            for row in service.list_workspaces()
            if row["kind"] != "system"
        ]
        if not capabilities["manage_resources"]:
            for row in rows:
                row["resources"] = None
                row.pop("chat_defaults", None)
        return {"root": "", "migration": None, "workspaces": rows, "capabilities": capabilities}
    except (WorkspaceError, OSError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=public_workspace_error(exc)) from exc


class WorkspaceMigrationPayload(BaseModel):
    path: str = Field(min_length=1)


async def _migrate_workspaces(path: str, workspace_id: str | None = None) -> dict:
    from deeptutor.services.session import get_session_store

    _require_storage_access()
    service = get_content_workspace_service()

    async def perform() -> dict:
        from deeptutor.services.workspace.activity import data_activity
        from deeptutor.services.workspace.data_migration import assert_no_pending_recovery

        with data_activity(exclusive=True):
            assert_no_pending_recovery(reject_unreadable=True)
            return await migrate_location()

    async def migrate_location() -> dict:
        with service.maintenance():
            active = await get_session_store().list_nonterminal_turns()
            if active:
                raise WorkspaceError(
                    "Wait for running conversations to finish before migrating workspace storage."
                )
            if workspace_id is None:
                return await asyncio.to_thread(service.migrate_root, path)
            return await asyncio.to_thread(service.migrate_workspace, workspace_id, path)

    try:
        return await run_workspace_operation(perform())
    except (WorkspaceError, OSError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@settings_router.post("/registrations/migrate-root")
async def migrate_workspace_root(payload: WorkspaceMigrationPayload) -> dict:
    return await _migrate_workspaces(payload.path)


@settings_router.post("/registrations/{workspace_id}/migrate")
async def migrate_registered_workspace(
    workspace_id: str, payload: WorkspaceMigrationPayload
) -> dict:
    return await _migrate_workspaces(payload.path, workspace_id)


@settings_router.get("/registrations/system-snapshot")
@settings_router.post("/registrations/system-snapshot")
async def system_workspace_snapshot() -> dict:
    _require_storage_access()
    try:
        return get_content_workspace_service().refresh_system_snapshot()
    except (WorkspaceError, OSError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@settings_router.get("/resource-usage")
async def workspace_resource_usage(kind: str, resource_id: str, skill_workspace: str = "") -> dict:
    from deeptutor.services.workspace.resources import resource_usage

    _require_resource_access()
    try:
        return {"workspaces": resource_usage(kind, resource_id, skill_workspace=skill_workspace)}
    except WorkspaceError as exc:
        raise HTTPException(status_code=400, detail=public_workspace_error(exc)) from exc


@settings_router.get("/resources")
async def workspace_resource_catalog(workspace_id: str = "") -> dict:
    from deeptutor.services.workspace.resources import resource_catalog

    _require_resource_access()
    try:
        return await asyncio.to_thread(resource_catalog, workspace_id=workspace_id)
    except WorkspaceError as exc:
        raise HTTPException(status_code=400, detail=public_workspace_error(exc)) from exc


@settings_router.post("/registrations")
async def create_workspace(payload: CreateWorkspacePayload) -> dict:
    _require_workspace_edit(
        resources=payload.resources is not None or payload.chat_defaults is not None
    )
    if payload.path is not None:
        _require_storage_access()
    try:
        workspace = get_content_workspace_service().create_workspace(
            payload.name,
            payload.path,
            resources=payload.resources.model_dump() if payload.resources else None,
            instructions=payload.instructions,
            chat_defaults=payload.chat_defaults.model_dump(exclude_none=True)
            if payload.chat_defaults
            else None,
        )
    except (WorkspaceError, OSError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=public_workspace_error(exc)) from exc
    return {"workspace": _public_edit_result(workspace)}


def _public_edit_result(workspace: dict) -> dict:
    row = public_workspace_row(workspace)
    if not _capabilities()["manage_resources"]:
        row["resources"] = None
        row.pop("chat_defaults", None)
    return row


@settings_router.patch("/registrations/{workspace_id}")
async def update_registered_workspace(workspace_id: str, payload: UpdateWorkspacePayload) -> dict:
    _require_workspace_edit(
        resources=payload.resources is not None or payload.chat_defaults is not None
    )
    try:
        from deeptutor.services.workspace.activity import data_activity
        from deeptutor.services.workspace.data_migration import assert_no_pending_recovery

        # Instructions and chat defaults are atomic metadata updates. A running turn owns
        # its admitted snapshot, so these edits can coexist with its data lease.
        changes = payload.model_dump(exclude_unset=True)
        with data_activity(exclusive=bool(changes.keys() - {"instructions", "chat_defaults"})):
            assert_no_pending_recovery(reject_unreadable=True)
            workspace = get_content_workspace_service().update_workspace(workspace_id, **changes)
    except (WorkspaceError, OSError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=public_workspace_error(exc)) from exc
    return {"workspace": _public_edit_result(workspace)}


class WorkspaceRemovalPayload(BaseModel):
    display_name: str
    path: str
    conversations: int = Field(ge=0)
    files: int = Field(ge=0)


def _check_removal_scope(workspace_id: str, request: Request) -> None:
    _require_workspace_edit()
    # The preview includes a server path and a file count.
    _require_storage_access()
    # Settings requests are account scoped, so check the tab's selection explicitly.
    if workspace_id in (
        request.query_params.get("dt_workspace"),
        request.headers.get("x-deeptutor-workspace"),
    ):
        raise HTTPException(
            status_code=409, detail="Switch to another workspace before removing this one."
        )


@settings_router.get("/registrations/{workspace_id}/removal-preview")
async def preview_workspace_removal(workspace_id: str, request: Request) -> dict:
    _check_removal_scope(workspace_id, request)
    return await _data_operation(
        get_content_workspace_service().preview_workspace_removal, workspace_id
    )


@settings_router.post("/registrations/{workspace_id}/remove")
async def remove_registered_workspace(
    workspace_id: str, payload: WorkspaceRemovalPayload, request: Request
) -> dict:
    _check_removal_scope(workspace_id, request)
    return await _data_operation(
        get_content_workspace_service().remove_workspace, workspace_id, payload.model_dump()
    )


@settings_router.get("")
async def get_workspace_settings() -> dict:
    try:
        return public_workspace_row(get_content_workspace_service().describe_current())
    except (WorkspaceError, OSError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=public_workspace_error(exc)) from exc


@settings_router.post("/validate")
async def validate_workspace(payload: WorkspacePathPayload) -> dict:
    _require_storage_access()
    return get_content_workspace_service().validate(payload.path)


@settings_router.put("")
async def update_workspace(payload: WorkspacePathPayload) -> dict:
    _require_storage_access()
    service = get_content_workspace_service()
    try:
        service.set_workspace(payload.path)
    except WorkspaceError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return service.describe_current()


def _resolve_partner_item(
    workspace_id: str, workspace_item_id: str, *, original: bool = False
) -> tuple[Path, WorkspaceItem] | None:
    """Resolve a presentation one of the caller's partners published.

    A partner web chat runs inside a synthetic workspace under
    ``data/partners/<id>/workspace``, so ``workspace_present`` writes its
    manifest to that scope's private presentation store. The human caller's own
    bindings never name that workspace, ``binding_by_id`` refuses it, and the
    attachment sitting in the transcript 404s on click (#1267).

    ``/files/outputs`` grew the same reach in #1012 — see
    ``_resolve_partner_output`` — and this is the other artifact URL shape. It
    does not need that endpoint's unique-match rule: a workspace id is derived
    from the owning user id together with the physical root and re-derived
    before a stored row is trusted, so a hit inside a partner scope belongs to
    that partner by construction, where a relative output path can collide.
    """
    from deeptutor.services.workspace.context import current_workspace_id

    if current_workspace_id():
        return None
    for partner in visible_partners():
        partner_id = str(partner.get("partner_id") or "").strip()
        if not partner_id:
            continue
        from deeptutor.services.partners.scope import partner_user

        with user_context(partner_user(partner_id)):
            try:
                service = get_content_workspace_service()
                path, item = service.resolve_published_item(workspace_id, workspace_item_id)
                if original:
                    source = service.resolve_published_original(item)
                    return (source, item) if source is not None else None
                return path, item
            except WorkspaceError:
                continue
    return None


@files_router.get("/{workspace_id}/{workspace_item_id}", operation_id="read_workspace_item_get")
@files_router.head("/{workspace_id}/{workspace_item_id}", operation_id="read_workspace_item_head")
async def read_workspace_item(
    workspace_id: str,
    workspace_item_id: str,
    request: Request,
    _auth: TokenPayload | None = Depends(require_auth),
) -> FileResponse:
    service = get_content_workspace_service()
    desktop_request = get_current_user().is_admin and desktop_file_request(request)
    original = None
    try:
        path, item = service.resolve_published_item(workspace_id, workspace_item_id)
        if desktop_request:
            original = service.resolve_published_original(item)
    except WorkspaceError as exc:
        resolved = _resolve_partner_item(workspace_id, workspace_item_id)
        if resolved is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="File not found"
            ) from exc
        path, item = resolved
        if desktop_request:
            resolved_original = _resolve_partner_item(
                workspace_id, workspace_item_id, original=True
            )
            original = resolved_original[0] if resolved_original else None
    return FileResponse(
        path,
        media_type=browser_file_media_type(request, item.filename, item.mime_type),
        filename=item.filename,
        content_disposition_type="inline",
        headers={
            "ETag": f'"{item.sha256}"',
            "Cache-Control": "private, max-age=31536000, immutable",
            "X-Content-Type-Options": "nosniff",
            # Presented files are user/model-controlled. Opening an HTML or
            # SVG snapshot directly on the app origin must never execute it
            # with access to DeepTutor's authenticated origin.
            "Content-Security-Policy": (
                "sandbox; default-src 'none'; img-src data: blob:; "
                "media-src 'self' blob:; style-src 'unsafe-inline'"
            ),
            **(desktop_file_headers(original) if desktop_request else {}),
        },
    )


__all__ = ["files_router", "settings_router"]
