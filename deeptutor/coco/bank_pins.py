"""Which question-bank tags are pinned to the tag bar, per account.

Like a browser's bookmarks bar: only pinned tags show on the bar, in the
order kept here; every other tag is one search away in the tag picker.
Stored as ``workspace/coco/bank_pins.json`` (``{"pinned": [category ids]}``)
so the choice follows the account to any device. Ids of deleted tags may
linger; the page simply skips ids it does not know.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

FILE_NAME = "bank_pins.json"
MAX_PINS = 200


def pins_path(paths: Any) -> Path:
    return paths.get_workspace_dir() / "coco" / FILE_NAME


def _is_id(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def load_pins(path: Path) -> list[int]:
    """Pinned ids in bar order; a missing or damaged file pins nothing."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as exc:
        logger.warning("Ignoring unreadable %s: %s", path.name, type(exc).__name__)
        return []
    pinned = data.get("pinned") if isinstance(data, dict) else None
    if not isinstance(pinned, list):
        return []
    return list(dict.fromkeys(v for v in pinned if _is_id(v)))


def save_pins(path: Path, pinned: list[object]) -> list[int]:
    """Replace the pinned list (keeps order, drops repeats); returns what was saved."""
    if not all(_is_id(v) for v in pinned):
        raise ValueError("Tag ids must be positive integers")
    ids: list[int] = list(dict.fromkeys(pinned))  # type: ignore[arg-type]
    if len(ids) > MAX_PINS:
        raise ValueError(f"At most {MAX_PINS} pinned tags")
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps({"pinned": ids}), encoding="utf-8")
    os.replace(temp, path)
    return ids
