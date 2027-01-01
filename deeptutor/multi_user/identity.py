"""Canonical identity store for the optional multi-user layer."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import secrets
import threading
import time
from typing import Any
from uuid import uuid4

from deeptutor.core.errors import AccessError
from deeptutor.services.file_io import atomic_write_text
from deeptutor.utils.secret_files import write_secret_text

from .book_permission import (
    BookPermission,
    canonical_book_permission,
    normalize_book_permission,
    public_permission_dict,
)
from .learner_profile import normalize_profile
from .models import VALID_ROLES, AccountPreset, Role, normalize_role
from .paths import PROJECT_ROOT, SYSTEM_ROOT, migrate_legacy_multi_user_tree

logger = logging.getLogger(__name__)

# Serialises writes to USERS_FILE so a concurrent burst of /register requests
# cannot all see ``not users`` and each promote themselves to admin. Single-
# process FastAPI deployments (the ``deeptutor start`` launcher) are fully covered;
# multi-worker deployments still race and must rely on an external user store
# (e.g. PocketBase), which is documented in the multi-user README.
_USERS_WRITE_LOCK = threading.RLock()

AUTH_DIR = SYSTEM_ROOT / "auth"
USERS_FILE = AUTH_DIR / "users.json"
SECRET_FILE = AUTH_DIR / "auth_secret"
LEGACY_USERS_FILE = PROJECT_ROOT / "data" / "user" / "auth_users.json"
LEGACY_SECRET_FILE = PROJECT_ROOT / "data" / "user" / "auth_secret"


def new_user_id() -> str:
    return f"u_{uuid4().hex}"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _canonical_record(
    username: str,
    value: Any,
    *,
    default_role: Role = "user",
) -> dict[str, Any] | None:
    if isinstance(value, str):
        return {
            "id": new_user_id(),
            "hash": value,
            "role": default_role,
            "created_at": utc_now(),
            "disabled": False,
            "avatar": "",
            "must_change_password": False,
        }
    if not isinstance(value, dict):
        return None
    hashed = str(value.get("hash") or value.get("password_hash") or "")
    if not hashed:
        return None
    role = normalize_role(str(value.get("role") or default_role), default_role)
    preset = str(value.get("preset") or "standard")
    if preset not in {"standard", "learner", "custom"}:
        preset = "standard"
    record = {
        "id": str(value.get("id") or new_user_id()),
        "hash": hashed,
        "role": role,
        "created_at": str(value.get("created_at") or utc_now()),
        "disabled": bool(value.get("disabled", False)),
        "avatar": str(value.get("avatar") or ""),
        "preset": preset,
        "must_change_password": bool(value.get("must_change_password", False)),
    }
    if "book_permission" in value:
        record["book_permission"] = canonical_book_permission(value.get("book_permission"))
    if "learner_profile" in value:
        record["learner_profile"] = normalize_profile(value.get("learner_profile"))
    return record


def _read_json(path: Path) -> dict[str, Any]:
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
        return loaded if isinstance(loaded, dict) else {}
    except Exception as exc:
        logger.warning("Failed to read %s: %s", path, exc)
        return {}


# ``load_users`` runs on every authenticated request, so a broken store must be
# reported at most once per interval per path rather than once per read.
_UNREADABLE_STORE_WARNING_INTERVAL_SECONDS = 60.0
_unreadable_store_warned_at: dict[Path, float] = {}
_unreadable_store_warning_lock = threading.Lock()


def _warn_store_once(path: Path, message: str, problem: str) -> None:
    """Report a storage problem at most once a minute per path."""
    now = time.monotonic()
    with _unreadable_store_warning_lock:
        last_warned_at = _unreadable_store_warned_at.get(path)
        if (
            last_warned_at is not None
            and now - last_warned_at < _UNREADABLE_STORE_WARNING_INTERVAL_SECONDS
        ):
            return
        _unreadable_store_warned_at[path] = now
    logger.warning(message, path, problem)


def _warn_unreadable_store(path: Path, problem: str) -> None:
    _warn_store_once(
        path,
        "Ignoring unreadable account store %s (%s); using an empty in-memory view "
        "and leaving the file untouched.",
        problem,
    )


def _read_users_document(path: Path) -> tuple[dict[str, Any], str]:
    """Read the account store, reporting why it is not usable.

    Returns ``(document, problem)``. ``problem`` is empty for an absent,
    zero-byte, whitespace-only, byte-order-mark-only, ``null``, ``[]`` or
    JSON-scalar file, since none of them can hold account records, so the next
    write bootstraps a new store.
    A file that is not valid JSON, or that is a non-empty JSON array, is
    reported instead of being flattened to ``{}``, so no write path can replace
    the operator's accounts with a fresh single-admin store.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}, ""
    except Exception as exc:  # noqa: BLE001 - the message is what we report
        return {}, f"{type(exc).__name__}: {exc}"
    # A byte-order mark is not a value: a file consisting only of one holds no
    # accounts, which is the same case as a whitespace-only file.
    if not text.lstrip("\ufeff").strip():
        return {}, ""
    try:
        loaded = json.loads(text)
    except Exception as exc:  # noqa: BLE001 - the message is what we report
        return {}, f"{type(exc).__name__}: {exc}"
    if isinstance(loaded, dict):
        return loaded, ""
    if isinstance(loaded, list) and loaded:
        # A non-empty array can hold account records, so it is never replaced.
        return {}, "expected a JSON object, found list"
    # ``null``, ``[]`` and scalars cannot hold records: bootstrap a new store.
    return {}, ""


