"""Learning-account policy resolution and turn enforcement."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from .context import get_current_user
from .grants import load_grant


def learning_policy_for_user(user_id: str, *, is_admin: bool = False) -> dict[str, Any] | None:
    """Return the sanitized public policy for an account."""
    if is_admin:
        return None
    loaded = load_grant(user_id)
    policy = loaded.get("learning_policy")
    if policy is None:
        from .identity import get_user_by_id

        user = get_user_by_id(user_id)
        if user is not None and str(user[1].get("preset") or "standard") == "learner":
            from .grants import learner_grant

            policy = learner_grant(user_id).get("learning_policy")
    return deepcopy(policy) if isinstance(policy, dict) else None


def current_learning_policy() -> dict[str, Any] | None:
    user = get_current_user()
    return learning_policy_for_user(user.id, is_admin=user.is_admin)


def granted_admin_knowledge_bases(user_id: str) -> list[str]:
    """Admin KB ids assigned in the account's grant, in grant order, deduplicated.

    CoCo fork: learners may read these (read-only, access-checked by
    ``knowledge_access``) so the tutor can ground answers in lesson notes.
    """
    from .knowledge_access import ADMIN_PREFIX

    ids: list[str] = []
    for item in load_grant(user_id).get("knowledge_bases", []) or []:
        resource_id = str(item.get("resource_id") or item.get("id") or "").strip()
        if resource_id.startswith(ADMIN_PREFIX):
            name = resource_id[len(ADMIN_PREFIX) :].strip()
        else:
            name = str(item.get("name") or item.get("kb_name") or "").strip()
        if name and f"{ADMIN_PREFIX}{name}" not in ids:
            ids.append(f"{ADMIN_PREFIX}{name}")
    return ids


def apply_learning_policy(payload: dict[str, Any]) -> dict[str, Any]:
    """Apply account policy before a turn is validated or persisted."""
    policy = current_learning_policy()
    if policy is None:
        return payload
    granted_kbs = granted_admin_knowledge_bases(get_current_user().id)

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
        # The client's selection is replaced, never merged: only the admin KBs
        # in the grant are attached.
        "knowledge_bases": granted_kbs,
        "kb_name": "",
        "enable_rag": bool(granted_kbs),
        "enable_web_search": False,
        "partner_id": None,
        "bot_id": None,
    }


def assert_learning_surface(surface: str) -> None:
    """Deny a server surface not explicitly exposed to a learning account."""
    policy = current_learning_policy()
    if policy is None:
        return
    if surface not in set(policy.get("allowed_surfaces") or ["chat", "reading"]):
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
    "allowed_reading_extensions",
    "apply_learning_policy",
    "assert_learning_material",
    "assert_learning_material_mutation",
    "assert_learning_surface",
    "current_learning_policy",
    "learning_material_allowed",
    "learning_policy_for_user",
    "learning_surface_allowed",
]
