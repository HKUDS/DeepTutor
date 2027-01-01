from __future__ import annotations

from datetime import datetime
import json
import logging
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict

from deeptutor.core.kb_types import is_connected_kb, normalize_mcp_mount
from deeptutor.services.config.kb_catalog import KnowledgeBaseCatalog
from deeptutor.services.path_service import get_path_service
from deeptutor.services.rag.factory import (
    DEFAULT_PROVIDER,
    KNOWN_PROVIDERS,
    has_ready_provider_index,
    normalize_provider_name,
)

logger = logging.getLogger(__name__)

# Legacy fallback only — frozen at admin scope at import time. Production code
# must enter through ``get_kb_config_service()`` (not used directly here, see
# ``deeptutor/services/config/__init__.py``) which resolves the path lazily.
DEFAULT_CONFIG_PATH = get_path_service().get_knowledge_bases_root() / "kb_config.json"


def _default_payload() -> dict[str, Any]:
    return {
        "defaults": {
            "default_kb": None,
            "rag_provider": DEFAULT_PROVIDER,
            "search_mode": "hybrid",
            # Per-engine default retrieval mode, set from the engine cards
            # (e.g. {"lightrag": "hybrid", "graphrag": "local"}). A KB's own
            # ``search_mode`` still wins; this is the fallback for that engine.
            "provider_modes": {},
        },
        "knowledge_bases": {},
    }


class KnowledgeBasePreferences(BaseModel):
    model_config = ConfigDict(extra="forbid")

    description: str | None = None
    search_mode: str | None = None
    rag_provider: str | None = None
    # Per-KB LlamaIndex chunking / parsing overrides; ``{}`` clears them.
    indexing_overrides: dict[str, Any] | None = None


class BindingConflict(ValueError):
    """A preference update would invalidate a bound index or embedding."""


