"""Isolated ``python -m`` worker process for SymPy / ANTLR formula verification.

All ``latex2sympy`` and ``sympy`` evaluation happens strictly inside this child
process so the main API / turn runtime process never executes ``eval`` or blocks
its event loop on pathological symbolic simplification.
"""

from __future__ import annotations

import json
import sys
from typing import Any


def _handle_request(req: dict[str, Any]) -> dict[str, Any]:
    from .checker import verify_relation_claim
    from .models import RelationClaim, UndecidableReason

    precheck_raw = req.get("precheck_undecidable")
    precheck: UndecidableReason | None = None
    if precheck_raw:
        try:
            precheck = UndecidableReason(str(precheck_raw))
        except ValueError:
            precheck = UndecidableReason.PARSE_FAILED

    claim = RelationClaim(
        relation_index=int(req.get("relation_index") or 0),
        lhs_tex=str(req.get("lhs_tex") or ""),
        op=str(req.get("op") or "="),
        rhs_tex=str(req.get("rhs_tex") or ""),
        raw_tex=str(req.get("raw_tex") or ""),
        has_condition_context=bool(req.get("has_condition_context")),
        is_continuation=bool(req.get("is_continuation")),
        precheck_undecidable=precheck,
    )
    formula_key = str(req.get("formula_key") or "")
    item = verify_relation_claim(formula_key, claim)
    return {
        "id": req.get("id"),
        "ok": True,
        "item": item.to_dict(),
    }


def main() -> int:
    # Redirect stray library prints / ANTLR diagnostics to stderr so stdout
    # carries strictly newline-delimited JSON protocol frames.
    proto_out = sys.stdout
    sys.stdout = sys.stderr

    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        req_id: Any = None
        try:
            req = json.loads(line)
            if not isinstance(req, dict):
                raise ValueError("Request must be a JSON object")
            if req.get("cmd") == "shutdown":
                return 0
            req_id = req.get("id")
            response = _handle_request(req)
        except BaseException as exc:  # noqa: BLE001 - process protocol boundary
            response = {
                "id": req_id,
                "ok": False,
                "error": f"{type(exc).__name__}: {exc}",
            }
        proto_out.write(json.dumps(response, ensure_ascii=False) + "\n")
        proto_out.flush()
    return 0


if __name__ == "__main__":  # pragma: no cover - exercised via subprocess pool
    raise SystemExit(main())
