"""In-process LRU cache for deterministic mathematical relation checks."""

from __future__ import annotations

from collections import OrderedDict
import threading
from typing import Any

from .models import RelationClaim, Verdict, VerifyItem


class VerificationCache:
    """Thread-safe bounded LRU cache keyed by normalized relation components."""

    def __init__(self, max_entries: int = 1024) -> None:
        self._max_entries = max(16, int(max_entries))
        self._lock = threading.Lock()
        self._entries: OrderedDict[
            tuple[str, str, str, bool, bool], tuple[Verdict, dict[str, Any] | None, str | None]
        ] = OrderedDict()

    @staticmethod
    def _key_for(claim: RelationClaim) -> tuple[str, str, str, bool, bool]:
        return (
            claim.lhs_tex.strip(),
            claim.op,
            claim.rhs_tex.strip(),
            bool(claim.has_condition_context),
            claim.relation_index == 0,  # Standalone equation vs continuation step.
        )

    def get(self, formula_key: str, claim: RelationClaim) -> VerifyItem | None:
        key = self._key_for(claim)
        with self._lock:
            hit = self._entries.get(key)
            if hit is None:
                return None
            self._entries.move_to_end(key)
            verdict, evidence, reason = hit
        return VerifyItem(
            formula_key=formula_key,
            tex=claim.raw_tex,
            relation_index=claim.relation_index,
            verdict=verdict,
            evidence=dict(evidence) if isinstance(evidence, dict) else None,
            reason=reason,
            elapsed_ms=0,
        )

    def put(self, claim: RelationClaim, item: VerifyItem) -> None:
        # Never cache transient timeouts so a busy CPU spike does not poison retries.
        if item.reason == "timeout":
            return
        key = self._key_for(claim)
        evidence_copy = dict(item.evidence) if isinstance(item.evidence, dict) else None
        with self._lock:
            self._entries[key] = (item.verdict, evidence_copy, item.reason)
            self._entries.move_to_end(key)
            while len(self._entries) > self._max_entries:
                self._entries.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)
