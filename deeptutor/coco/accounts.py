"""The learner accounts the parent follows, and where each one's data lives."""

from __future__ import annotations

from deeptutor.coco.progress import LearnerDatabases
from deeptutor.multi_user.identity import get_user_by_id, list_user_info
from deeptutor.multi_user.paths import get_path_service_for_scope, scope_for_user

LEARNER_PRESET = "learner"


def learner_accounts() -> list[tuple[str, str]]:
    """(user_id, username) of every enabled learner account."""
    return [
        (user["id"], user["username"])
        for user in list_user_info()
        if user["preset"] == LEARNER_PRESET and user["role"] != "admin" and not user["disabled"]
    ]


def learner_databases(user_id: str) -> tuple[str, LearnerDatabases] | None:
    """(username, databases) for a non-admin account, or None if there is none."""
    found = get_user_by_id(user_id)
    if found is None or str(found[1].get("role") or "user") == "admin":
        return None
    paths = get_path_service_for_scope(scope_for_user(user_id, is_admin=False))
    return found[0], LearnerDatabases.from_path_service(paths)
