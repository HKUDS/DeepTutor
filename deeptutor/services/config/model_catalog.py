from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from copy import deepcopy
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
from typing import Any
from uuid import uuid4

from deeptutor.services.path_service import get_path_service
from deeptutor.services.provider_registry import (
    api_format_for_provider,
    api_format_from_legacy,
    find_by_name,
    wire_api_for_provider,
    wire_api_from_api_format,
)

from .embedding_endpoint import (
    is_gemini_native_embedding_endpoint,
    normalize_embedding_endpoint_for_display,
)

# Fallback only — frozen at admin scope at import time. Production code should
# enter through ``get_model_catalog_service()`` so the path is resolved from the
# current user's PathService on every call.
CATALOG_PATH = get_path_service().get_settings_file("model_catalog")

# A fixed placeholder is returned to settings clients instead of provider
# credentials. It is also accepted on write as "keep the stored value", so a
# load/edit/save round trip never sends a real secret to the browser.
CATALOG_SECRET_MASK = "***"
_SECRET_FIELD_HINTS = ("api_key", "apikey", "token", "secret", "password")


def _is_secret_field(name: str) -> bool:
    normalized = name.lower()
    return any(hint in normalized for hint in _SECRET_FIELD_HINTS)


def _redact_secret_value(value: Any) -> Any:
    if isinstance(value, str):
        return CATALOG_SECRET_MASK if value else value
    if isinstance(value, dict):
        return {key: _redact_secret_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_redact_secret_value(item) for item in value]
    return value


def _redact_profile(profile: dict[str, Any]) -> None:
    for key, value in list(profile.items()):
        # Header values are credentials often enough that none of them should
        # cross the API boundary. This also covers JSON-string header maps.
        if key == "extra_headers" or _is_secret_field(key):
            profile[key] = _redact_secret_value(value)


def redact_catalog_secrets(catalog: dict[str, Any]) -> dict[str, Any]:
    """Return an API-safe catalog without mutating stored configuration."""

    redacted = deepcopy(catalog)
    for connection in redacted.get("connections", []) or []:
        if isinstance(connection, dict):
            _redact_profile(connection)
    for service in redacted.get("services", {}).values():
        if not isinstance(service, dict):
            continue
        for profile in service.get("profiles", []):
            if isinstance(profile, dict):
                _redact_profile(profile)
    return redacted


def _restore_secret_value(proposed: Any, current: Any) -> Any:
    if proposed == CATALOG_SECRET_MASK:
        return deepcopy(current)
    if isinstance(proposed, dict) and isinstance(current, dict):
        return {
            key: _restore_secret_value(value, current.get(key)) for key, value in proposed.items()
        }
    if isinstance(proposed, list) and isinstance(current, list):
        return [
            _restore_secret_value(value, current[index] if index < len(current) else None)
            for index, value in enumerate(proposed)
        ]
    return proposed


def _restore_profile_secrets(proposed: dict[str, Any], current: dict[str, Any]) -> None:
    for key, value in list(proposed.items()):
        if key == "extra_headers" or _is_secret_field(key):
            proposed[key] = _restore_secret_value(value, current.get(key))


def restore_catalog_secrets(
    proposed_catalog: dict[str, Any], current_catalog: dict[str, Any]
) -> dict[str, Any]:
    """Replace secret placeholders with stored values from the same profile."""

    restored = deepcopy(proposed_catalog)
    current_connections = {
        connection.get("id"): connection
        for connection in current_catalog.get("connections", []) or []
        if isinstance(connection, dict) and connection.get("id")
    }
    for connection in restored.get("connections", []) or []:
        if not isinstance(connection, dict):
            continue
        current_connection = current_connections.get(connection.get("id"))
        if current_connection is not None:
            _restore_profile_secrets(connection, current_connection)
    current_services = current_catalog.get("services", {})
    for service_name, proposed_service in restored.get("services", {}).items():
        if not isinstance(proposed_service, dict):
            continue
        current_service = current_services.get(service_name, {})
        current_profiles = {
            profile.get("id"): profile
            for profile in current_service.get("profiles", [])
            if isinstance(profile, dict) and profile.get("id")
        }
        for profile in proposed_service.get("profiles", []):
            if not isinstance(profile, dict):
                continue
            current_profile = current_profiles.get(profile.get("id"))
            if current_profile is not None:
                _restore_profile_secrets(profile, current_profile)
    return restored


