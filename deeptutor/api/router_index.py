"""Check the generated router index without loading the API."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

INDEX_PATH = Path(__file__).with_name("router_index.json")


def source_fingerprint() -> dict[str, dict[str, str]]:
    root = INDEX_PATH.with_name("routers")
    paths = sorted(path.relative_to(root).as_posix() for path in root.rglob("*.py"))
    # Separate digest lines so Git can merge edits to adjacent source entries.
    return {
        path: {"sha256": hashlib.sha256((root / path).read_bytes()).hexdigest()} for path in paths
    }


def main() -> None:
    try:
        recorded = json.loads(INDEX_PATH.read_text(encoding="utf-8"))["fingerprint"]
    except (KeyError, OSError, TypeError, ValueError) as exc:
        raise SystemExit(
            f"Cannot read the router index fingerprint: {exc}. "
            "Run python scripts/build_router_index.py."
        ) from exc

    if recorded != source_fingerprint():
        raise SystemExit(
            "The router index fingerprint is out of date. Run python scripts/build_router_index.py."
        )

    print("The router index fingerprint matches the router sources.")


if __name__ == "__main__":
    main()
