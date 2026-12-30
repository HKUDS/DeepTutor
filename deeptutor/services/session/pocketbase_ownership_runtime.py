"""Versioned PocketBase ownership protocol; never fall back after a trusted write."""

from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
import os

from deeptutor.services.config import load_integrations_settings, load_system_settings

_API = "/api/deeptutor/ownership/v1"
PROTECTED_TURN_FIELD = "_pocketbase_ownership_protected"
_TURN_WRITER: ContextVar[tuple[str, str, int] | None] = ContextVar(
    "pocketbase_turn_writer", default=None
)


class PocketBaseOwnershipError(RuntimeError):
    """The protected store refused or could not complete an operation."""

    def __init__(self, code, turn_id=None):
        super().__init__(f"PocketBase ownership operation unavailable: {code}")
        self.code = code
        self.turn_id = turn_id


def ownership_enabled():
    return os.getenv("DEEPTUTOR_POCKETBASE_RESOURCE_OWNERSHIP") == "1"


def require_supported_coordination():
    raw = load_integrations_settings().get("turn_coordination")
    backend = raw.get("backend") if isinstance(raw, dict) else None
    workers = int(load_system_settings().get("backend_workers") or 1)
    if not ownership_enabled() or str(backend or "memory").lower() != "memory" or workers != 1:
        raise PocketBaseOwnershipError("unsupported_deployment")


def ensure_ready(client):
    require_supported_coordination()
    try:
        value = client.send(f"{_API}/status", {"method": "GET"})
    except Exception as exc:
        raise PocketBaseOwnershipError("readiness_check_failed") from exc
    if (
        not isinstance(value, dict)
        or set(value) != {"version", "ready"}
        or type(value["version"]) is not int
        or value["version"] != 1
        or value["ready"] is not True
    ):
        raise PocketBaseOwnershipError("unsupported_protocol")


def ownership_write(client, action, *, user_id, workspace_id, payload, **context):
    require_supported_coordination()
    try:
        response = client.send(
            f"{_API}/write",
            {
                "method": "POST",
                "body": {
                    "action": action,
                    "user_id": user_id,
                    "workspace_id": workspace_id,
                    "payload": payload,
                    **context,
                },
            },
        )
    except Exception as exc:
        data = getattr(exc, "data", None)
        if getattr(exc, "status", None) == 409 and isinstance(data, dict):
            raise PocketBaseOwnershipError(
                data.get("code") or "write_conflict", data.get("turn_id")
            ) from exc
        raise PocketBaseOwnershipError("write_failed") from exc
    if not isinstance(response, dict) or set(response) != {"value"}:
        raise PocketBaseOwnershipError("unsupported_protocol")
    return response["value"]


@contextmanager
def pocketbase_turn_writes(turn_id, owner_id, fencing_token):
    """Bind writes lacking protocol-level generation arguments to their executing turn."""
    token = _TURN_WRITER.set((turn_id, owner_id, fencing_token))
    try:
        yield
    finally:
        _TURN_WRITER.reset(token)


def current_turn_writer():
    return _TURN_WRITER.get()


def bind_pocketbase_turn_writer(fn):
    @wraps(fn)
    async def with_writer(self, execution):
        if not getattr(self.store, "resource_history_coverage", None) or not ownership_enabled():
            return await fn(self, execution)
        lease = execution.lease
        with pocketbase_turn_writes(
            execution.turn_id, lease.owner_id if lease else "", lease.fencing_token if lease else 0
        ):
            return await fn(self, execution)

    return with_writer