def _service_shell() -> dict[str, Any]:
    return {
        "active_profile_id": None,
        "active_model_id": None,
        "profiles": [],
    }


def _search_shell() -> dict[str, Any]:
    return {
        "active_profile_id": None,
        "profiles": [],
    }


#: Optional realtime full-duplex voice service key inside ``catalog["services"]``.
#: Kept outside ``SERVICE_NAMES`` so existing settings-readiness and i18n
#: matrices stay unaffected unless/until realtime_voice is configured.
REALTIME_VOICE_SERVICE_NAME = "realtime_voice"

# Every service the catalog holds, in the order the settings UI lists them.
SERVICE_NAMES: tuple[str, ...] = (
    "llm",
    "task",
    "embedding",
    "search",
    "tts",
    "stt",
    "imagegen",
    "videogen",
)

# Services whose profiles a connection can supply credentials to. ``search``
# is excluded: its providers are a different namespace (Brave, Tavily, ...)
# that happens to overlap by name with a handful of model vendors only.
CONNECTABLE_SERVICES: tuple[str, ...] = (
    "llm",
    "task",
    "embedding",
    "tts",
    "stt",
    "imagegen",
    "videogen",
)

# Where a connection's API base has to grow a path before a service's adapter
# can post to it. Voice/generation adapters append their own path to an API
# base; embedding adapters use the configured URL verbatim.
_CONNECTION_BASE_SUFFIX: dict[str, str] = {"embedding": "/embeddings"}

# Credential fields a linked profile inherits from its connection. base_url is
# handled separately because it is per-service (see _CONNECTION_BASE_SUFFIX).
_CONNECTION_CREDENTIAL_FIELDS: tuple[str, ...] = (
    "api_key",
    "api_version",
    "extra_headers",
    "app_id",
)

#: Services whose profiles are LLM-shaped and therefore carry an API format.
LLM_SHAPED_SERVICES: tuple[str, ...] = ("llm", "task")

#: Upper bound on the ordered fallback chain (#2693). Mirrors
#: ``services/llm/failover.MAX_CANDIDATES`` without importing it: the catalog
#: layer must not depend on the runtime layer.
_MAX_FALLBACK_CANDIDATES = 4

# Per-model capability overrides a user may set. Absent means "let the
# built-in tables decide"; only explicit booleans are kept.
MODEL_CAPABILITY_KEYS: tuple[str, ...] = ("tools", "vision", "json_output", "reasoning")

_DASHSCOPE_VOICE_BINDINGS = {"dashscope", "aliyun", "bailian"}


def _normalize_model_capabilities(model: dict[str, Any]) -> bool:
    raw = model.get("capabilities")
    cleaned = {
        key: bool(raw[key])
        for key in MODEL_CAPABILITY_KEYS
        if isinstance(raw, dict) and isinstance(raw.get(key), bool)
    }
    if cleaned:
        if model.get("capabilities") != cleaned:
            model["capabilities"] = cleaned
            return True
        return False
    if "capabilities" in model:
        model.pop("capabilities")
        return True
    return False


def _normalized_fallbacks(value: Any) -> list[dict[str, str]]:
    """Keep well-formed, de-duplicated ``{profile_id, model_id}`` entries.

    Bounded to the chain cap: every extra candidate multiplies the worst-case
    time a failing turn spends retrying (#2693).
    """
    if not isinstance(value, list):
        return []
    entries: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for item in value:
        if not isinstance(item, dict):
            continue
        profile_id = str(item.get("profile_id") or "").strip()
        model_id = str(item.get("model_id") or "").strip()
        if not profile_id or not model_id:
            continue
        key = (profile_id, model_id)
        if key in seen:
            continue
        seen.add(key)
        entries.append({"profile_id": profile_id, "model_id": model_id})
        if len(entries) >= _MAX_FALLBACK_CANDIDATES:
            break
    return entries


