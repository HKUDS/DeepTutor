"""Mastery agent tools for Git-semantics learning timeline & knowledge construction."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from deeptutor.core.tool_protocol import BaseTool, ToolDefinition, ToolParameter, ToolResult
from deeptutor.learning.construct.diagnosis import DiagnosisWriteBarrierError
from deeptutor.learning.construct.model_promotion import ModelPromotionError
from deeptutor.learning.construct.schemas import (
    DerivedConclusion,
    HypothesisClass,
    HypothesisEntry,
    KnowledgeGapCard,
    ReusableModelCard,
    TargetedVariantSpec,
)
from deeptutor.learning.construct.service import KnowledgeConstructService
from deeptutor.learning.construct.variant_contract import (
    VariantContractError,
    validate_targeted_variant,
)


def _ok_json(payload: dict[str, Any]) -> ToolResult:
    return ToolResult(success=True, content=json.dumps(payload, ensure_ascii=False, indent=2))


def _err(message: str) -> ToolResult:
    return ToolResult(success=False, content=message, error=message)


class MasteryDiagnoseGapTool(BaseTool):
    """Record a differential-diagnosis gap update behind dual write gates."""

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="mastery_diagnose_gap",
            description=(
                "Record or update a learner knowledge gap using differential diagnosis. "
                "Enforces the stop-probe gate and supported-write gate so surface complaints "
                "cannot be prematurely written as supported diagnoses."
            ),
            parameters=[
                ToolParameter("gap_id", "string", "Stable gap slug identifier.", required=True),
                ToolParameter("subject", "string", "Lowercase subject slug.", required=True),
                ToolParameter(
                    "knowledge_id",
                    "string",
                    "Canonical '<subject>/<topic>/<kp>' ID.",
                    required=True,
                ),
                ToolParameter(
                    "situation_fingerprint",
                    "string",
                    "Semantic pattern fingerprint.",
                    required=True,
                ),
                ToolParameter(
                    "observable_problem", "string", "Observable error or difficulty.", required=True
                ),
                ToolParameter(
                    "hypotheses",
                    "array",
                    "Competing hypothesis objects with hypothesis_class, status, discriminating_evidence.",
                    required=False,
                ),
                ToolParameter(
                    "probe_count",
                    "integer",
                    "Number of discriminating probes asked.",
                    required=False,
                ),
                ToolParameter(
                    "shared_intervention",
                    "boolean",
                    "Whether remaining classes share the next teaching action.",
                    required=False,
                ),
                ToolParameter(
                    "write_class",
                    "string",
                    "Requested write class.",
                    required=False,
                    enum=["surface-signal", "suspected-blocker", "supported-diagnosis"],
                ),
                ToolParameter(
                    "user_utterance",
                    "string",
                    "Optional latest user message for one-turn write overrides.",
                    required=False,
                ),
            ],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        try:
            hyps = [
                HypothesisEntry.model_validate(item) for item in (kwargs.get("hypotheses") or [])
            ]
            gap = KnowledgeGapCard(
                gap_id=str(kwargs["gap_id"]),
                subject=str(kwargs["subject"]),
                knowledge_id=str(kwargs["knowledge_id"]),
                situation_fingerprint=str(kwargs["situation_fingerprint"]),
                observable_problem=str(kwargs["observable_problem"]),
                hypotheses=hyps,
                write_class=str(kwargs.get("write_class") or "surface-signal"),
            )
            svc = KnowledgeConstructService()
            saved, receipt = await asyncio.to_thread(
                svc.record_diagnosis_gap,
                gap,
                probe_count=int(kwargs.get("probe_count") or 0),
                shared_intervention=bool(kwargs.get("shared_intervention", False)),
                user_utterance=str(kwargs.get("user_utterance") or ""),
            )
            return _ok_json({"gap": saved.model_dump(), "receipt": receipt.model_dump()})
        except (DiagnosisWriteBarrierError, ValueError) as exc:
            return _err(str(exc))


class MasteryPromoteModelTool(BaseTool):
    """Create or promote a transferable ReusableModelCard after evidence checks."""

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="mastery_promote_model",
            description=(
                "Save a draft ReusableModelCard or promote it to 'active' when >=2 distinct "
                "observations (or an authoritative/teacher source) support it with no blocking conflicts."
            ),
            parameters=[
                ToolParameter("model_id", "string", "Stable model identifier.", required=True),
                ToolParameter("title", "string", "Display title.", required=True),
                ToolParameter("subject", "string", "Lowercase subject slug.", required=True),
                ToolParameter(
                    "knowledge_id",
                    "string",
                    "Canonical '<subject>/<topic>/<kp>' ID.",
                    required=True,
                ),
                ToolParameter(
                    "one_sentence", "string", "One-sentence summary of the model.", required=True
                ),
                ToolParameter(
                    "recognition_cues", "array", "List of recognition cues.", required=False
                ),
                ToolParameter(
                    "answer_structure", "array", "Shortest reliable decision steps.", required=False
                ),
                ToolParameter(
                    "limits_and_non_examples",
                    "array",
                    "Boundary limits or non-examples.",
                    required=False,
                ),
                ToolParameter("common_traps", "array", "Common pitfalls.", required=False),
                ToolParameter(
                    "derived_conclusions",
                    "array",
                    "Optional derived conclusions with conditions.",
                    required=False,
                ),
                ToolParameter(
                    "promotion_evidence_ids",
                    "array",
                    "Distinct event/review IDs supporting promotion.",
                    required=False,
                ),
                ToolParameter(
                    "synthesis_source",
                    "string",
                    "learner | teacher | source | agent-hypothesis.",
                    required=False,
                ),
                ToolParameter(
                    "promote", "boolean", "Attempt promotion to active status.", required=False
                ),
            ],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        try:
            conclusions = [
                DerivedConclusion.model_validate(item)
                for item in (kwargs.get("derived_conclusions") or [])
            ]
            card = ReusableModelCard(
                model_id=str(kwargs["model_id"]),
                title=str(kwargs["title"]),
                subject=str(kwargs["subject"]),
                knowledge_id=str(kwargs["knowledge_id"]),
                one_sentence=str(kwargs["one_sentence"]),
                recognition_cues=list(kwargs.get("recognition_cues") or []),
                answer_structure=list(kwargs.get("answer_structure") or []),
                limits_and_non_examples=list(kwargs.get("limits_and_non_examples") or []),
                common_traps=list(kwargs.get("common_traps") or []),
                derived_conclusions=conclusions,
                promotion_evidence_ids=list(kwargs.get("promotion_evidence_ids") or []),
                synthesis_source=str(kwargs.get("synthesis_source") or "agent-hypothesis"),
            )
            svc = KnowledgeConstructService()
            saved, receipt = await asyncio.to_thread(
                svc.save_model_card,
                card,
                promote=bool(kwargs.get("promote", False)),
            )
            return _ok_json({"model": saved.model_dump(), "receipt": receipt.model_dump()})
        except (ModelPromotionError, ValueError) as exc:
            return _err(str(exc))


class MasteryTargetedVariantTool(BaseTool):
    """Validate a single-measurement-point variant question with mandatory attribution."""

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="mastery_targeted_variant",
            description=(
                "Validate a targeted single-measurement-point variant question tied to a specific "
                "knowledge gap or competing hypothesis pair, requiring an explicit why_this_question contract."
            ),
            parameters=[
                ToolParameter("target_kp_id", "string", "Canonical KP ID.", required=True),
                ToolParameter(
                    "original_problem", "string", "Original problem text.", required=True
                ),
                ToolParameter(
                    "variant_question", "string", "Fresh variant question.", required=True
                ),
                ToolParameter(
                    "measured_step",
                    "string",
                    "Single step isolated by this variant.",
                    required=True,
                ),
                ToolParameter(
                    "why_this_question",
                    "string",
                    "Explicit attribution explaining why this item was chosen.",
                    required=True,
                ),
                ToolParameter("target_gap_id", "string", "Optional gap ID.", required=False),
                ToolParameter(
                    "discriminating_pair",
                    "array",
                    "Optional pair of hypothesis classes.",
                    required=False,
                ),
                ToolParameter(
                    "held_constant_dimensions", "array", "Dimensions held constant.", required=False
                ),
            ],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        try:
            pair = [
                HypothesisClass(str(item)) for item in (kwargs.get("discriminating_pair") or [])
            ]
            spec = TargetedVariantSpec(
                target_kp_id=str(kwargs["target_kp_id"]),
                target_gap_id=str(kwargs.get("target_gap_id") or ""),
                discriminating_pair=pair,
                original_problem=str(kwargs["original_problem"]),
                variant_question=str(kwargs["variant_question"]),
                held_constant_dimensions=list(kwargs.get("held_constant_dimensions") or []),
                measured_step=str(kwargs["measured_step"]),
                why_this_question=str(kwargs["why_this_question"]),
            )
            validated = validate_targeted_variant(spec)
            return _ok_json({"valid": True, "variant": validated.model_dump()})
        except (VariantContractError, ValueError) as exc:
            return _err(str(exc))


class MasteryReconcileExternalTool(BaseTool):
    """Reconcile external teacher/class feedback without falsely claiming mastery."""

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="mastery_reconcile_external",
            description=(
                "Reconcile external teacher, class, or peer resolution on an existing knowledge gap. "
                "Marks resolution='resolved', halts redundant AI re-teaching, and keeps mastery honest."
            ),
            parameters=[
                ToolParameter("gap_id", "string", "Existing gap identifier.", required=True),
                ToolParameter(
                    "channel",
                    "string",
                    "External channel (e.g. teacher, class, peer).",
                    required=True,
                ),
                ToolParameter(
                    "resolution_summary",
                    "string",
                    "What the external source clarified.",
                    required=True,
                ),
                ToolParameter(
                    "evidence_id", "string", "Evidence reference identifier.", required=True
                ),
                ToolParameter(
                    "user_utterance",
                    "string",
                    "Optional learner instruction such as 'no review'.",
                    required=False,
                ),
            ],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        try:
            svc = KnowledgeConstructService()
            updated, receipt = await asyncio.to_thread(
                svc.reconcile_external_feedback,
                str(kwargs["gap_id"]),
                channel=str(kwargs["channel"]),
                resolution_summary=str(kwargs["resolution_summary"]),
                evidence_id=str(kwargs["evidence_id"]),
                user_utterance=str(kwargs.get("user_utterance") or ""),
            )
            return _ok_json({"gap": updated.model_dump(), "receipt": receipt.model_dump()})
        except (KeyError, ValueError) as exc:
            return _err(str(exc))


class MasteryTimelineTool(BaseTool):
    """Inspect learning timeline commits, diffs, blame, retention R(t), or revert a commit."""

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="mastery_timeline",
            description=(
                "Query the native versioned learning timeline: inspect log, view unified diff, "
                "trace line provenance (blame), compute timeline-driven retention R(t)=exp(-t/S), "
                "or non-destructively revert a mistaken commit."
            ),
            parameters=[
                ToolParameter(
                    "action",
                    "string",
                    "Operation to perform.",
                    required=True,
                    enum=["log", "diff", "blame", "retention", "revert"],
                ),
                ToolParameter(
                    "subject", "string", "Optional subject filter for log.", required=False
                ),
                ToolParameter("kp_id", "string", "Optional knowledge point ID.", required=False),
                ToolParameter(
                    "commit_id", "string", "Target commit ID for diff/revert.", required=False
                ),
                ToolParameter("from_commit", "string", "Base commit ID for diff.", required=False),
                ToolParameter(
                    "path", "string", "Logical path for blame or log filter.", required=False
                ),
                ToolParameter(
                    "reason", "string", "Reason when reverting a commit.", required=False
                ),
                ToolParameter("limit", "integer", "Max commits for log.", required=False),
            ],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        action = str(kwargs.get("action") or "").strip()
        svc = KnowledgeConstructService()
        try:
            if action == "log":
                commits = await asyncio.to_thread(
                    svc.engine.log,
                    subject=kwargs.get("subject"),
                    kp_id=kwargs.get("kp_id"),
                    path=kwargs.get("path"),
                    limit=int(kwargs.get("limit") or 20),
                )
                return _ok_json({"commits": [c.model_dump() for c in commits]})
            if action == "diff":
                commit_id = str(kwargs.get("commit_id") or "")
                if not commit_id:
                    return _err("commit_id is required for diff")
                target = await asyncio.to_thread(svc.engine.get_commit, commit_id)
                base_id = kwargs.get("from_commit") or target.parent_id
                hunks = await asyncio.to_thread(svc.engine.diff, base_id, commit_id)
                return _ok_json(
                    {
                        "from_commit": base_id,
                        "to_commit": commit_id,
                        "hunks": [h.model_dump() for h in hunks],
                    }
                )
            if action == "blame":
                logical_path = str(kwargs.get("path") or "")
                if not logical_path:
                    return _err("path is required for blame")
                lines = await asyncio.to_thread(svc.engine.blame, logical_path)
                return _ok_json(
                    {"path": logical_path, "lines": [line.model_dump() for line in lines]}
                )
            if action == "retention":
                kp_id = str(kwargs.get("kp_id") or "")
                if not kp_id:
                    return _err("kp_id is required for retention")
                snap = await asyncio.to_thread(svc.retention_for_kp, kp_id)
                return _ok_json({"retention": snap.model_dump()})
            if action == "revert":
                commit_id = str(kwargs.get("commit_id") or "")
                if not commit_id:
                    return _err("commit_id is required for revert")
                reverted = await asyncio.to_thread(
                    svc.revert_commit, commit_id, reason=str(kwargs.get("reason") or "")
                )
                return _ok_json({"reverted": reverted.model_dump() if reverted else None})
            return _err(f"Unsupported timeline action: {action!r}")
        except Exception as exc:
            return _err(str(exc))


__all__ = [
    "MasteryDiagnoseGapTool",
    "MasteryPromoteModelTool",
    "MasteryReconcileExternalTool",
    "MasteryTargetedVariantTool",
    "MasteryTimelineTool",
]
