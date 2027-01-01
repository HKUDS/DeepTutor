"""Request-scoped delivery of generated output artifacts."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import FileResponse

from deeptutor.api.desktop_files import (
    browser_file_media_type,
    desktop_file_headers,
    desktop_file_request,
)
from deeptutor.api.routers.auth import require_auth
from deeptutor.api.utils.http_headers import inline_file_sandbox_headers
from deeptutor.multi_user.context import get_current_user_or_none
from deeptutor.multi_user.partner_access import visible_partners
from deeptutor.multi_user.paths import get_current_path_service, get_path_service_for_scope
from deeptutor.services.auth import TokenPayload
from deeptutor.services.path_service import PathService

router = APIRouter()

# Video lessons are pages of model-written script. Served under this CSP they
# run in an opaque origin even when opened directly, never with the API's
# cookies or same-origin access.
_SANDBOXED_PAGE_CSP = "sandbox allow-scripts allow-popups"


def _request_path_service() -> PathService:
    """Resolve the workspace installed by ``require_auth`` without fallback.

    The general-purpose ``get_path_service()`` retains a compatibility fallback
    to the local admin workspace for non-request callers.  A download endpoint
    must fail closed instead: otherwise an authentication/context regression
    could expose an administrator artifact to an ordinary request.
    """
    user = get_current_user_or_none()
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Output not found")
    return get_current_path_service()


def _resolve_output(path_service: PathService, relative_path: str) -> Path:
    output_path = path_service.resolve_public_output_path(relative_path)
    if output_path is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Output not found")
    return output_path


def _resolve_partner_output(relative_path: str) -> Path | None:
    """Resolve *relative_path* against partner scopes the caller may use.

    Partner web chats run inside a synthetic workspace under
    ``data/partners/<id>/workspace``, so generated files are not beneath the
    human caller's own ``data/users/<uid>`` tree. The public artifact URL shape
    is still ``/files/outputs/<relative path>``, which means the download surface
    has to search the caller's visible partner workspaces when their own
    workspace misses (#1012).

    The first-party chat flow already scopes the request to one conversation, so
    the same relative path colliding across multiple partners is vanishingly
    unlikely. Fail closed anyway: only a unique partner match is served.
    """
    from deeptutor.modules.catalog import module_enabled
    from deeptutor.services.workspace.context import current_workspace_id

    if current_workspace_id() or not module_enabled("partners"):
        return None
    from deeptutor.services.partners.scope import partner_scope

    matches: list[Path] = []
    for partner in visible_partners():
        partner_id = str(partner.get("partner_id") or "").strip()
        if not partner_id:
            continue
        candidate = get_path_service_for_scope(
            partner_scope(partner_id)
        ).resolve_public_output_path(relative_path)
        if candidate is not None:
            matches.append(candidate)
            if len(matches) > 1:
                return None
    return matches[0] if matches else None


@router.get("/{output_path:path}", operation_id="read_output_get")
@router.head("/{output_path:path}", operation_id="read_output_head")
async def read_output(
    output_path: str,
    request: Request,
    _auth: TokenPayload | None = Depends(require_auth),
) -> FileResponse:
    """Serve one allowlisted artifact from the authenticated user's reach."""
    try:
        path = _resolve_output(_request_path_service(), output_path)
    except HTTPException:
        path = _resolve_partner_output(output_path)
        if path is None:
            raise
    headers = desktop_file_headers(path) if desktop_file_request(request) else {}
    if path.suffix.lower() == ".html" and "video_lesson" in path.parts:
        headers["Content-Security-Policy"] = _SANDBOXED_PAGE_CSP
        headers["X-Content-Type-Options"] = "nosniff"
    else:
        headers.update(inline_file_sandbox_headers(path))
    return FileResponse(
        path, media_type=browser_file_media_type(request, path.name), headers=headers
    )
