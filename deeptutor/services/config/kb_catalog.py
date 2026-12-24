"""File operations shared by knowledge-base management and retrieval."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from deeptutor.services.config.catalog_lock import catalog_lock
from deeptutor.services.file_io import atomic_write_json


class KnowledgeBaseCatalog:
    def __init__(self, path: Path):
        self.path = path

    def locked(self):
        """Hold across the entire read, validation and write."""
        return catalog_lock(self.path)

    def read(self, *, require_entries: bool = False) -> dict[str, Any]:
        """Read an atomic snapshot. Never turn an unreadable file into an empty write."""
        try:
            with self.path.open(encoding="utf-8") as handle:
                data = json.load(handle)
        except FileNotFoundError:
            return {"knowledge_bases": {}}
        if not isinstance(data, dict) or any(
            not isinstance(data.get(key, {}), dict) for key in ("knowledge_bases", "defaults")
        ):
            raise ValueError("Invalid knowledge base catalog")
        if require_entries and "knowledge_bases" not in data:
            raise ValueError("Missing knowledge base entries")
        data.setdefault("knowledge_bases", {})
        return data

    def write(self, data: dict[str, Any]) -> None:
        """Commit a snapshot prepared under locked()."""
        atomic_write_json(self.path, data)
