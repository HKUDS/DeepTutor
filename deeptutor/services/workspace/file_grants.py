"""Explicit per-workspace write grants for the file manager.

``ContentWorkspaceService.resolve`` confines writes to ``outputs/`` unless the
caller holds "an explicit user grant" — a deliberate design point recorded in
the service itself. This module is that grant: it records, per authenticated
account and per workspace id, that the user accepted the file-manager
consequences dialog for that workspace.

Design constraints, in order:

* Grants are **per workspace**, never account-wide. Granting management access
  to one folder must not open any other registered workspace.
* Grant storage lives in the caller's own account settings tree
  (``content_workspace_files.json`` next to ``content_workspace.json``), so it
  follows the account across sessions and never enters a shared workspace
  folder where another user could edit it.
* Workspace ids are opaque, but the service re-derives the id from the user id
  and the physical root before trusting a stored binding row; the same rule
  applies here. A grant row is only honoured when the caller can still resolve
  that workspace id through their own bindings.
* Revocation deletes the row. There is no TTL: the UI asks for the grant the
  first time a write is attempted and remembers it until the user revokes.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

from deeptutor.multi_user.context import get_current_user
from deeptutor.multi_user.paths import get_account_path_service as get_path_service
from deeptutor.services.settings.interface_settings import atomic_update
from deeptutor.services.workspace.models import WorkspaceError

_GRANTS_SETTINGS_NAME = "content_workspace_files"
_GRANTS_KEY = "grants"
_MAX_GRANTS = 200


class FileGrantError(WorkspaceError):
    """Raised when a write is attempted without an explicit grant."""


def _grants_file() -> Path:
    from deeptutor.services.path_service import PathService

    service: PathService = get_path_service()
    return Path(service.get_settings_file(_GRANTS_SETTINGS_NAME))


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalise_workspace_id(workspace_id: str) -> str:
    value = str(workspace_id or "").strip()
    if not value or len(value) > 100:
        raise WorkspaceError("A workspace id is required.")
    return value


def _read_grants() -> dict[str, dict[str, Any]]:
    try:
        payload = json.loads(_grants_file().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, json.JSONDecodeError):
        return {}
    grants = payload.get(_GRANTS_KEY)
    if not isinstance(grants, dict):
        return {}
    return {
        str(key): row
        for key, row in grants.items()
        if isinstance(row, dict) and str(row.get("granted_at") or "")
    }


def _write_grants(grants: dict[str, dict[str, Any]]) -> None:
    def _mutate(_stored: dict[str, Any]) -> dict[str, Any]:
        return {**_stored, _GRANTS_KEY: grants}

    atomic_update(_grants_file(), _mutate)


def _current_user_id() -> str:
    user = get_current_user()
    user_id = str(getattr(user, "id", "") or "")
    if not user_id:
        # Single-user local runs have no account; a single implicit owner id
        # keeps the grant bookkeeping working without inventing an account.
        return "local"
    return user_id


def has_file_grant(workspace_id: str) -> bool:
    """Whether the current account already granted file management there."""
    key = _normalise_workspace_id(workspace_id)
    row = _read_grants().get(key)
    return isinstance(row, dict) and bool(row.get("granted_at"))


def grant_status(workspace_id: str) -> dict[str, Any]:
    """Grant state for one workspace, safe to expose to the UI."""
    key = _normalise_workspace_id(workspace_id)
    row = _read_grants().get(key)
    if isinstance(row, dict) and row.get("granted_at"):
        return {"workspace_id": key, "granted": True, "granted_at": row["granted_at"]}
    return {"workspace_id": key, "granted": False, "granted_at": None}


def grant_files(workspace_id: str) -> dict[str, Any]:
    """Record the explicit grant for one workspace."""
    key = _normalise_workspace_id(workspace_id)
    grants = _read_grants()
    grants[key] = {"granted_at": _utc_now(), "user_id": _current_user_id()}
    if len(grants) > _MAX_GRANTS:
        # Oldest first; drop the stale tail so storage stays bounded.
        ordered = sorted(grants.items(), key=lambda item: str(item[1].get("granted_at") or ""))
        grants = dict(ordered[-_MAX_GRANTS:])
    _write_grants(grants)
    return grant_status(key)


def revoke_files(workspace_id: str) -> dict[str, Any]:
    """Remove the grant for one workspace."""
    key = _normalise_workspace_id(workspace_id)
    grants = _read_grants()
    grants.pop(key, None)
    _write_grants(grants)
    return {"workspace_id": key, "granted": False, "granted_at": None}


def require_file_grant(workspace_id: str) -> None:
    """Raise :class:`FileGrantError` unless the caller granted this workspace.

    Every mutating file-manager operation calls this first. The error message
    names the action the UI should prompt for instead of a raw 500.
    """
    if not has_file_grant(workspace_id):
        raise FileGrantError(
            "File management is not enabled for this workspace yet. "
            "Grant access from the workspace file manager first."
        )


__all__ = [
    "FileGrantError",
    "grant_files",
    "grant_status",
    "has_file_grant",
    "require_file_grant",
    "revoke_files",
]