@dataclass(frozen=True)
class _UsersSnapshot:
    """Canonical accounts together with the file state they were read from."""

    path: Path
    signature: tuple[int, ...]
    users: dict[str, dict[str, Any]]


# A file changed this recently may be changed again without a visible change to
# its timestamps, because some filesystems record them in steps of up to two seconds.
_SNAPSHOT_SETTLE_NS = 2_000_000_000
# Guarded by ``_USERS_WRITE_LOCK``. The records are shared between requests, so
# they must be copied before they leave this module.
_users_snapshot: _UsersSnapshot | None = None


def _store_signature(stat: os.stat_result) -> tuple[int, ...]:
    return (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)


def _remember_users(stat: os.stat_result, users: dict[str, dict[str, Any]]) -> None:
    """Keep ``users`` for later reads of the same, settled store file.

    ``stat`` must be taken before the file is read. A write that lands during
    the read then leaves a signature the next lookup cannot match.
    """
    global _users_snapshot
    if time.time_ns() - max(stat.st_mtime_ns, stat.st_ctime_ns) < _SNAPSHOT_SETTLE_NS:
        return
    _users_snapshot = _UsersSnapshot(USERS_FILE, _store_signature(stat), users)


def _copy_record(record: dict[str, Any]) -> dict[str, Any]:
    """Copy one account; only the nested values need the slower deep copy."""
    return {
        key: deepcopy(value) if isinstance(value, (dict, list)) else value
        for key, value in record.items()
    }


def _write_users(users: dict[str, dict[str, Any]]) -> None:
    global _users_snapshot
    _users_snapshot = None
    # Every writer -- registration, admin provisioning, role/disable changes,
    # legacy migration -- funnels through here, so this check is a backstop that
    # any future writer inherits. Registration is the one existing writer that
    # reaches it; the other mutators already fail closed on their own, because
    # an unreadable store reads as an empty view and they return before writing.
    # Refusing here keeps the operator's accounts on disk instead of replacing
    # them with whatever this process managed to load (an empty dict, which also
    # promotes the next account to admin).
    _, problem = _read_users_document(USERS_FILE)
    if problem:
        # The reason and the absolute path belong in the operator log only: the
        # detail below reaches unauthenticated /register callers, and OS error
        # text embeds the path in a form string surgery cannot reliably redact
        # (it is repr-escaped, and escaped differently per platform).
        logger.warning(
            "Refusing to overwrite unreadable account store %s (%s); "
            "fix or restore the file, then retry.",
            USERS_FILE,
            problem,
        )
        raise AccessError(
            status_code=503,
            detail=(
                f"The account store {USERS_FILE.name} could not be read as a JSON "
                "object. Refusing to overwrite it; fix or restore the file, then "
                "retry."
            ),
        )
    try:
        USERS_FILE.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(USERS_FILE, json.dumps(users, indent=2, ensure_ascii=False))
    except OSError as exc:
        # A read-only volume or an unwritable directory reaches the same answer
        # rather than a raw 500 carrying the server path.
        logger.error("Failed to write account store %s: %s", USERS_FILE, exc)
        raise AccessError(
            status_code=503,
            detail=(
                f"The account store {USERS_FILE.name} could not be written. "
                "Check the directory permissions and retry."
            ),
        ) from exc


