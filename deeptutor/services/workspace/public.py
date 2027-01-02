"""Public workspace metadata for callers without host storage privileges."""

from __future__ import annotations

from typing import Any

from deeptutor.services.request_access import current_user_is_admin
from deeptutor.services.workspace.models import WorkspaceError


def _safe_message(message: str) -> str:
    # Filesystem and recovery failures may include absolute Unix or Windows
    # paths. Keep ordinary validation feedback and the operation status.
    if "/" in message or "\\" in message:
        return "Workspace storage is unavailable. Contact an administrator if the problem persists."
    return message


def public_workspace_error(error: Exception, *, admin: bool | None = None) -> str:
    if admin is None:
        admin = current_user_is_admin()
    if admin:
        return str(error)
    if isinstance(error, WorkspaceError):
        return _safe_message(str(error))
    return "The workspace operation could not be completed."


def public_workspace_row(row: dict, *, admin: bool | None = None) -> dict:
    if admin is None:
        admin = current_user_is_admin()
    if admin:
        return row.copy()
    result = {**row, "path": ""}
    if "follows_root" in row:
        result["follows_root"] = False
    if result.get("error"):
        result["error"] = "Workspace storage is unavailable."
    return result


def public_data_operation(value: Any) -> Any:
    """Serialize a migration result without exposing its physical locations."""
    if current_user_is_admin():
        return value
    return _redact_operation(value)


def _redact_operation(value: Any) -> Any:
    if isinstance(value, list):
        return [_redact_operation(item) for item in value]
    if not isinstance(value, dict):
        return value
    result: dict[str, Any] = {}
    for key, item in value.items():
        # An import journal's plan names its workspace folder and staging folder.
        if key in {"recovery_path", "installed_paths", "root", "stage"}:
            continue
        if key == "path":
            result[key] = ""
        elif key == "error" and item:
            result[key] = "The workspace operation could not be completed."
        elif key in {"blockers", "warnings"}:
            result[key] = [_safe_message(message) for message in item]
        else:
            result[key] = _redact_operation(item)
    return result
