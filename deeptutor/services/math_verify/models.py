"""Data models for post-turn mathematical formula verification."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import time
from typing import Any


class Verdict(str, Enum):
    """Three-valued verification conclusion for a mathematical claim."""

    VALID = "valid"
    INVALID = "invalid"
    UNDECIDABLE = "undecidable"


class UndecidableReason(str, Enum):
    """Machine-readable reason codes when a claim cannot be decided."""

    PARSE_FAILED = "parse_failed"
    UNSUPPORTED_CONSTRUCT = "unsupported_construct"
    TIMEOUT = "timeout"
    NO_PROOF_NO_COUNTEREXAMPLE = "no_proof_no_counterexample"
    MISSING_ASSUMPTIONS = "missing_assumptions"
    FREE_TEXT = "free_text"
    ROUNDED_VALUE = "rounded_value"


class VerifyStatus(str, Enum):
    """Lifecycle states of a message-level verification job."""

    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    SKIPPED = "skipped"


@dataclass(frozen=True)
class RelationClaim:
    """A single binary relation ``lhs <op> rhs`` extracted from a formula."""

    relation_index: int
    lhs_tex: str
    op: str
    rhs_tex: str
    raw_tex: str
    is_definition: bool = False
    has_condition_context: bool = False
    precheck_undecidable: UndecidableReason | None = None
    # relation_index orders the entire span, including unrelated aligned rows.
    is_continuation: bool = False


@dataclass(frozen=True)
class ExtractedFormula:
    """A formula span located in assistant markdown prose."""

    formula_key: str
    raw_tex: str
    display_mode: bool
    claims: tuple[RelationClaim, ...] = ()
    skipped_as_definition: bool = False


@dataclass
class VerifyItem:
    """Verification outcome for one binary relation inside a formula."""

    formula_key: str
    tex: str
    relation_index: int
    verdict: Verdict
    evidence: dict[str, Any] | None = None
    reason: str | None = None
    elapsed_ms: int = 0
    relation_count: int = 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "formula_key": self.formula_key,
            "tex": self.tex,
            "relation_index": self.relation_index,
            "relation_count": self.relation_count,
            "verdict": self.verdict.value
            if isinstance(self.verdict, Verdict)
            else str(self.verdict),
            "evidence": self.evidence,
            "reason": self.reason,
            "elapsed_ms": int(self.elapsed_ms),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> VerifyItem:
        raw_verdict = str(data.get("verdict") or Verdict.UNDECIDABLE.value)
        try:
            verdict = Verdict(raw_verdict)
        except ValueError:
            verdict = Verdict.UNDECIDABLE
        evidence = data.get("evidence")
        return cls(
            formula_key=str(data.get("formula_key") or ""),
            tex=str(data.get("tex") or ""),
            relation_index=int(data.get("relation_index") or 0),
            relation_count=int(data.get("relation_count") or 1),
            verdict=verdict,
            evidence=dict(evidence) if isinstance(evidence, dict) else None,
            reason=str(data["reason"]) if data.get("reason") is not None else None,
            elapsed_ms=int(data.get("elapsed_ms") or 0),
        )


def summarize_items(items: list[VerifyItem], *, unchecked: int = 0) -> dict[str, int]:
    """Count verdicts across verified items."""

    valid = sum(1 for item in items if item.verdict == Verdict.VALID)
    invalid = sum(1 for item in items if item.verdict == Verdict.INVALID)
    undecidable = sum(1 for item in items if item.verdict == Verdict.UNDECIDABLE)
    return {
        "valid": valid,
        "invalid": invalid,
        "undecidable": undecidable,
        "unchecked": max(0, int(unchecked)),
    }


@dataclass
class MathVerifyRecord:
    """Persisted payload stored under ``message.metadata["math_verify"]``."""

    status: str
    trigger: str = "auto"
    version: int = 1
    updated_at: float = field(default_factory=time.time)
    summary: dict[str, int] = field(
        default_factory=lambda: {
            "valid": 0,
            "invalid": 0,
            "undecidable": 0,
            "unchecked": 0,
        }
    )
    items: list[VerifyItem] = field(default_factory=list)
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "version": int(self.version),
            "status": str(self.status),
            "trigger": str(self.trigger),
            "updated_at": float(self.updated_at),
            "summary": dict(self.summary),
            "items": [item.to_dict() for item in self.items],
        }
        if self.error:
            payload["error"] = str(self.error)
        return payload

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MathVerifyRecord:
        raw_items = data.get("items")
        items = (
            [VerifyItem.from_dict(entry) for entry in raw_items if isinstance(entry, dict)]
            if isinstance(raw_items, list)
            else []
        )
        raw_summary = data.get("summary")
        summary = (
            {
                "valid": int(raw_summary.get("valid") or 0),
                "invalid": int(raw_summary.get("invalid") or 0),
                "undecidable": int(raw_summary.get("undecidable") or 0),
                "unchecked": int(raw_summary.get("unchecked") or 0),
            }
            if isinstance(raw_summary, dict)
            else summarize_items(items)
        )
        return cls(
            version=int(data.get("version") or 1),
            status=str(data.get("status") or VerifyStatus.PENDING.value),
            trigger=str(data.get("trigger") or "auto"),
            updated_at=float(data.get("updated_at") or 0.0),
            summary=summary,
            items=items,
            error=str(data["error"]) if data.get("error") else None,
        )
