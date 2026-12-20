"""Token-usage accumulator shared across LLM calls within a single turn."""

from __future__ import annotations

import logging
from typing import Any

from deeptutor.services.llm.usage_frame import token_counts

logger = logging.getLogger(__name__)


class UsageTracker:
    """Accumulate prompt/completion tokens across many streaming LLM calls.

    Two ingestion paths:

    * :meth:`add_from_response` — read OpenAI ``CompletionUsage`` (or the
      streaming ``usage`` chunk) when the provider returns it.
    * :meth:`add_estimated` — fall back to a coarse ``chars / 3.5`` estimate
      for providers that don't emit ``usage`` (used by chat's answer-now path).

    Construct with ``model=<name>`` so :meth:`summary` can resolve a
    ``total_cost_usd`` via the pricing table in ``deeptutor.logging.stats``.

    Every recorded call also lands in :attr:`records` with its
    attribution labels (``agent_name`` / ``stage`` / ``model``), so
    :meth:`summary` emits a per-stage ``breakdown`` next to the legacy
    turn-level totals. Labels are optional and default to empty; unlabeled
    calls group together, so callers that pass no labels keep exactly the
    old summary shape plus one extra key.
    """

    def __init__(self, *, model: str | None = None) -> None:
        self.prompt_tokens: int = 0
        self.completion_tokens: int = 0
        self.total_tokens: int = 0
        self.calls: int = 0
        self.model: str | None = model
        #  per-call attribution records feeding summary()["breakdown"]
        self.records: list[dict[str, Any]] = []

    def _record_call(
        self,
        *,
        prompt_tokens: int,
        completion_tokens: int,
        total_tokens: int,
        agent_name: str = "",
        stage: str = "",
        model: str | None = None,
        estimated: bool = False,
    ) -> None:
        self.records.append(
            {
                "agent_name": agent_name,
                "stage": stage,
                "model": model or self.model or "",
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": total_tokens,
                "estimated": estimated,
            }
        )

    def add_from_response(
        self,
        response_or_usage: Any,
        *,
        agent_name: str = "",
        stage: str = "",
        model: str | None = None,
    ) -> None:
        counts = token_counts(getattr(response_or_usage, "usage", None) or response_or_usage)
        if not counts:
            return
        if model and not self.model:
            self.model = model
        self.prompt_tokens += counts["prompt_tokens"]
        self.completion_tokens += counts["completion_tokens"]
        self.total_tokens += counts["total_tokens"]
        self.calls += 1
        self._record_call(
            prompt_tokens=counts["prompt_tokens"],
            completion_tokens=counts["completion_tokens"],
            total_tokens=counts["total_tokens"],
            agent_name=agent_name,
            stage=stage,
            model=model,
            estimated=False,
        )

    def add_estimated(
        self,
        *,
        input_chars: int,
        output_chars: int,
        agent_name: str = "",
        stage: str = "",
        model: str | None = None,
    ) -> None:
        est_input = int(input_chars / 3.5)
        est_output = int(output_chars / 3.5)
        if model and not self.model:
            self.model = model
        self.prompt_tokens += est_input
        self.completion_tokens += est_output
        self.total_tokens += est_input + est_output
        self.calls += 1
        self._record_call(
            prompt_tokens=est_input,
            completion_tokens=est_output,
            total_tokens=est_input + est_output,
            agent_name=agent_name,
            stage=stage,
            model=model,
            estimated=True,
        )

    def add_usage(
        self,
        *,
        agent_name: str = "",
        stage: str = "",
        model: str = "",
        system_prompt: str = "",
        user_prompt: str = "",
        response_text: str = "",
    ) -> None:
        """Adapter for :class:`~deeptutor.agents.base_agent.BaseAgent`.

        ``BaseAgent._track_tokens`` looks for an external tracker exposing
        ``add_usage(...)``; this method lets a :class:`UsageTracker` be
        passed as the ``token_tracker`` constructor argument so a
        capability pipeline can aggregate cost across all of its
        BaseAgent-derived sub-agents in one place.

        We fall back to a character-based estimate because BaseAgent
        only hands us the prompt/response text (the raw provider usage
        object is not available at that layer). The
        ``agent_name`` / ``stage`` labels are preserved on the per-call
        record so the summary's ``breakdown`` can attribute sub-agent cost.
        """
        if model and not self.model:
            self.model = model
        input_chars = len(system_prompt or "") + len(user_prompt or "")
        output_chars = len(response_text or "")
        if input_chars or output_chars:
            self.add_estimated(
                input_chars=input_chars,
                output_chars=output_chars,
                agent_name=agent_name,
                stage=stage,
                model=model or None,
            )

    def breakdown(self) -> list[dict[str, Any]]:
        """Aggregate :attr:`records` by (agent_name, stage, model).

        Rows are sorted by (stage, agent_name, model) so the
        output is stable across runs. Per-row ``total_cost_usd`` uses that
        row's model, so mixed-model turns (fast/deep tiers) price each
        slice correctly instead of billing every call at the tracker's
        headline model.
        """
        groups: dict[tuple[str, str, str], dict[str, Any]] = {}
        for record in self.records:
            key = (record["agent_name"], record["stage"], record["model"])
            entry = groups.setdefault(
                key,
                {
                    "agent_name": record["agent_name"],
                    "stage": record["stage"],
                    "model": record["model"],
                    "calls": 0,
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "total_tokens": 0,
                    "estimated_calls": 0,
                },
            )
            entry["calls"] += 1
            entry["prompt_tokens"] += record["prompt_tokens"]
            entry["completion_tokens"] += record["completion_tokens"]
            entry["total_tokens"] += record["total_tokens"]
            if record["estimated"]:
                entry["estimated_calls"] += 1
        rows: list[dict[str, Any]] = []
        for key in sorted(groups):
            entry = dict(groups[key])
            entry["total_cost_usd"] = self._row_cost_usd(entry)
            rows.append(entry)
        return rows

    @staticmethod
    def _row_cost_usd(entry: dict[str, Any]) -> float:
        model = str(entry.get("model") or "")
        if not model:
            return 0.0
        # Local import keeps this module import-light at module load.
        from deeptutor.logging.stats.llm_stats import get_pricing

        try:
            pricing = get_pricing(model)
        except Exception:
            return 0.0
        return (entry["prompt_tokens"] / 1000.0) * pricing.get("input", 0.0) + (
            entry["completion_tokens"] / 1000.0
        ) * pricing.get("output", 0.0)

    def summary(self) -> dict[str, Any] | None:
        if self.calls == 0:
            return None
        cost_usd = 0.0
        if self.model:
            # Local import keeps ``core.agentic`` import-light at module load.
            from deeptutor.logging.stats.llm_stats import get_pricing

            pricing = get_pricing(self.model)
            cost_usd = (self.prompt_tokens / 1000.0) * pricing.get("input", 0.0) + (
                self.completion_tokens / 1000.0
            ) * pricing.get("output", 0.0)
        return {
            "total_cost_usd": cost_usd,
            "total_tokens": self.total_tokens,
            "total_calls": self.calls,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            #  per-stage attribution rows (empty labels group together)
            "breakdown": self.breakdown(),
        }


