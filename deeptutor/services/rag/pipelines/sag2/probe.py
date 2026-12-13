"""Read-only readiness probe for a SAG2 lexical index directory."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .config import PROVIDER
from .lexical_store import DB_FILENAME, MANIFEST_FILENAME


def inspect_sag2_dir(storage_dir: Path) -> tuple[bool, str, int | None, dict[str, Any]]:
    """Return ``(ready, failure_summary, doc_count, diagnostics)`` for ``storage_dir``."""
    db_path = storage_dir / DB_FILENAME
    manifest_path = storage_dir / MANIFEST_FILENAME
    diagnostics: dict[str, Any] = {
        "db_exists": db_path.is_file(),
        "manifest_exists": manifest_path.is_file(),
    }
    if not db_path.is_file():
        return False, "Missing SAG2 SQLite lexical index.", 0, diagnostics
    if not manifest_path.is_file():
        return False, "Missing SAG2 manifest.json.", 0, diagnostics
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return False, f"Unreadable SAG2 manifest: {exc}", 0, diagnostics
    if manifest.get("provider") != PROVIDER:
        return False, "SAG2 manifest provider mismatch.", 0, diagnostics
    doc_count = int(manifest.get("doc_count") or 0)
    diagnostics["passage_count"] = int(manifest.get("passage_count") or 0)
    diagnostics["updated_at"] = manifest.get("updated_at")
    if doc_count <= 0:
        return False, "SAG2 index contains no documents.", 0, diagnostics
    return True, "", doc_count, diagnostics