def _migrate_legacy_users() -> dict[str, dict[str, Any]] | None:
    if USERS_FILE.exists() or not LEGACY_USERS_FILE.exists():
        return None
    legacy = _read_json(LEGACY_USERS_FILE)
    users: dict[str, dict[str, Any]] = {}
    for username, value in legacy.items():
        role: Role = "admin" if not users else "user"
        if isinstance(value, dict):
            role = normalize_role(str(value.get("role") or ""), role)  # type: ignore[assignment]
        record = _canonical_record(username, value, default_role=role)
        if record is not None:
            users[str(username)] = record
    if users:
        _write_users(users)
        logger.info("Migrated auth users from %s to %s", LEGACY_USERS_FILE, USERS_FILE)
        return users
    return None


def _migrate_secret() -> None:
    if SECRET_FILE.exists() or not LEGACY_SECRET_FILE.exists():
        return
    try:
        secret = LEGACY_SECRET_FILE.read_text(encoding="utf-8").strip()
        if secret:
            write_secret_text(SECRET_FILE, secret)
            logger.info("Migrated auth secret from %s to %s", LEGACY_SECRET_FILE, SECRET_FILE)
    except Exception as exc:
        logger.warning("Failed to migrate legacy auth secret: %s", exc)


def _env_bootstrap_admin() -> tuple[str, str]:
    """Return ``(username, password_hash)`` for the ``auth.json`` bootstrap admin.

    Both halves are required: the shipped default seeds a username with an
    empty hash, which cannot authenticate and therefore is not an admin. An
    empty tuple entry means "no bootstrap admin configured".

    :mod:`deeptutor.services.auth` is imported lazily because it imports this
    module. Its resolved globals — rather than a fresh settings read — are the
    source of truth on purpose: they are exactly the credentials
    ``authenticate()`` accepts, so the promotion gate in :func:`save_user` and
    the login path can never disagree about whether an admin already exists.
    """
    try:
        from deeptutor.services import auth as auth_service

        username = str(getattr(auth_service, "AUTH_USERNAME", "") or "")
        password_hash = str(getattr(auth_service, "AUTH_PASSWORD_HASH", "") or "")
    except Exception as exc:  # pragma: no cover - auth settings unavailable
        logger.warning("Could not resolve the bootstrap admin credentials: %s", exc)
        return "", ""
    if not username or not password_hash:
        return "", ""
    return username, password_hash


def _env_admin_record(password_hash: str) -> dict[str, Any]:
    """Build the in-memory record representing the bootstrap admin."""
    return {
        "id": "env-admin",
        "hash": password_hash,
        "role": "admin",
        "created_at": "",
        "disabled": False,
        "avatar": "",
        "preset": "standard",
    }


