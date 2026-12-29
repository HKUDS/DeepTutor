"""Request-local current user context."""

from __future__ import annotations

from contextvars import Token
from typing import Any

from deeptutor.services.request_access import _CURRENT, RequestAccess
from deeptutor.services.request_access import (
    get_current_user_or_none as get_current_user_or_none,
)

from .models import CurrentUser, normalize_role
from .paths import current_owner_id, local_admin_user, scope_for_user
from .tool_access import allowed_mcp_tools


def set_current_user(user: CurrentUser) -> Token[RequestAccess | None]:
    return _CURRENT.set(RequestAccess(user, current_owner_id, allowed_mcp_tools))


def reset_current_user(token: Token[RequestAccess | None]) -> None:
    _CURRENT.reset(token)


def get_current_user() -> CurrentUser:
    return get_current_user_or_none() or local_admin_user()


def user_from_token_payload(payload: Any | None) -> CurrentUser:
    if payload is None:
        return local_admin_user()
    user_id = str(getattr(payload, "user_id", "") or "")
    username = str(getattr(payload, "username", "") or "local")
    role = normalize_role(str(getattr(payload, "role", "user") or "user"))
    if not user_id:
        user_id = "local-admin" if role == "admin" and username == "local" else username
    return CurrentUser(
        id=user_id,
        username=username,
        role=role,  # type: ignore[arg-type]
        scope=scope_for_user(user_id, is_admin=role == "admin"),
    )