def message_content_chars(message: dict[str, Any]) -> int:
    """Best-effort character count of one chat message, for usage estimates."""
    content = message.get("content")
    if isinstance(content, str):
        return len(content)
    if isinstance(content, list):
        total = 0
        for part in content:
            if isinstance(part, dict):
                total += len(str(part.get("text") or ""))
            elif isinstance(part, str):
                total += len(part)
        return total
    if content is None:
        return 0
    return len(str(content))


def record_streamed_usage(
    tracker: UsageTracker | None,
    usage_frame: Any,
    *,
    input_chars: int = 0,
    output_chars: int = 0,
    agent_name: str = "",
    stage: str = "",
    model: str | None = None,
) -> None:
    """Record one completed stream's usage exactly once.

    Providers (esp. Gemini's OpenAI-compat API) may attach ``usage`` to more
    than one stream chunk — callers keep only the *latest* frame and hand it
    here after the stream ends, so ``total_calls``/tokens are never inflated
    N× for a single completion. When no frame arrived, falls back to the
    coarse char-based estimate (pass zero chars to skip the fallback).
    Accounting must never break a completed stream, so failures are
    swallowed and debug-logged.

    ``agent_name`` / ``stage`` / ``model`` are optional
    attribution labels recorded on the per-call entry so the summary
    ``breakdown`` can attribute the stream to a pipeline stage. Callers
    that pass none keep the exact pre-existing behaviour.
    """
    if tracker is None:
        return
    try:
        if usage_frame is not None:
            tracker.add_from_response(
                usage_frame, agent_name=agent_name, stage=stage, model=model
            )
        elif input_chars or output_chars:
            tracker.add_estimated(
                input_chars=input_chars,
                output_chars=output_chars,
                agent_name=agent_name,
                stage=stage,
                model=model,
            )
    except Exception:
        logger.debug("stream usage recording failed", exc_info=True)
