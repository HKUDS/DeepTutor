"""Admin-gated HTTP surface for the workspace file manager.

Mounted from ``server.json`` with ``auth: "admin"``, so the module loader's
``require_admin`` policy guards every endpoint here. Learner accounts never
reach these handlers; local single-user runs (``AUTH_ENABLED=false``) are
treated as admin by ``require_admin`` itself.

Each handler resolves the caller's own workspace binding first — a workspace id
belonging to another account fails ``binding_by_id`` — then re-checks the
explicit file grant before any mutation. The service layer re-validates path
confinement, so the router stays thin: parse, resolve, delegate.
"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException, UploadFile
from pydantic import BaseModel, Field

from deeptutor.services.workspace import file_grants, files
from deeptutor.services.workspace.models import WorkspaceError
from deeptutor.services.workspace.service import get_content_workspace_service

router = APIRouter()


class CreateFolderBody(BaseModel):
    path: str = Field(min_length=1, max_length=1024)


class RenameBody(BaseModel):
    path: str = Field(min_length=1, max_length=1024)
    new_name: str = Field(min_length=1, max_length=255)


class DeleteBody(BaseModel):
    path: str = Field(min_length=1, max_length=1024)


class RestoreBody(BaseModel):
    batch: str = Field(min_length=1, max_length=64)
    # Identifies the delete operation within the batch. A trashed folder keeps
    # its children inside one slot, so the slot — not a filename — is the unit.
    slot: str = Field(min_length=1, max_length=64)
    # Empty destination restores to the folder the entry was deleted from.
    destination: str = Field(default="", max_length=1024)


class UploadConflictBody(BaseModel):
    detail: str


def _binding(workspace_id: str):
    if not str(workspace_id or "").strip():
        return get_content_workspace_service().current_binding()
    try:
        return get_content_workspace_service().binding_by_id(str(workspace_id).strip())
    except WorkspaceError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


async def _run(function, *args, **kwargs) -> Any:
    """Execute a blocking file operation; map workspace errors to 4xx."""
    try:
        return await asyncio.to_thread(function, *args, **kwargs)
    except files.UploadConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except files.FileManagerError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except file_grants.FileGrantError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except WorkspaceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"File operation failed: {exc}") from exc


def _require_grant(workspace_id: str) -> None:
    """Surface a missing grant as 403, not an unhandled 500.

    ``require_file_grant`` raises synchronously at the call site rather than
    inside ``asyncio.to_thread``, so it needs its own translation. Without it
    FastAPI turns the exception into a generic server error and the UI cannot
    tell "grant this workspace" apart from a real fault.
    """
    try:
        file_grants.require_file_grant(workspace_id)
    except file_grants.FileGrantError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.get("/files")
async def list_files(workspace_id: str = "", path: str = ".") -> dict:
    service = get_content_workspace_service()
    binding = _binding(workspace_id)
    return await _run(files.list_managed_entries, service, binding, path)


@router.get("/files/grant")
async def get_grant(workspace_id: str = "") -> dict:
    binding = _binding(workspace_id)
    return file_grants.grant_status(binding.workspace_id)


@router.post("/files/grant")
async def post_grant(workspace_id: str = "") -> dict:
    binding = _binding(workspace_id)
    return await _run(file_grants.grant_files, binding.workspace_id)


@router.delete("/files/grant")
async def delete_grant(workspace_id: str = "") -> dict:
    binding = _binding(workspace_id)
    return await _run(file_grants.revoke_files, binding.workspace_id)


@router.post("/files/folders")
async def post_folder(workspace_id: str = "", body: CreateFolderBody | None = None) -> dict:
    if body is None:
        raise HTTPException(status_code=422, detail="A folder path is required.")
    service = get_content_workspace_service()
    binding = _binding(workspace_id)
    _require_grant(binding.workspace_id)
    return await _run(files.create_folder, service, binding, body.path)


@router.post(
    "/files/upload",
    responses={
        409: {
            "model": UploadConflictBody,
            "description": "An existing file requires overwrite permission.",
        }
    },
)
async def post_upload(
    workspace_id: str = "",
    path: str = ".",
    overwrite: bool = True,
    file: UploadFile | None = None,
) -> dict:
    if file is None or not str(file.filename or "").strip():
        raise HTTPException(status_code=422, detail="A file is required.")
    # Reject an oversize body before buffering it: ``file.read()`` would pull a
    # multi-GB upload into RAM before ``save_upload`` ever got to check the cap.
    # Starlette spools the part to disk past 1 MB, so reading in chunks both
    # bounds memory and lets the limit fire early.
    declared = getattr(file, "size", None)
    if isinstance(declared, int) and declared > files.MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=413,
            detail="The file exceeds the 50 MB upload limit.",
        )
    chunks: list[bytes] = []
    total = 0
    while chunk := await file.read(1024 * 1024):
        total += len(chunk)
        if total > files.MAX_UPLOAD_BYTES:
            raise HTTPException(
                status_code=413,
                detail="The file exceeds the 50 MB upload limit.",
            )
        chunks.append(chunk)
    payload = b"".join(chunks)
    service = get_content_workspace_service()
    binding = _binding(workspace_id)
    _require_grant(binding.workspace_id)
    return await _run(
        files.save_upload, service, binding, path, file.filename, payload, overwrite=overwrite
    )


@router.patch("/files/rename")
async def patch_rename(workspace_id: str = "", body: RenameBody | None = None) -> dict:
    if body is None:
        raise HTTPException(status_code=422, detail="A path and new name are required.")
    service = get_content_workspace_service()
    binding = _binding(workspace_id)
    _require_grant(binding.workspace_id)
    return await _run(files.rename_entry, service, binding, body.path, body.new_name)


@router.delete("/files")
async def delete_file(workspace_id: str = "", body: DeleteBody | None = None) -> dict:
    if body is None:
        raise HTTPException(status_code=422, detail="A path is required.")
    service = get_content_workspace_service()
    binding = _binding(workspace_id)
    _require_grant(binding.workspace_id)
    return await _run(files.trash_entry, service, binding, body.path)


@router.get("/files/trash")
async def get_trash(workspace_id: str = "") -> dict:
    service = get_content_workspace_service()
    binding = _binding(workspace_id)
    return await _run(files.list_trash, service, binding)


@router.post("/files/restore")
async def post_restore(workspace_id: str = "", body: RestoreBody | None = None) -> dict:
    if body is None:
        raise HTTPException(status_code=422, detail="A trash batch and slot are required.")
    service = get_content_workspace_service()
    binding = _binding(workspace_id)
    _require_grant(binding.workspace_id)
    return await _run(
        files.restore_entry,
        service,
        binding,
        body.batch,
        body.slot,
        body.destination,
    )


@router.get("/files/preview")
async def get_preview(workspace_id: str = "", path: str = "") -> dict:
    if not str(path or "").strip():
        raise HTTPException(status_code=422, detail="A file path is required.")
    service = get_content_workspace_service()
    binding = _binding(workspace_id)
    return await _run(files.read_managed_text, service, binding, path)


__all__ = ["router"]
