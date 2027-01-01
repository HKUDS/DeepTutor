"""Stable identity grammar shared by the host and channel adapters."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

Role = Literal["admin", "teacher", "student", "user"]
ScopeKind = Literal["admin", "user"]

LOCAL_ADMIN_ID = "local-admin"
PARTNER_USER_PREFIX = "partner_"


def partner_user_id(partner_id: str) -> str:
    return f"{PARTNER_USER_PREFIX}{partner_id}"


def is_partner_user_id(user_id: str) -> bool:
    return user_id.startswith(PARTNER_USER_PREFIX)


@dataclass(frozen=True, slots=True)
class UserScope:
    kind: ScopeKind
    user_id: str
    root: Path

    @property
    def cache_key(self) -> str:
        return f"{self.kind}:{self.user_id}:{self.root.resolve()}"


@dataclass(frozen=True, slots=True)
class CurrentUser:
    id: str
    username: str
    role: Role
    scope: UserScope

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    def public_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "username": self.username,
            "role": self.role,
            "is_admin": self.is_admin,
        }