class KnowledgeBaseConfigService:
    _instances: dict[str, "KnowledgeBaseConfigService"] = {}

    def __init__(self, config_path: Path | None = None):
        self.config_path = config_path or DEFAULT_CONFIG_PATH
        self.catalog = KnowledgeBaseCatalog(self.config_path)

    @classmethod
    def get_instance(cls, config_path: Path | None = None) -> "KnowledgeBaseConfigService":
        resolved = (
            config_path or get_path_service().get_knowledge_bases_root() / "kb_config.json"
        ).resolve()
        key = str(resolved)
        if key not in cls._instances:
            cls._instances[key] = cls(resolved)
        return cls._instances[key]

    def read_catalog(self) -> tuple[dict[str, Any], bool]:
        """Share provider migration with the manager without persisting on simple reads."""
        data = self.catalog.read()
        data.pop("default", None)
        data["defaults"] = {**_default_payload()["defaults"], **data.get("defaults", {})}
        return data, self._normalize_payload(data)

    def _load_config(self) -> dict[str, Any]:
        return self.read_catalog()[0]

    def _normalize_payload(self, payload: dict[str, Any]) -> bool:
        changed = False
        defaults = payload.setdefault("defaults", _default_payload()["defaults"])
        defaults["rag_provider"] = normalize_provider_name(defaults.get("rag_provider"))

        knowledge_bases = payload.setdefault("knowledge_bases", {})
        kb_base_dir = self.config_path.parent
        for kb_name, config in knowledge_bases.items():
            if not isinstance(config, dict):
                continue
            changed |= normalize_mcp_mount(config)
            if is_connected_kb(config):
                continue

            before = config.copy()
            raw_provider = config.get("rag_provider")
            if not raw_provider:
                from deeptutor.services.rag.provider_binding import load_metadata_provider

                raw_provider = load_metadata_provider(kb_base_dir, kb_name)
            config["rag_provider"] = normalize_provider_name(raw_provider)

            # A KB indexed with an engine that no longer exists collapses to the
            # default and must be rebuilt.
            if (
                isinstance(raw_provider, str)
                and raw_provider.strip()
                and raw_provider.strip().lower() not in KNOWN_PROVIDERS
            ):
                config["needs_reindex"] = True

            kb_dir = kb_base_dir / kb_name
            legacy_storage = kb_dir / "rag_storage"
            if (
                config["rag_provider"] == DEFAULT_PROVIDER
                and legacy_storage.exists()
                and legacy_storage.is_dir()
                and not has_ready_provider_index(kb_dir, DEFAULT_PROVIDER)
            ):
                config["needs_reindex"] = True
                if config.get("status") == "ready":
                    config["status"] = "needs_reindex"

            changed |= before != config
        return changed

    @staticmethod
    def _ensure_kb(data: dict, kb_name: str) -> dict[str, Any]:
        knowledge_bases = data["knowledge_bases"]
        if kb_name not in knowledge_bases:
            knowledge_bases[kb_name] = {
                "path": kb_name,
                "description": f"Knowledge base: {kb_name}",
            }
        return knowledge_bases[kb_name]

    def get_kb_config(self, kb_name: str) -> dict[str, Any]:
        return self.merged_config(self._load_config(), kb_name)

    @staticmethod
    def merged_config(config: dict, kb_name: str) -> dict[str, Any]:
        defaults = dict(config.get("defaults", {}))
        kb_config = dict(config.get("knowledge_bases", {}).get(kb_name, {}))
        merged = {
            "default_kb": defaults.get("default_kb"),
            "rag_provider": defaults.get("rag_provider", DEFAULT_PROVIDER),
            "search_mode": kb_config.get("search_mode") or defaults.get("search_mode", "hybrid"),
            "needs_reindex": bool(kb_config.get("needs_reindex", False)),
            **kb_config,
        }
        merged["rag_provider"] = normalize_provider_name(merged.get("rag_provider"))
        return merged

    def set_kb_config(self, kb_name: str, config: dict[str, Any]) -> None:
        """Trusted lifecycle writes only. User edits must go through update_preferences."""
        with self.catalog.locked():
            data = self.catalog.read()
            entry = self._ensure_kb(data, kb_name)
            entry.update(config)
            self._normalize_payload(data)
            self.catalog.write(data)

    def set_kb_config_if_unchanged(
        self, kb_name: str, expected: dict[str, Any], config: dict[str, Any]
    ) -> bool:
        """Update an existing KB only while its merged configuration matches the read snapshot."""
        with self.catalog.locked():
            data = self._load_config()
            entry = data["knowledge_bases"].get(kb_name)
            if entry is None or self.merged_config(data, kb_name) != expected:
                return False
            entry.update(config)
            self.catalog.write(data)
            return True

    def update_preferences(self, kb_name: str, updates: dict[str, Any]) -> dict[str, Any]:
        """Apply user preferences atomically. Index publication owns binding changes."""
        with self.catalog.locked():
            data = self._load_config()
            entry = data["knowledge_bases"].get(kb_name)
            if entry is None:
                raise KeyError(kb_name)
            current = self.merged_config(data, kb_name)
            # Legacy clients echo the full GET response. Ignore unchanged
            # read-only fields, but never persist user-supplied system state.
            patch = {}
            for key, value in updates.items():
                if key not in KnowledgeBasePreferences.model_fields:
                    if key in {"api_key", "client_id", "server_url", "vault_path", "external_path"}:
                        raise ValueError("Private knowledge base settings cannot be edited here.")
                    if key in current and current[key] == value:
                        continue
                    if key.startswith("embedding_"):
                        raise BindingConflict(
                            "Change a knowledge base's embedding model through re-indexing."
                        )
                patch[key] = value
            updates = KnowledgeBasePreferences.model_validate(patch).model_dump(exclude_none=True)

            if "rag_provider" in updates:
                provider = normalize_provider_name(updates["rag_provider"])
                previous = current["rag_provider"]
                if provider != previous:
                    if is_connected_kb(entry):
                        raise BindingConflict("Connected knowledge bases cannot switch providers.")
                    if has_ready_provider_index(self.config_path.parent / kb_name, previous):
                        raise BindingConflict(
                            f"Knowledge base '{kb_name}' already has a ready {previous} index. "
                            "Provider changes require an explicit re-index/migration."
                        )
                    entry.update(
                        rag_provider=provider,
                        needs_reindex=True,
                        status="needs_reindex",
                        progress={
                            "stage": "needs_reindex",
                            "message": (
                                f"Provider changed from {previous} to {provider}; "
                                "re-index this knowledge base before use."
                            ),
                            "percent": 0,
                            "timestamp": datetime.now().isoformat(),
                        },
                    )
            for key in ("description", "search_mode"):
                if key in updates:
                    entry[key] = updates[key]
            if "indexing_overrides" in updates:
                self._apply_indexing_overrides(entry, updates["indexing_overrides"])
            self.catalog.write(data)
            return self.merged_config(data, kb_name)

    @staticmethod
    def _apply_indexing_overrides(entry: dict[str, Any], raw: Any) -> None:
        """Persist validated overrides. Existing indexes are never mutated here;
        the next full build applies them (appends keep published params)."""
        from deeptutor.services.rag.pipelines.llamaindex.indexing_params import (
            OVERRIDES_KEY,
            SUPPORTED_PROVIDER,
            normalize_overrides,
            overrides_from_entry,
        )

        overrides = normalize_overrides(raw)
        if overrides == overrides_from_entry(entry):
            return
        provider = normalize_provider_name(entry.get("rag_provider"))
        if overrides and (provider != SUPPORTED_PROVIDER or is_connected_kb(entry)):
            raise ValueError(
                "Per-knowledge-base chunking and parsing overrides are only supported "
                "for LlamaIndex knowledge bases."
            )
        if overrides:
            entry[OVERRIDES_KEY] = overrides
        else:
            entry.pop(OVERRIDES_KEY, None)

    def get_rag_provider(self, kb_name: str) -> str:
        return normalize_provider_name(self.get_kb_config(kb_name).get("rag_provider"))

    def set_rag_provider(self, kb_name: str, provider: str) -> None:
        with self.catalog.locked():
            if kb_name in self.catalog.read()["knowledge_bases"]:
                self.update_preferences(kb_name, {"rag_provider": provider})
            else:
                self.set_kb_config(kb_name, {"rag_provider": normalize_provider_name(provider)})

    def get_search_mode(self, kb_name: str) -> str:
        return str(self.get_kb_config(kb_name).get("search_mode", "hybrid"))

    def set_search_mode(self, kb_name: str, mode: str) -> None:
        self.set_kb_config(kb_name, {"search_mode": mode})

    def get_provider_mode(self, provider: str) -> str:
        """Global default retrieval mode for an engine ("" when unset)."""
        config = self._load_config()
        modes = config.get("defaults", {}).get("provider_modes", {})
        return str(modes.get(provider, "")) if isinstance(modes, dict) else ""

    def set_provider_mode(self, provider: str, mode: str) -> None:
        with self.catalog.locked():
            data = self._load_config()
            defaults = data["defaults"]
            modes = defaults.setdefault("provider_modes", {})
            modes[provider] = mode
            self.catalog.write(data)

    def delete_kb_config(self, kb_name: str) -> bool:
        with self.catalog.locked():
            data = self._load_config()
            knowledge_bases = data["knowledge_bases"]
            if kb_name in knowledge_bases:
                del knowledge_bases[kb_name]
                if data["defaults"].get("default_kb") == kb_name:
                    data["defaults"]["default_kb"] = None
                self.catalog.write(data)
                return True
            return False

    def get_all_configs(self) -> dict[str, Any]:
        return self._load_config()

    def set_global_defaults(self, defaults: dict[str, Any]) -> None:
        with self.catalog.locked():
            data = self._load_config()
            current = data["defaults"]
            current.update(defaults)
            self.catalog.write(data)

    def set_default_kb(self, kb_name: str | None) -> None:
        self.set_global_defaults({"default_kb": kb_name})

    def get_default_kb(self) -> str | None:
        config = self._load_config()
        return config.get("defaults", {}).get("default_kb")

    def sync_from_metadata(self, kb_name: str, kb_base_dir: Path) -> None:
        self._import_metadata([kb_base_dir / kb_name])

    def sync_all_from_metadata(self, kb_base_dir: Path) -> None:
        if kb_base_dir.is_dir():
            self._import_metadata(
                [
                    path
                    for path in kb_base_dir.iterdir()
                    if not path.name.startswith(".") and path.is_dir() and not path.is_symlink()
                ]
            )

    def _import_metadata(self, directories: list[Path]) -> None:
        """Backfill legacy fields in one transaction, never replacing catalog values."""
        with self.catalog.locked():
            data = self.catalog.read()
            changed = False
            for directory in directories:
                entry = data["knowledge_bases"].get(directory.name, {})
                if is_connected_kb(entry):
                    continue
                try:
                    with (directory / "metadata.json").open(encoding="utf-8") as handle:
                        metadata = json.load(handle)
                except FileNotFoundError:
                    continue
                except (OSError, ValueError) as exc:
                    logger.warning("Failed to load KB metadata for %s: %s", directory.name, exc)
                    continue
                if not isinstance(metadata, dict):
                    continue
                missing = {
                    key: metadata[key]
                    for key in ("rag_provider", "search_mode")
                    if key not in entry
                    and isinstance(metadata.get(key), str)
                    and metadata[key].strip()
                }
                if missing:
                    self._ensure_kb(data, directory.name).update(missing)
                    changed = True
            if changed:
                self._normalize_payload(data)
                self.catalog.write(data)


def get_kb_config_service() -> KnowledgeBaseConfigService:
    return KnowledgeBaseConfigService.get_instance(
        get_path_service().get_knowledge_bases_root() / "kb_config.json"
    )


__all__ = ["KnowledgeBaseConfigService", "get_kb_config_service"]
