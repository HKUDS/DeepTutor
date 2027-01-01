"""Request identity and live access checks supplied by the account layer.

Bind the checks with the user so nested scopes and thread copies cannot mix
accounts. Only the absence of a request has the local CLI's admin defaults.
"""

from __future__ import annotations

from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass

from deeptutor.core.identities import LOCAL_ADMIN_ID, CurrentUser


@dataclass(frozen=True, slots=True)
class RequestAccess:
    user: CurrentUser
    owner_id: Callable[[], str]
    mcp_tools: Callable[[], set[str] | None]


_CURRENT: ContextVar[RequestAccess | None] = ContextVar("deeptutor_current_user", default=None)


def get_current_user_or_none() -> CurrentUser | None:
    access = _CURRENT.get()
    return access.user if access is not None else None


def current_user_is_admin() -> bool:
    user = get_current_user_or_none()
    return user is None or user.is_admin


def current_owner_id() -> str:
    access = _CURRENT.get()
    return access.owner_id() if access is not None else LOCAL_ADMIN_ID


def allowed_mcp_tools() -> set[str] | None:
    access = _CURRENT.get()
    return access.mcp_tools() if access is not None else None
