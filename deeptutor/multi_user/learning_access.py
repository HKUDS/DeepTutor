"""Learning-account policy resolution and turn enforcement."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from .context import get_current_user
from .grants import load_grant, save_grant

# What a policy without an explicit surface list means at runtime. Kept here
# because both the guard and the derivation below must agree on it.
DEFAULT_LEARNING_SURFACES = ("chat", "reading")


def _has_shared_book_access(user_id: str) -> bool:
    """Whether the account holds any shared-catalogue book permission.

    Shared books are granted through the account record (``book_permission``),
    which admins and guardians edit on a different screen from the learning
    policy. An admin who shares a book therefore never ticked the ``books``
    surface, and the learner's library stayed empty with a 403 behind it.
    """
    from .book_permission import normalize_book_permission
    from .identity import get_user_by_id

    found = get_user_by_id(user_id)
    if found is None:
        return False
    permission = normalize_book_permission(found[1].get("book_permission"))
    if permission.default != "none":
        return True
    return any(level != "none" for _book_id, level in permission.books)


def _stored_learning_policy(user_id: str) -> dict[str, Any] | None:
    """The policy an account actually stores, before anything is derived."""
    policy = load_grant(user_id).get("learning_policy")
    if policy is None:
        from .identity import get_user_by_id

        user = get_user_by_id(user_id)
        if user is not None and str(user[1].get("preset") or "standard") == "learner":
            from .grants import learner_grant

            policy = learner_grant(user_id).get("learning_policy")
    return policy if isinstance(policy, dict) else None


def _with_shared_book_surface(policy: dict[str, Any], user_id: str) -> dict[str, Any]:
    """Derive the books surface for a policy that never configured surfaces.

    Only the unconfigured case is derived. A policy that stores an
    ``allowed_surfaces`` list is the admin's explicit choice, and the control
    plane shows exactly that list — re-adding books here would let runtime
    contradict a restriction the admin deliberately saved. A share that
    arrives afterwards reconciles the stored list instead (see
    ``grant_books_surface``).
    """
    if "allowed_surfaces" in policy:
        return policy
    if not _has_shared_book_access(user_id):
        return policy
    # An absent list means the runtime default ("chat", "reading"); keep that
    # meaning and add the one surface the book grant implies.
    return {**policy, "allowed_surfaces": [*DEFAULT_LEARNING_SURFACES, "books"]}


def grant_books_surface(user_id: str) -> bool:
    """Add the books surface to a stored policy after book access grows.

    A share is the admin's newest instruction about this account's books, so
    the stored restriction list follows it: the control plane must not keep
    showing "books off" for an account that can now open a book. Only the
    share path calls this, and only when access actually grew — a restrictions
    save made after that share stays authoritative.

    Returns whether the account has a policy this could apply to.
    """
    loaded = load_grant(user_id)
    policy = loaded.get("learning_policy")
    grant = loaded
    if not isinstance(policy, dict):
        from .identity import get_user_by_id

        user = get_user_by_id(user_id)
        if user is None or str(user[1].get("preset") or "standard") != "learner":
            return False
        from .grants import learner_grant

        grant = learner_grant(user_id)
        policy = grant.get("learning_policy")
    if not isinstance(policy, dict):
        return False
    surfaces = policy.get("allowed_surfaces")
    if not isinstance(surfaces, list):
        # Derived at read time; storing the key would freeze a default the
        # admin never chose into an explicit list.
        return True
    if "books" in surfaces:
        return True
    policy["allowed_surfaces"] = [*surfaces, "books"]
    save_grant(user_id, grant)
    return True


def effective_allowed_surfaces(user_id: str, policy: dict[str, Any]) -> list[str]:
    """The surface list runtime enforces, defaults derived, for display too.

    The guardian restrictions screen shows this list. Reporting it from the
    same resolution the guard uses keeps the control plane and the runtime
    from disagreeing about an unconfigured account.
    """
    surfaces = _with_shared_book_surface(policy, user_id).get("allowed_surfaces")
    return list(surfaces) if isinstance(surfaces, list) else list(DEFAULT_LEARNING_SURFACES)


def learning_policy_for_user(user_id: str, *, is_admin: bool = False) -> dict[str, Any] | None:
    """Return the sanitized public policy for an account."""
    if is_admin:
        return None
    policy = _stored_learning_policy(user_id)
    if isinstance(policy, dict):
        policy = _with_shared_book_surface(policy, user_id)
    return deepcopy(policy) if isinstance(policy, dict) else None


def current_learning_policy() -> dict[str, Any] | None:
    user = get_current_user()
    return learning_policy_for_user(user.id, is_admin=user.is_admin)


def apply_learning_policy(payload: dict[str, Any]) -> dict[str, Any]:
    """Apply account policy before a turn is validated or persisted."""
    policy = current_learning_policy()
    if policy is None:
        return payload

    capability = str(payload.get("capability") or "chat")
    allowed = set(policy.get("allowed_capabilities") or [])
    if capability not in allowed:
        raise PermissionError(
            "This learning account cannot use this mode. Please choose an allowed learning mode."
        )
    return {
        **payload,
        "persona": str(policy.get("locked_persona") or ""),
        # Learners never inherit a broad tool surface from a stale session or a
        # crafted payload. Reading's context tools are mounted server-side from
        # the open material and remain available to the reading capability.
        "tools": [],
        "enabled_tools": [],
        "knowledge_bases": [],
        "kb_name": "",
        "enable_rag": False,
        "enable_web_search": False,
        "partner_id": None,
        "bot_id": None,
    }


def assert_learning_surface(surface: str) -> None:
    """Deny a server surface not explicitly exposed to a learning account."""
    policy = current_learning_policy()
    if policy is None:
        return
    if surface not in set(policy.get("allowed_surfaces") or DEFAULT_LEARNING_SURFACES):
        target = f"{surface} surface" if surface else "requested server surface"
        raise PermissionError(f"This learning account cannot use the {target}.")


def learning_surface_allowed(surface: str) -> bool:
    """Filter aggregate navigation with the same policy as individual routes."""
    try:
        assert_learning_surface(surface)
    except PermissionError:
        return False
    return True


def assert_learning_material(material_id: str, *, upload: bool = False) -> None:
    """Enforce upload and assigned-material policy in the authenticated scope."""
    policy = current_learning_policy()
    if policy is None:
        return
    has_reading = isinstance(policy.get("reading"), dict)
    reading = policy.get("reading") if has_reading else {}
    if upload:
        if has_reading and not bool(reading.get("allow_upload")):
            raise PermissionError("This learning account cannot upload reading materials.")
        return
    assigned = set(reading.get("material_ids") or (["*"] if not has_reading else []))
    if "*" not in assigned and str(material_id or "") not in assigned:
        raise PermissionError("This reading material is not assigned to this learning account.")


def learning_material_allowed(material_id: str) -> bool:
    """Check a material without exposing a revoked source in a prompt or list."""
    try:
        assert_learning_material(material_id)
    except PermissionError:
        return False
    return True


def assert_learning_material_mutation(material_id: str) -> None:
    """Protect administrator-assigned material from learner-side deletion."""
    policy = current_learning_policy()
    if policy is None:
        return
    reading = policy.get("reading") if isinstance(policy.get("reading"), dict) else {}
    if not bool(reading.get("allow_upload")):
        raise PermissionError("This learning account cannot modify assigned reading materials.")
    assert_learning_material(material_id)


def allowed_reading_extensions() -> set[str] | None:
    """None means unrestricted; a set is the learner extension allowlist."""
    policy = current_learning_policy()
    if policy is None:
        return None
    if not isinstance(policy.get("reading"), dict):
        return {"read_aloud", "guided_learning", "vocabulary", "quiz", "translation"}
    return set(policy["reading"].get("extensions") or [])


__all__ = [
    "DEFAULT_LEARNING_SURFACES",
    "allowed_reading_extensions",
    "apply_learning_policy",
    "assert_learning_material",
    "assert_learning_material_mutation",
    "assert_learning_surface",
    "current_learning_policy",
    "effective_allowed_surfaces",
    "grant_books_surface",
    "learning_material_allowed",
    "learning_policy_for_user",
    "learning_surface_allowed",
]
