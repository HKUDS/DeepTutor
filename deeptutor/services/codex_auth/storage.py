"""Private, generation-safe storage for DeepTutor Codex credentials."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import threading
from typing import Any, BinaryIO

from .contracts import CatalogSnapshot, CodexAuthError, CodexCredentials

_SCHEMA_VERSION = 1
_REFRESH_KEYS = (
    "catalog_last_attempt_at",
    "catalog_last_success_at",
    "catalog_last_error_code",
    "catalog_next_refresh_at",
    "catalog_client_version",
    "catalog_version_source",
    "catalog_refresh_lease_until",
    "catalog_refresh_lease_owner",
)


def _is_reparse_point(path: Path) -> bool:
    try:
        attributes = getattr(os.lstat(path), "st_file_attributes", 0)
    except FileNotFoundError:
        return False
    return bool(attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))


def _unsafe_path() -> CodexAuthError:
    return CodexAuthError(
        "unsafe_storage_path",
        "Codex authentication storage uses an unsafe filesystem path.",
        500,
    )


def _assert_safe_directory(path: Path) -> None:
    if path.is_symlink() or _is_reparse_point(path):
        raise _unsafe_path()
    if path.exists() and not path.is_dir():
        raise _unsafe_path()


def _assert_safe_regular_path(path: Path) -> None:
    _assert_safe_directory(path.parent)
    if path.is_symlink() or _is_reparse_point(path):
        raise _unsafe_path()
    if path.exists() and not path.is_file():
        raise _unsafe_path()


@contextmanager
def _locked_file(path: Path) -> Iterator[BinaryIO]:
    _assert_safe_regular_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"\0")
            handle.flush()
        handle.seek(0)
        # ``sys.platform`` rather than ``os.name``: the checker narrows on it,
        # so the Windows-only ``msvcrt`` branch type-checks off Windows too.
        if sys.platform == "win32":
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield handle
        finally:
            handle.seek(0)
            if sys.platform == "win32":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    _assert_safe_regular_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=path.parent,
    )
    temp_path = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp_path, stat.S_IRUSR | stat.S_IWUSR)
        os.replace(temp_path, path)
    finally:
        temp_path.unlink(missing_ok=True)


class CodexCredentialStore:
    """Store credentials only below DeepTutor's explicitly supplied user root."""

    def __init__(self, user_root: Path) -> None:
        self.root = Path(user_root) / "private" / "openai-codex"
        self.credentials_path = self.root / "credentials.v1.json"
        self.state_path = self.root / "state.v1.json"
        self.catalog_cache_path = self.root / "models-cache.v1.json"
        self.lock_path = self.root / "auth.lock"
        self._thread_lock = threading.Lock()

    def assert_safe_location(self) -> None:
        """Raise :class:`CodexAuthError` unless this store sits on plain dirs.

        Both levels are checked, and the parent is the one that matters: a
        store's own ``private/`` lives inside a workspace subtree that other
        accounts' sandboxed ``exec`` can write, so a symlink *there* silently
        redirects the whole store — reading, and worse, relocating — to
        someone else's credentials.
        """
        _assert_safe_directory(self.root.parent)
        _assert_safe_directory(self.root)

    def _ensure_root(self) -> None:
        private_root = self.root.parent
        private_root.mkdir(parents=True, exist_ok=True)
        _assert_safe_directory(private_root)
        self.root.mkdir(exist_ok=True)
        _assert_safe_directory(self.root)
        os.chmod(private_root, stat.S_IRWXU)
        os.chmod(self.root, stat.S_IRWXU)

    @contextmanager
    def _locked(self) -> Iterator[None]:
        with self._thread_lock:
            self._ensure_root()
            with _locked_file(self.lock_path):
                yield

    @staticmethod
    def _read_json(path: Path, *, code: str, message: str) -> dict[str, Any] | None:
        _assert_safe_regular_path(path)
        if not path.exists():
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise CodexAuthError(code, message, 500) from exc
        if not isinstance(payload, dict):
            raise CodexAuthError(code, message, 500)
        return payload

    def _read_state_unlocked(self) -> dict[str, Any]:
        state = self._read_json(
            self.state_path,
            code="state_corrupt",
            message="Stored Codex authentication state is invalid.",
        )
        if state is None:
            return {"schema_version": _SCHEMA_VERSION, "generation": 0}
        generation = state.get("generation")
        if isinstance(generation, bool) or not isinstance(generation, int) or generation < 0:
            raise CodexAuthError(
                "state_corrupt",
                "Stored Codex authentication state is invalid.",
                500,
            )
        return state

    @staticmethod
    def _generation_changed() -> CodexAuthError:
        return CodexAuthError(
            "generation_changed",
            "Codex authentication changed while this operation was running.",
            409,
        )

    def current_generation(self) -> int:
        with self._locked():
            return int(self._read_state_unlocked()["generation"])

    def mark_authentication_rejected(self, generation: int) -> None:
        """Remember a rejected grant across turns, workers and restarts (#1454)."""
        with self._locked():
            state = self._read_state_unlocked()
            if state["generation"] != generation:
                return  # an old request must never invalidate a newly signed-in session
            _atomic_write_json(self.state_path, {**state, "rejected_generation": generation})

    def authentication_rejected(self, generation: int) -> bool:
        with self._locked():
            state = self._read_state_unlocked()
            rejected = state.get("rejected_generation")
            return type(rejected) is int and rejected == generation == state["generation"]

    def load_credentials(self) -> CodexCredentials | None:
        with self._locked():
            state_generation = int(self._read_state_unlocked()["generation"])
            payload = self._read_json(
                self.credentials_path,
                code="credential_corrupt",
                message="Stored Codex credentials are invalid.",
            )
            if payload is None:
                return None
            credentials = CodexCredentials.from_dict(payload)
            if credentials.generation != state_generation:
                return None
            return credentials

    def commit_credentials(
        self,
        credentials: CodexCredentials,
        expected_generation: int,
    ) -> CodexCredentials:
        with self._locked():
            state = self._read_state_unlocked()
            current_generation = int(state["generation"])
            if current_generation != expected_generation:
                raise self._generation_changed()
            next_generation = current_generation + 1
            committed = replace(
                credentials,
                schema_version=_SCHEMA_VERSION,
                generation=next_generation,
            )
            next_state = {
                **state,
                "schema_version": _SCHEMA_VERSION,
                "generation": next_generation,
            }
            try:
                old_payload = self._read_json(
                    self.credentials_path,
                    code="credential_corrupt",
                    message="Stored Codex credentials are invalid.",
                )
            except CodexAuthError as exc:
                if exc.code != "credential_corrupt":
                    raise
                old_payload = None
            if old_payload is None or old_payload.get("account_id") != credentials.account_id:
                for key in _REFRESH_KEYS:
                    next_state.pop(key, None)
            next_state.pop("rejected_generation", None)
            _atomic_write_json(self.state_path, next_state)
            _atomic_write_json(self.credentials_path, committed.to_dict())
            return committed

    def detach_credentials(self) -> CodexCredentials | None:
        """Atomically clear local credentials and advance generation before remote revoke."""
        with self._locked():
            state = self._read_state_unlocked()
            current_generation = int(state["generation"])
            detached: CodexCredentials | None = None
            try:
                payload = self._read_json(
                    self.credentials_path,
                    code="credential_corrupt",
                    message="Stored Codex credentials are invalid.",
                )
                if payload is not None:
                    candidate = CodexCredentials.from_dict(payload)
                    if candidate.generation == current_generation:
                        detached = candidate
            except CodexAuthError as exc:
                if exc.code != "credential_corrupt":
                    raise
            next_generation = current_generation + 1
            state.pop("rejected_generation", None)
            for key in _REFRESH_KEYS:
                state.pop(key, None)
            _atomic_write_json(
                self.state_path,
                {
                    **state,
                    "schema_version": _SCHEMA_VERSION,
                    "generation": next_generation,
                },
            )
            for path in (self.credentials_path, self.catalog_cache_path):
                _assert_safe_regular_path(path)
                path.unlink(missing_ok=True)
            return detached

    def clear_credentials(self, expected_generation: int | None = None) -> int:
        with self._locked():
            state = self._read_state_unlocked()
            current_generation = int(state["generation"])
            if expected_generation is not None and current_generation != expected_generation:
                raise self._generation_changed()
            next_generation = current_generation + 1
            state.pop("rejected_generation", None)
            for key in _REFRESH_KEYS:
                state.pop(key, None)
            _atomic_write_json(
                self.state_path,
                {
                    **state,
                    "schema_version": _SCHEMA_VERSION,
                    "generation": next_generation,
                },
            )
            for path in (self.credentials_path, self.catalog_cache_path):
                _assert_safe_regular_path(path)
                path.unlink(missing_ok=True)
            return next_generation

    def load_catalog_refresh_state(self) -> dict[str, Any]:
        with self._locked():
            state = self._read_state_unlocked()
            return {key: state.get(key) for key in _REFRESH_KEYS}

    def try_acquire_catalog_refresh_lease(
        self,
        owner: str,
        now: int,
        lease_seconds: int,
        expected_generation: int,
        *,
        min_interval_seconds: int | None = None,
        snapshot_fetched_at: int | None = None,
    ) -> bool:
        with self._locked():
            state = self._read_state_unlocked()
            if state["generation"] != expected_generation:
                return False
            rejected = state.get("rejected_generation")
            if type(rejected) is int and rejected == expected_generation:
                return False
            next_at = state.get("catalog_next_refresh_at")
            if next_at is not None:
                if next_at > now:
                    return False
            elif (
                min_interval_seconds is not None
                and snapshot_fetched_at is not None
                and snapshot_fetched_at + min_interval_seconds > now
            ):
                return False
            if (state.get("catalog_refresh_lease_until") or 0) > now:
                return False
            state.update(
                catalog_refresh_lease_owner=owner, catalog_refresh_lease_until=now + lease_seconds
            )
            _atomic_write_json(self.state_path, state)
            return True

    def release_catalog_refresh_lease(self, owner: str) -> None:
        with self._locked():
            state = self._read_state_unlocked()
            if state.get("catalog_refresh_lease_owner") == owner:
                state.update(catalog_refresh_lease_owner=None, catalog_refresh_lease_until=None)
                _atomic_write_json(self.state_path, state)

    def record_catalog_refresh_result(
        self,
        *,
        generation: int,
        attempted_at: int,
        next_refresh_at: int,
        succeeded: bool,
        error_code: str | None,
        client_version: str | None = None,
        version_source: str | None = None,
    ) -> None:
        with self._locked():
            state = self._read_state_unlocked()
            if state["generation"] != generation:
                return
            state.update(
                catalog_last_attempt_at=attempted_at,
                catalog_next_refresh_at=next_refresh_at,
                catalog_last_error_code=error_code,
            )
            if succeeded:
                state.update(
                    catalog_last_success_at=attempted_at,
                    catalog_client_version=client_version,
                    catalog_version_source=version_source,
                )
            _atomic_write_json(self.state_path, state)

    def load_catalog_cache(self) -> dict[str, Any] | None:
        with self._locked():
            return self._read_json(
                self.catalog_cache_path,
                code="catalog_corrupt",
                message="Stored Codex model data is invalid.",
            )

    def save_catalog_cache(self, payload: Mapping[str, Any]) -> None:
        with self._locked():
            _atomic_write_json(self.catalog_cache_path, payload)

    def commit_catalog_cache(self, snapshot: CatalogSnapshot) -> None:
        """Publish a response only while its credential owner and generation are current.

        Validation and publication share logout's interprocess lock. Checking
        before taking this lock would let a late 200 or 304 response recreate
        a cache cleared by logout or overwrite a newer account's version history.
        """
        with self._locked():
            generation = int(self._read_state_unlocked()["generation"])
            if generation != snapshot.generation:
                raise self._generation_changed()
            payload = self._read_json(
                self.credentials_path,
                code="credential_corrupt",
                message="Stored Codex credentials are invalid.",
            )
            if payload is None:
                raise self._generation_changed()
            credentials = CodexCredentials.from_dict(payload)
            account_hash = hashlib.sha256(credentials.account_id.encode("utf-8")).hexdigest()
            if credentials.generation != generation or account_hash != snapshot.account_hash:
                raise self._generation_changed()
            _atomic_write_json(self.catalog_cache_path, snapshot.to_dict())

    def invalidate_catalog_models(self, account_hash: str, *, generation: int) -> None:
        """Atomically invalidate matching models, retaining successful version history.

        Matching and rewriting share the existing interprocess lock with logout,
        so an in-flight auth error cannot recreate a cache that logout cleared.
        A response for an older account or generation cannot invalidate a newer
        catalog either.
        """
        with self._locked():
            try:
                payload = self._read_json(
                    self.catalog_cache_path,
                    code="catalog_corrupt",
                    message="Stored Codex model data is invalid.",
                )
                if payload is None:
                    return
                snapshot = CatalogSnapshot.from_dict(payload)
            except CodexAuthError as exc:
                if exc.code != "catalog_corrupt":
                    raise
                self.catalog_cache_path.unlink(missing_ok=True)
                return
            if snapshot.account_hash != account_hash or snapshot.generation != generation:
                return
            if snapshot.client_version is None:
                self.catalog_cache_path.unlink(missing_ok=True)
                return
            _atomic_write_json(
                self.catalog_cache_path,
                replace(snapshot, models=(), etag=None, models_valid=False).to_dict(),
            )

    def clear_catalog_cache(self) -> None:
        with self._locked():
            _assert_safe_regular_path(self.catalog_cache_path)
            self.catalog_cache_path.unlink(missing_ok=True)
