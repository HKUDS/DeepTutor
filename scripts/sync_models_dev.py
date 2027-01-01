#!/usr/bin/env python3
"""Fetch and distill the public models.dev catalog into a deterministic bundled snapshot.

Usage:
    python scripts/sync_models_dev.py
    python scripts/sync_models_dev.py --check
"""

from __future__ import annotations

import argparse
import gzip
import json
from pathlib import Path
import sys
from typing import Any
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deeptutor.services.llm.models_dev_catalog import (  # noqa: E402
    BUNDLED_SNAPSHOT_PATH,
    DEFAULT_MODELS_DEV_URL,
    distill_models_dev_payload,
    encode_snapshot_gzip,
)


def fetch_raw_catalog(url: str, timeout: float = 30.0) -> dict[str, Any]:
    req = urllib.request.Request(url, headers={"User-Agent": "DeepTutor-CatalogSync/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = resp.read()
    data = json.loads(body.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Expected JSON object at models.dev root.")
    return data


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=DEFAULT_MODELS_DEV_URL, help="Source models.dev JSON URL.")
    parser.add_argument(
        "--output",
        type=Path,
        default=BUNDLED_SNAPSHOT_PATH,
        help="Destination .json.gz snapshot path.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify the existing bundled snapshot is readable and non-empty without network I/O.",
    )
    args = parser.parse_args(argv)

    if args.check:
        if not args.output.is_file():
            print(f"Missing snapshot: {args.output}", file=sys.stderr)
            return 1
        payload = json.loads(gzip.decompress(args.output.read_bytes()).decode("utf-8"))
        p_count = len(payload.get("p") or {})
        m_count = int(payload.get("model_count") or 0)
        if p_count == 0 or m_count == 0:
            print("Bundled models.dev snapshot is empty.", file=sys.stderr)
            return 1
        print(
            f"OK: {args.output} ({p_count} providers, {m_count} models, "
            f"date={payload.get('snapshot_date')})"
        )
        return 0

    raw = fetch_raw_catalog(args.url)
    snapshot = distill_models_dev_payload(raw)
    compressed = encode_snapshot_gzip(snapshot)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = args.output.with_suffix(".tmp")
    tmp_path.write_bytes(compressed)
    tmp_path.replace(args.output)
    print(
        f"Synced {snapshot['provider_count']} providers / {snapshot['model_count']} models "
        f"to {args.output} ({len(compressed) // 1024} KiB)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