def load_users(  # nosec B107 - empty defaults mean "no env fallback supplied".
    env_username: str = "",
    env_password_hash: str = "",
) -> dict[str, dict[str, Any]]:
    """Load canonical users, migrating legacy records and env fallback in memory.

    The result is the caller's own copy. Use :func:`load_user` when only one
    account is needed: its cost does not grow with the number of accounts.
    """
    with _USERS_WRITE_LOCK:
        stored = _stored_users_locked(env_username, env_password_hash)
        users = {username: _copy_record(record) for username, record in stored.items()}

    # The bootstrap admin is merged in whenever it is configured, not only when
    # the store is empty. Falling back to it only for an empty store locked the
    # operator who bootstrapped the deployment out of their own instance the
    # moment the first real account was written (#849). A stored record with the
    # same username wins, so the account can later be adopted into the store.
    # The merge is deliberately in-memory only; no write path passes the env
    # arguments, so the bootstrap hash is never persisted into ``users.json``
    # where a rotation of ``auth.json`` could no longer supersede it.
    if env_username and env_password_hash and env_username not in users:
        return {env_username: _env_admin_record(env_password_hash), **users}
    return users


def load_user(  # nosec B107 - empty defaults mean "no env fallback supplied".
    username: str,
    env_username: str = "",
    env_password_hash: str = "",
) -> dict[str, Any] | None:
    """Return a copy of one account, with the same precedence as ``load_users``."""
    with _USERS_WRITE_LOCK:
        record = _stored_users_locked(env_username, env_password_hash).get(username)
        if record is not None:
            return _copy_record(record)
    if env_username and env_password_hash and username == env_username:
        return _env_admin_record(env_password_hash)
    return None


def _stored_users_locked(env_username: str, env_password_hash: str) -> dict[str, dict[str, Any]]:
    """Return the canonical stored accounts; the result is shared and read-only.

    Every authenticated request comes through here, so an unchanged store is
    recognised from its file signature instead of being parsed again. Edits by
    another worker or an operator change the signature and are read at once.
    """
    migrate_legacy_multi_user_tree()
    users: dict[str, dict[str, Any]] | None = None
    problem = ""
    stat: os.stat_result | None = None
    try:
        stat = USERS_FILE.stat()
    except FileNotFoundError:
        users = _migrate_legacy_users()
    except OSError as exc:
        problem = str(exc)
    else:
        snapshot = _users_snapshot
        if (
            snapshot is not None
            and snapshot.path == USERS_FILE
            and snapshot.signature == _store_signature(stat)
        ):
            _ensure_primary_workspace_owner(
                snapshot.users, env_username if env_password_hash else ""
            )
            return snapshot.users
        users, problem = _read_users_document(USERS_FILE)
    if problem:
        _warn_unreadable_store(USERS_FILE, problem)

    if users is None:
        users = {}

    canonical: dict[str, dict[str, Any]] = {}
    changed = False
    for index, (username, value) in enumerate(users.items()):
        role: Role = "admin" if index == 0 else "user"
        if isinstance(value, dict):
            role = normalize_role(str(value.get("role") or ""), role)  # type: ignore[assignment]
        record = _canonical_record(str(username), value, default_role=role)
        if record is None:
            changed = True
            continue
        canonical[str(username)] = record
        changed = changed or record != value

    if changed:
        _write_users(canonical)
    elif stat is not None and not problem:
        _remember_users(stat, canonical)

    # An unreadable store is not a first boot. Never infer ownership from
    # the bootstrap overlay until we can inspect the existing accounts.
    if not problem:
        _ensure_primary_workspace_owner(canonical, env_username if env_password_hash else "")
    return canonical


def _primary_workspace_owner_file() -> Path:
    return USERS_FILE.parent / "primary_workspace_owner.json"


def _primary_workspace_candidate(users: dict[str, dict[str, Any]], env_username: str = "") -> str:
    """Choose the bootstrap username or the first locally registered account."""
    return env_username or _env_bootstrap_admin()[0] or next(iter(users), "")