def _normalize_profile_api_format(profile: dict[str, Any]) -> bool:
    """Settle ``api_format`` and keep ``wire_api`` in step with it.

    Files written before ``api_format`` existed carry only ``wire_api`` (and,
    for Anthropic endpoints, one of the legacy ``*_anthropic`` bindings); the
    format is derived from those so behaviour is unchanged. ``wire_api`` is
    still written because a downgraded DeepTutor reads only that field, and
    ``binding`` is deliberately left alone for the same reason.
    """
    spec = find_by_name(profile.get("binding"))
    before_format = profile.get("api_format")
    before_wire = profile.get("wire_api")
    if before_format is None:
        api_format = api_format_from_legacy(spec, before_wire)
    else:
        api_format = api_format_for_provider(before_format, spec)
    wire_api = wire_api_for_provider(wire_api_from_api_format(api_format), spec)
    profile["api_format"] = api_format
    profile["wire_api"] = wire_api
    return before_format != api_format or before_wire != wire_api


def _connection_base_url_for(service_name: str, connection_base: str) -> str:
    return connection_base.rstrip("/") + _CONNECTION_BASE_SUFFIX.get(service_name, "")


def _default_catalog() -> dict[str, Any]:
    return {
        "version": 1,
        "connections": [],
        "services": {
            name: _search_shell() if name == "search" else _service_shell()
            for name in SERVICE_NAMES
        },
    }


