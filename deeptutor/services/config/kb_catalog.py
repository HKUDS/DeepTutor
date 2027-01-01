"""File operations shared by knowledge-base management and retrieval."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from deeptutor.services.config.catalog_lock import catalog_lock
from deeptutor.services.file_io import atomic_write_json

# Also a translation key in the web client.
DAMAGED_CATALOG_MESSAGE = (
    "The knowledge base list file (kb_config.json) is damaged and cannot be read. "
    "Your documents have not been deleted. Restore the file from a backup, then reload."
)


class KnowledgeBaseCatalogError(ValueError):
    """The catalog holds data that cannot be read, so it must not be overwritten."""

    def __init__(self) -> None:
        super().__init__(DAMAGED_CATALOG_MESSAGE)


class KnowledgeBaseCatalog:
    def __init__(self, path: Path):
        self.path = path

    def locked(self):
        """Hold across the entire read, validation and write."""
        return catalog_lock(self.path)

    def read(self, *, require_entries: bool = False) -> dict[str, Any]:
        """Read an atomic snapshot. Never turn an unreadable file into an empty write."""
        try:
            content = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {"knowledge_bases": {}}
        except UnicodeDecodeError as exc:
            raise KnowledgeBaseCatalogError from exc
        if not content.strip() and not require_entries:
            return {"knowledge_bases": {}}  # Nothing in it to lose.
        try:
            data = json.loads(content)
        except ValueError as exc:
            raise KnowledgeBaseCatalogError from exc
        if not isinstance(data, dict) or any(
            not isinstance(data.get(key, {}), dict) for key in ("knowledge_bases", "defaults")
        ):
            raise KnowledgeBaseCatalogError
        if require_entries and "knowledge_bases" not in data:
            raise ValueError("Missing knowledge base entries")
        data.setdefault("knowledge_bases", {})
        return data

    def write(self, data: dict[str, Any]) -> None:
        """Commit a snapshot prepared under locked()."""
        atomic_write_json(self.path, data)