def _ensure_primary_workspace_owner(users: dict[str, dict[str, Any]], env_username: str) -> None:
    """Pin the historical workspace to the original account on first migration.

    Local registrations append to the user store in creation order. Its first
    account originally received the admin role, even if it has subsequently
    been demoted. A configured bootstrap account precedes local registrations.
    The separate marker survives deletion and never follows a role or username.
    """
    path = _primary_workspace_owner_file()
    if path.exists():
        return
    username = _primary_workspace_candidate(users, env_username)
    if not username:
        return
    owner_id = str(users[username]["id"]) if username in users else "env-admin"
    owner = {"user_id": owner_id}
    if owner_id == "env-admin":
        owner["bootstrap_username"] = username
    try:
        atomic_write_text(path, json.dumps(owner))
    except OSError as exc:
        # Keep readable accounts usable. Only a persisted marker grants access
        # to the historical workspace, and the next load will retry the write.
        _warn_store_once(
            path,
            "Cannot persist workspace owner %s (%s). Historical workspace access is deferred.",
            str(exc),
        )


def primary_workspace_owner_id() -> str:
    """Return the pinned owner id; an unreadable marker never grants ownership."""
    with _USERS_WRITE_LOCK:
        path = _primary_workspace_owner_file()
        try:
            if not path.exists():
                load_users()
            if not path.exists():
                return ""
        except OSError as exc:
            _warn_unreadable_store(path, str(exc))
            return ""
        owner = _read_json(path)
        owner_id = str(owner.get("user_id") or "")
        if owner_id == "env-admin" and owner.get("bootstrap_username") != _env_bootstrap_admin()[0]:
            return ""
        return owner_id


def save_user(
    username: str,
    hashed_password: str,
    role: Role = "user",
    preset: AccountPreset = "standard",
) -> dict[str, Any]:
    # The parent directory is created by ``_write_users`` inside its guarded
    # block, so a first boot on an unwritable volume answers the same 503 as any
    # other write failure instead of raising a raw OSError from here.
    # Read-modify-write must be atomic so concurrent first-time registrations
    # cannot each see an empty store and each promote themselves to admin.
    with _USERS_WRITE_LOCK:
        # Called without the env arguments on purpose: ``users`` is written back
        # to disk below, and the bootstrap admin must stay an in-memory overlay.
        users = load_users()
        env_username, _ = _env_bootstrap_admin()
        # A configured bootstrap admin counts as an existing account, so the
        # first account an operator creates from /admin/users is not silently
        # promoted — that endpoint documents role="user" (#849). Re-saving the
        # bootstrap admin's own username adopts it into the store instead, and
        # must keep the admin role.
        account_exists = bool(users) or (bool(env_username) and env_username != username)
        existing = users.get(username) or {}
        adopting_bootstrap = not existing and env_username == username and bool(env_username)
        effective_role: Role = role if account_exists and not adopting_bootstrap else "admin"
        effective_preset = str(existing.get("preset") or preset or "standard")
        if effective_preset not in {"standard", "learner", "custom"}:
            effective_preset = preset
        record = {
            "id": str(existing.get("id") or new_user_id()),
            "hash": hashed_password,
            "role": effective_role,
            "created_at": str(existing.get("created_at") or utc_now()),
            "disabled": bool(existing.get("disabled", False)),
            "avatar": str(existing.get("avatar") or ""),
            "preset": effective_preset,
            "book_permission": canonical_book_permission(existing.get("book_permission")),
            "learner_profile": normalize_profile(existing.get("learner_profile")),
        }
        users[username] = record
        _write_users(users)
        if adopting_bootstrap and primary_workspace_owner_id() == "env-admin":
            # Adoption creates a real account id for the same configured user.
            # Pin it once so deleting that account cannot restore the old
            # bootstrap overlay's access to the historical workspace.
            atomic_write_text(
                _primary_workspace_owner_file(), json.dumps({"user_id": record["id"]})
            )
        _ensure_primary_workspace_owner(users, env_username)
    return record


def public_user_info(username: str, record: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": record.get("id", ""),
        "username": username,
        "role": record.get("role", "user"),
        "created_at": record.get("created_at", ""),
        "disabled": bool(record.get("disabled", False)),
        "avatar": str(record.get("avatar") or ""),
        "preset": str(record.get("preset") or "standard"),
        "must_change_password": bool(record.get("must_change_password", False)),
        "book_permission": public_permission_dict(
            normalize_book_permission(record.get("book_permission"))
        ),
    }