class ModelCatalogService:
    _instances: dict[str, "ModelCatalogService"] = {}

    def __init__(self, path: Path | None = None):
        self.path = path or CATALOG_PATH
        self._lock = threading.RLock()
        self._lock_local = threading.local()

    @contextmanager
    def _interprocess_lock(self) -> Iterator[None]:
        """Serialize catalog reads/writes across both threads and processes."""
        with self._lock:
            depth = getattr(self._lock_local, "depth", 0)
            if depth > 0:
                self._lock_local.depth = depth + 1
                try:
                    yield
                finally:
                    self._lock_local.depth -= 1
                return
            # Keep a stable lock inode outside the atomic writer's temporary-file namespace.
            lock_path = self.path.parent / ".locks" / (self.path.name + ".lock")
            lock_path.parent.mkdir(parents=True, exist_ok=True)
            with lock_path.open("a+b") as handle:
                handle.seek(0, os.SEEK_END)
                if handle.tell() == 0:
                    handle.write(b"\0")
                    handle.flush()
                handle.seek(0)
                if sys.platform == "win32":
                    import msvcrt

                    msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
                else:
                    import fcntl

                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
                self._lock_local.depth = 1
                try:
                    yield
                finally:
                    self._lock_local.depth = 0
                    handle.seek(0)
                    if sys.platform == "win32":
                        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    @classmethod
    def get_instance(cls, path: Path | None = None) -> "ModelCatalogService":
        resolved = (path or get_path_service().get_settings_file("model_catalog")).resolve()
        key = str(resolved)
        if key not in cls._instances:
            cls._instances[key] = cls(resolved)
        return cls._instances[key]

    def load(self) -> dict[str, Any]:
        # Reads may migrate defaults. Serialize the complete read/migrate/write
        # with settings updates so an older snapshot cannot overwrite a save
        # or hold the destination open during this instance's replace (#1984).
        with self._interprocess_lock():
            loaded = self._read_existing_catalog()
            if loaded:
                catalog = _default_catalog()
                catalog.update({k: v for k, v in loaded.items() if k != "services"})
                catalog["services"].update(loaded.get("services", {}))
                merged_defaults = catalog != loaded
                before = deepcopy(catalog)
                self._normalize(catalog)
                if merged_defaults or catalog != before:
                    self.save(catalog)
                return catalog

            catalog = _default_catalog()
            self._normalize(catalog)
            self.save(catalog)
            return catalog

    def _read_existing_catalog(self) -> dict[str, Any]:
        if not self.path.exists() or self.path.stat().st_size == 0:
            return {}
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return {}
        return loaded if isinstance(loaded, dict) else {}

    def save(self, catalog: dict[str, Any]) -> dict[str, Any]:
        with self._interprocess_lock():
            normalized = deepcopy(catalog)
            self._normalize(normalized)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, temp_name = tempfile.mkstemp(
                prefix=f".{self.path.name}.",
                suffix=".tmp",
                dir=self.path.parent,
            )
            temp_path = Path(temp_name)
            try:
                with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                    json.dump(normalized, handle, indent=2, ensure_ascii=False)
                    handle.write("\n")
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temp_path, self.path)
            finally:
                temp_path.unlink(missing_ok=True)
            return normalized

    def update(self, mutator: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
        with self._interprocess_lock():
            catalog = self.load()
            mutator(catalog)
            return self.save(catalog)

    def apply(self, catalog: dict[str, Any] | None = None) -> dict[str, Any]:
        current = self.save(catalog or self.load())
        return {"catalog_path": str(self.path), "services": list(current.get("services", {}))}

    def resolve_connections(self, catalog: dict[str, Any]) -> dict[str, Any]:
        """Mirror linked connections' credentials into profiles, without saving.

        ``save`` mirrors connections as a side effect of persisting, so a
        connection-linked profile only becomes self-contained once applied.
        A test run against an unapplied draft needs the same mirroring
        in-memory — a profile created by copying another and pointing it at
        the same ``connection_id`` (e.g. bringing a provider over from the
        LLM service) has no credentials of its own until this runs.
        """

        resolved = deepcopy(catalog)
        connections = self._normalize_connections(resolved)
        for service_name in SERVICE_NAMES:
            if service_name not in CONNECTABLE_SERVICES:
                continue
            service = resolved.get("services", {}).get(service_name)
            if not isinstance(service, dict):
                continue
            for profile in service.get("profiles", []):
                if isinstance(profile, dict):
                    self._apply_connection(profile, service_name, connections)
        return resolved

    def _drop_legacy_llm_tasks(self, catalog: dict[str, Any]) -> bool:
        """Remove the short-lived per-task pointers under ``services.llm``.

        Task models briefly lived there as two independent {profile, model}
        references. They are one service now — configured exactly like the LLM
        it stands in for — so the old key is dead weight.
        """
        service = catalog.get("services", {}).get("llm", {})
        if isinstance(service, dict) and "tasks" in service:
            service.pop("tasks")
            return True
        return False

    def _drop_retired_task_overrides(self, catalog: dict[str, Any]) -> bool:
        """Remove per-task pins whose task no longer exists.

        Nothing reads them, but the settings page counts every pin when deciding
        whether a model is still in use — and offers no row to clear one for a
        task it no longer lists — so a stale pin would lock its model forever.
        """
        from deeptutor.services.model_selection.tasks import TASK_KINDS, TASK_OVERRIDES_KEY

        service = catalog.get("services", {}).get("task", {})
        overrides = service.get(TASK_OVERRIDES_KEY) if isinstance(service, dict) else None
        if not isinstance(overrides, dict):
            return False
        known = {str(spec.kind) for spec in TASK_KINDS}
        retired = [key for key in overrides if key not in known]
        for key in retired:
            overrides.pop(key)
        if retired and not overrides:
            service.pop(TASK_OVERRIDES_KEY)
        return bool(retired)

    def _normalize_connections(self, catalog: dict[str, Any]) -> dict[str, dict[str, Any]]:
        """Fill in connection defaults and return them keyed by id."""
        raw = catalog.get("connections")
        if not isinstance(raw, list):
            raw = []
            catalog["connections"] = raw
        connections: dict[str, dict[str, Any]] = {}
        for connection in raw:
            if not isinstance(connection, dict):
                continue
            connection.setdefault("id", f"conn-{uuid4().hex[:8]}")
            connection.setdefault("provider", "")
            connection.setdefault("name", connection.get("provider") or "Untitled Connection")
            connection.setdefault("api_key", "")
            connection.setdefault("base_url", "")
            connection.setdefault("api_version", "")
            connection.setdefault("extra_headers", {})
            connections[str(connection["id"])] = connection
        return connections

    def _apply_connection(
        self,
        profile: dict[str, Any],
        service_name: str,
        connections: dict[str, dict[str, Any]],
    ) -> bool:
        """Push a linked connection's credentials down into *profile*.

        Mirroring on write rather than resolving on read is deliberate: every
        consumer of the catalog (runtime resolvers, the test runner, personal
        model merging) keeps reading self-contained profiles exactly as it did
        before connections existed, so linking cannot change how a profile
        resolves — only where its credentials were typed.
        """
        connection_id = str(profile.get("connection_id") or "")
        if not connection_id:
            return False
        connection = connections.get(connection_id)
        if connection is None:
            # The connection was deleted: unlink rather than wipe, so the
            # profile keeps working with the credentials it already holds.
            profile.pop("connection_id", None)
            return True
        changed = False
        for field in _CONNECTION_CREDENTIAL_FIELDS:
            value = deepcopy(connection.get(field))
            if profile.get(field) != value:
                profile[field] = value
                changed = True
        for field in ("api_format", "wire_api", "proxy"):
            if field in connection and profile.get(field) != connection[field]:
                profile[field] = deepcopy(connection[field])
                changed = True
        overrides = connection.get("service_overrides")
        override = (
            overrides.get("llm" if service_name == "task" else service_name)
            if isinstance(overrides, dict)
            else None
        )
        if not isinstance(override, dict) or not override.get("enabled"):
            override = {}
        if override.get("binding"):
            field = "provider" if service_name == "search" else "binding"
            if profile.get(field) != override["binding"]:
                profile[field] = override["binding"]
                changed = True
        base_url = str(override.get("base_url") or connection.get("base_url") or "").strip()
        if base_url:
            # Gemini's native embedding endpoint carries the model in its path,
            # so it is not derivable from an API base — leave those alone.
            if (
                not override.get("base_url")
                and service_name == "embedding"
                and is_gemini_native_embedding_endpoint(profile.get("base_url"))
            ):
                return changed
            resolved = _connection_base_url_for(service_name, base_url)
            if profile.get("base_url") != resolved:
                profile["base_url"] = resolved
                changed = True
        return changed

    def _normalize(self, catalog: dict[str, Any]) -> bool:
        services = catalog.setdefault("services", {})
        changed = False
        connections = self._normalize_connections(catalog)
        for name in SERVICE_NAMES:
            services.setdefault(name, _search_shell() if name == "search" else _service_shell())
        for service_name in SERVICE_NAMES:
            service = services[service_name]
            profiles = service.setdefault("profiles", [])
            if service_name == "llm":
                # The ordered fallback chain (#2693). Malformed entries are
                # dropped here so the runtime never has to defend against them;
                # the bound keeps a failure from multiplying the retry budget.
                service["fallbacks"] = _normalized_fallbacks(service.get("fallbacks"))
            for profile in profiles:
                profile.setdefault("id", f"{service_name}-profile-{uuid4().hex[:8]}")
                if service_name in CONNECTABLE_SERVICES and self._apply_connection(
                    profile, service_name, connections
                ):
                    changed = True
                profile.setdefault("name", "Untitled Profile")
                profile.setdefault("api_version", "")
                profile.setdefault("base_url", "")
                profile.setdefault("api_key", "")
                if service_name == "search":
                    profile.setdefault("provider", "brave")
                    profile.setdefault("proxy", "")
                    profile["models"] = []
                else:
                    profile.setdefault("binding", "openai")
                    profile.setdefault("extra_headers", {})
                    if service_name in LLM_SHAPED_SERVICES and _normalize_profile_api_format(
                        profile
                    ):
                        changed = True
                    if service_name == "embedding":
                        models = profile.setdefault("models", [])
                        active_model_id = service.get("active_model_id")
                        active_model = next(
                            (item for item in models if item.get("id") == active_model_id),
                            models[0] if models else {},
                        )
                        before = str(profile.get("base_url") or "")
                        after = normalize_embedding_endpoint_for_display(
                            profile.get("binding"),
                            before,
                            model=active_model.get("model"),
                        )
                        if after != before:
                            profile["base_url"] = after
                            changed = True
                    else:
                        models = profile.setdefault("models", [])
                    for model in models:
                        model.setdefault("id", f"{service_name}-model-{uuid4().hex[:8]}")
                        model.setdefault("name", model.get("model") or "Untitled Model")
                        model.setdefault("model", "")
                        if service_name == "stt" and model["model"] == "paraformer-v2":
                            from .provider_links import resolve_profile_provider

                            # The provider can be overridden on either the profile
                            # or the model. Use the binding the runtime will use.
                            try:
                                effective = resolve_profile_provider(
                                    catalog, service_name, profile, model
                                )
                            except ValueError:
                                effective = {}  # Leave a broken reference for readiness to report.
                            if (
                                str(effective.get("binding") or "").strip().lower()
                                in _DASHSCOPE_VOICE_BINDINGS
                            ):
                                # The old default was a batch API model, but this
                                # adapter always uses the real-time WebSocket.
                                model["model"] = "paraformer-realtime-v2"
                                if model["name"] == "paraformer-v2":
                                    model["name"] = "paraformer-realtime-v2"
                                changed = True
                        if service_name in LLM_SHAPED_SERVICES and _normalize_model_capabilities(
                            model
                        ):
                            changed = True
                        if service_name == "embedding":
                            # Empty default → test_runner auto-fills from the
                            # actual API response on first connection test.
                            model.setdefault("dimension", "")
                            # CSV of supported dims discovered during the last
                            # successful "Test connection" — drives the UI
                            # dropdown. Empty when the model is not in any
                            # adapter's MODELS_INFO map.
                            model.setdefault("supported_dimensions", "")
                        elif service_name == "tts":
                            # Provider/model-specific free-form voice string
                            # (e.g. "alloy", "autumn", "model:voice").
                            model.setdefault("voice", "")
                            model.setdefault("response_format", "")  # Resolve per provider/model.
                        elif service_name == "imagegen":
                            # Generation knobs; empty → provider default.
                            model.setdefault("size", "")
                            model.setdefault("quality", "")
                            model.setdefault("style", "")
                            model.setdefault("response_format", "")
                        elif service_name == "videogen":
                            model.setdefault("aspect_ratio", "")
                            model.setdefault("duration", "")
                            model.setdefault("resolution", "")
            selectable = [
                p
                for p in profiles
                if not p.get("provider_only") and (service_name == "search" or p.get("models"))
            ]
            profile_ids = {profile.get("id") for profile in selectable}
            if selectable and service.get("active_profile_id") not in profile_ids:
                service["active_profile_id"] = selectable[0]["id"]
                changed = True
            if service_name != "search":
                active_profile = next(
                    (
                        item
                        for item in profiles
                        if item.get("id") == service.get("active_profile_id")
                    ),
                    profiles[0] if profiles else None,
                )
                models = (active_profile or {}).get("models") or []
                model_ids = {model.get("id") for model in models}
                if models and service.get("active_model_id") not in model_ids:
                    service["active_model_id"] = models[0]["id"]
                    changed = True
        if self._drop_legacy_llm_tasks(catalog):
            changed = True
        if self._drop_retired_task_overrides(catalog):
            changed = True
        if REALTIME_VOICE_SERVICE_NAME in services and isinstance(
            services[REALTIME_VOICE_SERVICE_NAME], dict
        ):
            if self._normalize_realtime_voice(services[REALTIME_VOICE_SERVICE_NAME], connections):
                changed = True
        return changed

    def _normalize_realtime_voice(
        self, service: dict[str, Any], connections: dict[str, dict[str, Any]]
    ) -> bool:
        """Normalize the optional ``services.realtime_voice`` slot."""
        changed = False
        if "active_profile_id" not in service:
            service["active_profile_id"] = None
            changed = True
        if "active_model_id" not in service:
            service["active_model_id"] = None
            changed = True
        if "show_captions" not in service:
            service["show_captions"] = False
            changed = True
        if "default_pause_grace_ms" not in service:
            service["default_pause_grace_ms"] = 750
            changed = True
        profiles = service.get("profiles")
        if not isinstance(profiles, list):
            profiles = []
            service["profiles"] = profiles
            changed = True
        for profile in profiles:
            if not isinstance(profile, dict):
                continue
            if "id" not in profile:
                profile["id"] = f"realtime_voice-profile-{uuid4().hex[:8]}"
                changed = True
            if self._apply_connection(profile, REALTIME_VOICE_SERVICE_NAME, connections):
                changed = True
            profile.setdefault("name", "Untitled Realtime Voice")
            profile.setdefault("provider", "local_duplex")
            profile.setdefault("binding", profile.get("provider") or "local_duplex")
            profile.setdefault("endpoint_url", profile.get("base_url") or "")
            profile.setdefault("base_url", profile.get("endpoint_url") or "")
            profile.setdefault("api_key", "")
            profile.setdefault("extra_headers", {})
            models = profile.get("models")
            if not isinstance(models, list):
                models = []
                profile["models"] = models
                changed = True
            for model in models:
                if not isinstance(model, dict):
                    continue
                model.setdefault("id", f"realtime_voice-model-{uuid4().hex[:8]}")
                model.setdefault("model", "")
                model.setdefault("name", model.get("model") or "Untitled Model")
                model.setdefault("voice", "")
                model.setdefault("endpoint_url", "")
        selectable = [p for p in profiles if isinstance(p, dict) and not p.get("provider_only")]
        profile_ids = {p.get("id") for p in selectable}
        if selectable and service.get("active_profile_id") not in profile_ids:
            service["active_profile_id"] = selectable[0]["id"]
            changed = True
        active_profile = next(
            (
                p
                for p in profiles
                if isinstance(p, dict) and p.get("id") == service.get("active_profile_id")
            ),
            selectable[0] if selectable else None,
        )
        models = (active_profile or {}).get("models") or []
        model_ids = {m.get("id") for m in models if isinstance(m, dict)}
        if models and service.get("active_model_id") not in model_ids:
            service["active_model_id"] = models[0]["id"]
            changed = True
        return changed

    def get_active_profile(
        self, catalog: dict[str, Any], service_name: str
    ) -> dict[str, Any] | None:
        service = catalog.get("services", {}).get(service_name, {})
        active_id = service.get("active_profile_id")
        for profile in service.get("profiles", []):
            if profile.get("id") == active_id and not profile.get("provider_only"):
                break
        else:
            profiles = [
                p
                for p in service.get("profiles", [])
                if not p.get("provider_only") and (service_name == "search" or p.get("models"))
            ]
            profile = profiles[0] if profiles else None
        if not profile:
            return None
        from .provider_links import resolve_profile_provider

        models = profile.get("models", [])
        model = next(
            (item for item in models if item.get("id") == service.get("active_model_id")),
            models[0] if models else None,
        )
        return resolve_profile_provider(catalog, service_name, profile, model)

    def get_active_model(self, catalog: dict[str, Any], service_name: str) -> dict[str, Any] | None:
        if service_name == "search":
            return None
        service = catalog.get("services", {}).get(service_name, {})
        active_model_id = service.get("active_model_id")
        profile = next(
            (
                p
                for p in service.get("profiles", [])
                if p.get("id") == service.get("active_profile_id")
            ),
            None,
        )
        if profile is None:
            profile = next((p for p in service.get("profiles", []) if p.get("models")), None)
        if not profile:
            return None
        for model in profile.get("models", []):
            if model.get("id") == active_model_id:
                return model
        models = profile.get("models", [])
        return models[0] if models else None


def get_realtime_voice_config(
    catalog: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return resolved active ``realtime_voice`` settings or safe defaults."""
    service_catalog = catalog if catalog is not None else get_model_catalog_service().load()
    services = service_catalog.get("services") if isinstance(service_catalog, dict) else {}
    raw = (services or {}).get(REALTIME_VOICE_SERVICE_NAME)
    if not isinstance(raw, dict):
        return {
            "configured": False,
            "provider": "local_duplex",
            "endpoint_url": "",
            "model": "",
            "voice": "",
            "api_key": "",
            "show_captions": False,
            "default_pause_grace_ms": 750,
            "thinking_mode": "auto",
            "proactive_video": True,
        }
    raw_thinking_mode = str(raw.get("thinking_mode") or "auto").strip().lower()
    thinking_mode = raw_thinking_mode if raw_thinking_mode in {"auto", "on", "off"} else "auto"
    proactive_video = bool(raw.get("proactive_video", True))
    profiles = [p for p in raw.get("profiles", []) if isinstance(p, dict)]
    active_id = raw.get("active_profile_id")
    profile = next(
        (p for p in profiles if p.get("id") == active_id), profiles[0] if profiles else None
    )
    if not profile:
        return {
            "configured": False,
            "provider": "local_duplex",
            "endpoint_url": "",
            "model": "",
            "voice": "",
            "api_key": "",
            "show_captions": bool(raw.get("show_captions", False)),
            "default_pause_grace_ms": max(300, int(raw.get("default_pause_grace_ms") or 750)),
            "thinking_mode": thinking_mode,
            "proactive_video": proactive_video,
        }
    models = [m for m in profile.get("models", []) if isinstance(m, dict)]
    active_model_id = raw.get("active_model_id")
    model = next((m for m in models if m.get("id") == active_model_id), models[0] if models else {})
    endpoint_url = str(
        model.get("endpoint_url") or profile.get("endpoint_url") or profile.get("base_url") or ""
    ).strip()
    provider = str(profile.get("provider") or profile.get("binding") or "local_duplex").strip()
    return {
        "configured": True,
        "provider": provider,
        "endpoint_url": endpoint_url,
        "model": str(model.get("model") or "").strip(),
        "voice": str(model.get("voice") or "").strip(),
        "api_key": str(profile.get("api_key") or ""),
        "show_captions": bool(raw.get("show_captions", False)),
        "default_pause_grace_ms": max(300, int(raw.get("default_pause_grace_ms") or 750)),
        "thinking_mode": thinking_mode,
        "proactive_video": proactive_video,
    }


def get_model_catalog_service() -> ModelCatalogService:
    try:
        from deeptutor.multi_user.context import get_current_user
        from deeptutor.multi_user.paths import get_admin_path_service

        if not get_current_user().is_admin:
            return ModelCatalogService.get_instance(
                get_admin_path_service().get_settings_file("model_catalog")
            )
    except Exception:
        pass
    return ModelCatalogService.get_instance(get_path_service().get_settings_file("model_catalog"))


__all__ = [
    "CATALOG_PATH",
    "CATALOG_SECRET_MASK",
    "CONNECTABLE_SERVICES",
    "LLM_SHAPED_SERVICES",
    "MODEL_CAPABILITY_KEYS",
    "REALTIME_VOICE_SERVICE_NAME",
    "SERVICE_NAMES",
    "ModelCatalogService",
    "get_model_catalog_service",
    "get_realtime_voice_config",
    "redact_catalog_secrets",
    "restore_catalog_secrets",
]
