"""Configuration for the SAG2 embedding-free Search-Judge-Expand pipeline."""

from __future__ import annotations

from dataclasses import dataclass
import os

PROVIDER = "sag2"
DEFAULT_MODE = "hybrid"
SUPPORTED_MODES: tuple[str, ...] = ("hybrid", "lexical", "multi_hop")


@dataclass(frozen=True)
class SAG2Config:
    """Runtime parameters for SAG2 retrieval and optional query-time judge."""

    mode: str = DEFAULT_MODE
    initial_top_k: int = 12
    final_top_k: int = 6
    max_hops: int = 2
    max_bridge_terms: int = 4
    passage_chars: int = 900
    passage_overlap: int = 120
    decision_endpoint: str = ""
    decision_model: str = ""
    decision_api_key: str = ""
    decision_timeout_seconds: float = 12.0

    @classmethod
    def from_env(cls, *, mode: str | None = None) -> SAG2Config:
        chosen = (mode or os.environ.get("DEEPTUTOR_SAG2_MODE") or DEFAULT_MODE).strip().lower()
        if chosen not in SUPPORTED_MODES:
            chosen = DEFAULT_MODE
        return cls(
            mode=chosen,
            decision_endpoint=os.environ.get("DECISION_ENDPOINT", "").strip(),
            decision_model=os.environ.get("DECISION_MODEL", "").strip(),
            decision_api_key=os.environ.get("DECISION_API_KEY", "").strip(),
        )