def list_user_info(  # nosec B107 - empty defaults mean "no env fallback supplied".
    env_username: str = "",
    env_password_hash: str = "",
) -> list[dict[str, Any]]:
    return [
        public_user_info(username, record)
        for username, record in load_users(env_username, env_password_hash).items()
    ]


def get_user(username: str) -> dict[str, Any] | None:
    return load_user(username)


def get_user_by_id(user_id: str) -> tuple[str, dict[str, Any]] | None:
    with _USERS_WRITE_LOCK:
        for username, record in _stored_users_locked("", "").items():
            if str(record.get("id") or "") == user_id:
                return username, _copy_record(record)
    return None


def get_learner_profile(username: str) -> dict[str, Any] | None:
    """Return a learner account's structured profile, if present."""
    record = get_user(username)
    if record is None or str(record.get("preset") or "standard") != "learner":
        return None
    return normalize_profile(record.get("learner_profile"))


def set_learner_profile(username: str, profile: dict[str, Any] | None) -> dict[str, Any] | None:
    """Atomically replace one ordinary user's structured learner profile."""
    with _USERS_WRITE_LOCK:
        users = load_users()
        record = users.get(username)
        if (
            record is None
            or str(record.get("role") or "user") == "admin"
            or str(record.get("preset") or "standard") != "learner"
        ):
            return None
        record["learner_profile"] = normalize_profile(profile)
        _write_users(users)
        return record["learner_profile"]


def set_book_permission(username: str, permission: BookPermission) -> bool:
    """Atomically replace one ordinary user's shared-book permission."""

    if not USERS_FILE.exists():
        return False
    with _USERS_WRITE_LOCK:
        users = load_users()
        record = users.get(username)
        if record is None:
            return False
        record["book_permission"] = public_permission_dict(permission)
        _write_users(users)
    return True


def remove_book_permission_overrides(book_id: str) -> list[str]:
    """Remove a deleted shared book from every explicit ACL.

    Returns affected user ids for the deletion audit summary.
    """

    if not USERS_FILE.exists():
        return []
    affected: list[str] = []
    with _USERS_WRITE_LOCK:
        users = load_users()
        changed = False
        for record in users.values():
            permission = normalize_book_permission(record.get("book_permission"))
            books = permission.books_dict()
            if book_id not in books:
                continue
            books.pop(book_id)
            record["book_permission"] = public_permission_dict(
                BookPermission(
                    create=permission.create,
                    default=permission.default,
                    books=tuple(books.items()),
                )
            )
            affected.append(str(record.get("id") or ""))
            changed = True
        if changed:
            _write_users(users)
    return affected


def delete_user(username: str) -> bool:
    if not USERS_FILE.exists():
        return False
    with _USERS_WRITE_LOCK:
        users = load_users()
        record = users.get(username)
        if record is None:
            return False
        # Removing the candidate before its ownership is pinned could
        # assign the historical workspace to the next account on retry.
        if (
            not _primary_workspace_owner_file().is_file()
            and username == _primary_workspace_candidate(users)
        ):
            raise AccessError(
                status_code=503,
                detail="Cannot delete this account until the workspace owner has been recorded.",
            )
        user_id = str(record.get("id") or "")
        users.pop(username, None)
        _write_users(users)
    try:
        from .guardians import revoke_relationships_for_user

        # Route guards also revalidate both accounts, so a rare cleanup failure
        # can never make a deleted-user relationship usable.
        revoke_relationships_for_user(user_id, reason="user_deleted")
    except Exception:
        logger.exception("Could not revoke guardian relationships after user deletion")
    return True


def set_password(username: str, hashed_password: str) -> dict[str, Any] | None:
    """Replace one account's password hash without changing its identity fields."""
    if not USERS_FILE.exists():
        return None
    with _USERS_WRITE_LOCK:
        users = load_users()
        record = users.get(username)
        if record is None:
            return None
        record["hash"] = hashed_password
        _write_users(users)
        return deepcopy(record)


def set_must_change_password(username: str, required: bool) -> bool:
    """Flag an account as still using an administrator-assigned password.

    Set when an admin provisions the account, cleared once the owner proves
    they know the password and picks a new one.
    """
    if not USERS_FILE.exists():
        return False
    with _USERS_WRITE_LOCK:
        users = load_users()
        record = users.get(username)
        if record is None:
            return False
        record["must_change_password"] = bool(required)
        _write_users(users)
        return True


def set_avatar(username: str, avatar: str) -> bool:
    """Update the avatar marker for an existing user. Returns True on success."""
    if not USERS_FILE.exists():
        return False
    with _USERS_WRITE_LOCK:
        users = load_users()
        if username not in users:
            return False
        users[username]["avatar"] = avatar
        _write_users(users)
    return True


# ---------------------------------------------------------------------------
# Avatar image files — stored next to the user store, keyed by user id
# ---------------------------------------------------------------------------

# Extensions are derived from server-side content sniffing, never from the
# uploaded filename, so this list is also the full set of files we may serve.
AVATAR_EXTENSIONS = ("png", "jpg", "webp")


def _avatar_dir() -> Path:
    # Resolved lazily so tests that monkeypatch AUTH_DIR keep avatars isolated.
    return AUTH_DIR / "avatars"


def get_avatar_file(user_id: str) -> Path | None:
    """Return the stored avatar image for ``user_id``, or None."""
    for ext in AVATAR_EXTENSIONS:
        candidate = _avatar_dir() / f"{user_id}.{ext}"
        if candidate.is_file():
            return candidate
    return None


def save_avatar_file(user_id: str, data: bytes, ext: str) -> Path:
    """Atomically persist an avatar image, replacing any previous one."""
    if ext not in AVATAR_EXTENSIONS:
        raise ValueError(f"Unsupported avatar extension: {ext!r}")
    directory = _avatar_dir()
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"{user_id}.{ext}"
    tmp = directory / f"{user_id}.{ext}.tmp"
    tmp.write_bytes(data)
    tmp.replace(target)
    # A re-upload may change the extension; drop stale siblings.
    for other in AVATAR_EXTENSIONS:
        if other != ext:
            (directory / f"{user_id}.{other}").unlink(missing_ok=True)
    return target


def delete_avatar_file(user_id: str) -> None:
    for ext in AVATAR_EXTENSIONS:
        (_avatar_dir() / f"{user_id}.{ext}").unlink(missing_ok=True)


def set_role(username: str, role: Role) -> bool:
    if role not in VALID_ROLES:
        raise ValueError(f"role must be one of {sorted(VALID_ROLES)}")
    if not USERS_FILE.exists():
        return False
    with _USERS_WRITE_LOCK:
        users = load_users()
        if username not in users:
            return False
        users[username]["role"] = role
        _write_users(users)
    return True


def set_preset(
    username: str, preset: AccountPreset, *, expected_user_id: str | None = None
) -> bool:
    """Update an account's configuration preset without changing its role."""
    if preset not in {"standard", "learner", "custom"}:
        raise ValueError("preset must be 'standard', 'learner', or 'custom'")
    if not USERS_FILE.exists():
        return False
    with _USERS_WRITE_LOCK:
        users = load_users()
        if username not in users:
            return False
        if (
            expected_user_id is not None
            and str(users[username].get("id") or "") != expected_user_id
        ):
            return False
        users[username]["preset"] = preset
        _write_users(users)
    return True


def load_or_create_auth_secret() -> str:
    migrate_legacy_multi_user_tree()
    _migrate_secret()
    try:
        if SECRET_FILE.exists():
            existing = SECRET_FILE.read_text(encoding="utf-8").strip()
            if existing:
                return existing
        generated = secrets.token_hex(32)
        write_secret_text(SECRET_FILE, generated)
        logger.warning(
            "Auth is enabled and no auth_secret file exists. Generated a stable local secret at %s.",
            SECRET_FILE,
        )
        return generated
    except Exception as exc:
        logger.warning("Failed to load/create auth secret at %s: %s", SECRET_FILE, exc)
        return secrets.token_hex(32)
