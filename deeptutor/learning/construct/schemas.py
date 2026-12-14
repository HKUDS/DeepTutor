"""Canonical Pydantic schemas and standard Markdown renderers for knowledge construction."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
import yaml

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9/_-]{1,120}$")


def _utc_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _render_frontmatter(meta: dict[str, object]) -> str:
    dumped = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True).strip()
    return f"---\n{dumped}\n---\n"


class HypothesisClass(str, Enum):
    """The 8 layered diagnostic hypothesis classes from GitLearnOS differential diagnosis."""

    CONCEPT_UNESTABLISHED = "concept-unestablished"
    PREREQUISITE_MISSING = "prerequisite-missing"
    PROCEDURE_UNAVAILABLE = "procedure-unavailable"
    CALCULATION_ERROR = "calculation-error"
    LANGUAGE_MISREAD = "language-misread"
    INCIDENTAL = "incidental"
    TRANSFER_FAILURE = "transfer-failure"
    MASTERY_OVERESTIMATED = "mastery-overestimated"


class HypothesisEntry(BaseModel):
    model_config = ConfigDict(extra="ignore")

    hypothesis_class: HypothesisClass
    status: Literal["active", "supported", "ruled_out", "falsified"] = "active"
    changes_intervention: bool = True
    discriminating_evidence: str = ""
    evidence_ref: str = ""


class FalsificationEntry(BaseModel):
    model_config = ConfigDict(extra="ignore")

    recorded_at: str = Field(default_factory=_utc_iso)
    hypothesis_class: HypothesisClass
    contradicting_evidence: str
    evidence_ref: str = ""
    result: Literal["falsified", "revised"] = "falsified"


class KnowledgePointCard(BaseModel):
    """Cross-session stable semantic anchor ``<subject>/<topic>/<knowledge-point>``."""

    model_config = ConfigDict(extra="ignore")

    knowledge_id: str
    title: str
    subject: str
    topic: str
    status: Literal["active", "superseded", "archived"] = "active"
    definition: str = ""
    included: list[str] = Field(default_factory=list)
    excluded: list[str] = Field(default_factory=list)
    prerequisite_ids: list[str] = Field(default_factory=list)
    related_ids: list[str] = Field(default_factory=list)
    source_ids: list[str] = Field(default_factory=list)
    created_at: str = Field(default_factory=_utc_iso)
    updated_at: str = Field(default_factory=_utc_iso)

    @field_validator("knowledge_id")
    @classmethod
    def _validate_id(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if cleaned.count("/") < 2 or not _SLUG_RE.match(cleaned):
            raise ValueError(
                "knowledge_id must follow '<subject>/<topic>/<knowledge-point>' lowercase slug format"
            )
        return cleaned

    @property
    def canonical_path(self) -> str:
        parts = self.knowledge_id.split("/")
        return f"subjects/{parts[0]}/knowledge/{'/'.join(parts[1:])}.md"

    def to_markdown(self) -> str:
        fm = _render_frontmatter(
            {
                "id": self.knowledge_id,
                "kind": "knowledge-point",
                "title": self.title,
                "subject": self.subject,
                "topic": self.topic,
                "status": self.status,
                "prerequisites": self.prerequisite_ids,
                "source_ids": self.source_ids,
                "updated_at": self.updated_at,
            }
        )
        prereq_links = [
            f"- [{pid}](../../../{pid.split('/')[0]}/knowledge/{'/'.join(pid.split('/')[1:])}.md)"
            for pid in self.prerequisite_ids
        ] or ["- _(none)_"]
        return (
            f"{fm}\n# {self.title}\n\n"
            f"- Knowledge ID: `{self.knowledge_id}`\n"
            f"- Status: `{self.status}`\n\n"
            f"## Definition\n\n{self.definition or '_TBD_'}\n\n"
            f"## Scope & Prerequisites\n\n"
            f"- Included: {', '.join(self.included) or '-'}\n"
            f"- Excluded: {', '.join(self.excluded) or '-'}\n\n" + "\n".join(prereq_links) + "\n"
        )


class KnowledgeGapCard(BaseModel):
    """Situation-fingerprinted cognitive blocker with competing hypotheses & falsification log."""

    model_config = ConfigDict(extra="ignore")

    gap_id: str
    subject: str
    knowledge_id: str
    situation_fingerprint: str
    recognition_cues: list[str] = Field(default_factory=list)
    observable_problem: str
    learner_judgment: str = ""
    resolution: Literal["open", "resolved", "needs-check"] = "open"
    mastery: Literal["unknown", "learning", "demonstrated"] = "unknown"
    diagnosis_status: Literal[
        "unknown", "learner-reported", "agent-hypothesis", "source-supported"
    ] = "unknown"
    write_class: Literal["surface-signal", "suspected-blocker", "supported-diagnosis"] = (
        "surface-signal"
    )
    likely_blocker: str = ""
    hypotheses: list[HypothesisEntry] = Field(default_factory=list)
    falsification_log: list[FalsificationEntry] = Field(default_factory=list)
    stop_probe_gate: Literal["held", "passed"] = "held"
    supported_write_gate: Literal["held", "passed"] = "held"
    barrier_reason: str = ""
    evidence_ids: list[str] = Field(default_factory=list)
    linked_model_id: str = ""
    next_action: str = ""
    external_resolution_summary: str = ""
    created_at: str = Field(default_factory=_utc_iso)
    updated_at: str = Field(default_factory=_utc_iso)

    @property
    def canonical_path(self) -> str:
        slug = re.sub(r"[^a-z0-9_-]+", "-", self.gap_id.lower()).strip("-") or "gap"
        return f"subjects/{self.subject}/knowledge-gaps/{slug}.md"

    def to_markdown(self) -> str:
        fm = _render_frontmatter(
            {
                "id": self.gap_id,
                "kind": "knowledge-gap",
                "subject": self.subject,
                "knowledge_id": self.knowledge_id,
                "situation_fingerprint": self.situation_fingerprint,
                "resolution": self.resolution,
                "mastery": self.mastery,
                "diagnosis_status": self.diagnosis_status,
                "write_class": self.write_class,
                "stop_probe_gate": self.stop_probe_gate,
                "supported_write_gate": self.supported_write_gate,
                "evidence_ids": self.evidence_ids,
                "updated_at": self.updated_at,
            }
        )
        hyp_rows = [
            f"| `{h.hypothesis_class.value}` | `{h.status}` | {h.discriminating_evidence or '-'} |"
            for h in self.hypotheses
        ] or ["| _none_ | - | - |"]
        fals_rows = [
            f"| {f.recorded_at} | `{f.hypothesis_class.value}` | {f.contradicting_evidence} | `{f.result}` |"
            for f in self.falsification_log
        ] or ["| - | - | - | - |"]
        return (
            f"{fm}\n# Knowledge Gap: {self.gap_id}\n\n"
            f"- Situation fingerprint: `{self.situation_fingerprint}`\n"
            f"- Observable problem: {self.observable_problem}\n"
            f"- Likely blocker: {self.likely_blocker or '_undetermined_'}\n"
            f"- Resolution: `{self.resolution}` | Mastery: `{self.mastery}`\n"
            f"- Gates: stop-probe=`{self.stop_probe_gate}`, supported-write=`{self.supported_write_gate}`\n"
            + (f"- Barrier reason: {self.barrier_reason}\n" if self.barrier_reason else "")
            + "\n## Competing Hypotheses\n\n"
            "| Class | Status | Discriminating Evidence |\n"
            "| --- | --- | --- |\n" + "\n".join(hyp_rows) + "\n\n## Falsification Log\n\n"
            "| Recorded At | Hypothesis | Contradicting Evidence | Result |\n"
            "| --- | --- | --- | --- |\n"
            + "\n".join(fals_rows)
            + f"\n\n## Next Action\n\n- {self.next_action or 'Run discriminating probe or transfer check.'}\n"
        )


class DerivedConclusion(BaseModel):
    model_config = ConfigDict(extra="ignore")

    conclusion: str
    conditions_or_limits: str
    evidence_ref: str = ""


class ReusableModelCard(BaseModel):
    """Transferable problem-solving model promoted only from sufficient independent evidence."""

    model_config = ConfigDict(extra="ignore")

    model_id: str
    title: str
    subject: str
    knowledge_id: str
    version: int = 1
    status: Literal["draft", "active", "archived"] = "draft"
    one_sentence: str
    recognition_cues: list[str] = Field(default_factory=list)
    answer_structure: list[str] = Field(default_factory=list)
    derived_conclusions: list[DerivedConclusion] = Field(default_factory=list)
    limits_and_non_examples: list[str] = Field(default_factory=list)
    common_traps: list[str] = Field(default_factory=list)
    next_time_reaction: str = ""
    promotion_evidence_ids: list[str] = Field(default_factory=list)
    synthesis_source: Literal["learner", "teacher", "source", "agent-hypothesis"] = (
        "agent-hypothesis"
    )
    conflicts: list[str] = Field(default_factory=list)
    linked_gap_ids: list[str] = Field(default_factory=list)
    created_at: str = Field(default_factory=_utc_iso)
    updated_at: str = Field(default_factory=_utc_iso)

    @property
    def canonical_path(self) -> str:
        slug = re.sub(r"[^a-z0-9_-]+", "-", self.model_id.lower()).strip("-") or "model"
        return f"subjects/{self.subject}/models/{slug}.md"

    def to_markdown(self) -> str:
        fm = _render_frontmatter(
            {
                "id": self.model_id,
                "kind": "reusable-model",
                "title": self.title,
                "subject": self.subject,
                "knowledge_id": self.knowledge_id,
                "version": self.version,
                "status": self.status,
                "synthesis_source": self.synthesis_source,
                "promotion_evidence_ids": self.promotion_evidence_ids,
                "conflicts": self.conflicts,
                "updated_at": self.updated_at,
            }
        )
        cues = "\n".join(f"- {c}" for c in self.recognition_cues) or "- _TBD_"
        steps = (
            "\n".join(f"{i}. {s}" for i, s in enumerate(self.answer_structure, start=1))
            or "1. _TBD_"
        )
        limits = "\n".join(f"- {x}" for x in self.limits_and_non_examples) or "- _TBD_"
        traps = "\n".join(f"- {x}" for x in self.common_traps) or "- _None recorded_"
        concl_rows = [
            f"| {c.conclusion} | {c.conditions_or_limits} | {c.evidence_ref or '-'} |"
            for c in self.derived_conclusions
        ] or ["| - | - | - |"]
        return (
            f"{fm}\n# {self.title}\n\n"
            f"> {self.one_sentence}\n\n"
            f"## Recognition Cues\n\n{cues}\n\n"
            f"## Shortest Reliable Answer Structure\n\n{steps}\n\n"
            "## Derived Conclusions\n\n"
            "| Conclusion | Conditions / Limits | Evidence |\n"
            "| --- | --- | --- |\n"
            + "\n".join(concl_rows)
            + f"\n\n## Limits & Non-Examples\n\n{limits}\n\n"
            f"## Common Traps\n\n{traps}\n\n"
            f"## Next-Time Reaction\n\n```text\n{self.next_time_reaction or 'When I see ..., I will ...'}\n```\n"
        )


class SourceRegistrationCard(BaseModel):
    """Lightweight provenance record in the timeline pointing to an external raw handout."""

    model_config = ConfigDict(extra="ignore")

    source_id: str
    subject: str
    title: str
    locator: str
    sha256: str
    kb_name: str = ""
    enriched_markdown_path: str = ""
    knowledge_ids: list[str] = Field(default_factory=list)
    created_at: str = Field(default_factory=_utc_iso)

    @property
    def canonical_path(self) -> str:
        slug = (
            re.sub(r"[^a-z0-9_-]+", "-", self.source_id.split("/")[-1].lower()).strip("-")
            or "source"
        )
        return f"subjects/{self.subject}/sources/{slug}.md"

    def to_markdown(self) -> str:
        fm = _render_frontmatter(
            {
                "id": self.source_id,
                "kind": "source-record",
                "subject": self.subject,
                "title": self.title,
                "locator": self.locator,
                "sha256": self.sha256,
                "kb_name": self.kb_name,
                "enriched_markdown_path": self.enriched_markdown_path,
                "knowledge_ids": self.knowledge_ids,
                "created_at": self.created_at,
            }
        )
        return (
            f"{fm}\n# Source: {self.title}\n\n"
            f"- Source ID: `{self.source_id}`\n"
            f"- Locator: `{self.locator}`\n"
            f"- SHA-256: `{self.sha256}`\n"
            f"- Indexed KB: `{self.kb_name or '-'}`\n"
            + (
                f"- Formula/OCR Companion: `{self.enriched_markdown_path}`\n"
                if self.enriched_markdown_path
                else ""
            )
        )


class TeacherHandoffCard(BaseModel):
    """Compact external question pack for asking a school/tutoring teacher."""

    model_config = ConfigDict(extra="ignore")

    handoff_id: str
    subject: str
    knowledge_id: str
    gap_id: str
    problem_locator: str
    learner_attempt: str
    exact_blocker: str
    requested_feedback: str
    status: Literal["open", "awaiting-feedback", "resolved"] = "open"
    created_at: str = Field(default_factory=_utc_iso)

    @property
    def canonical_path(self) -> str:
        slug = re.sub(r"[^a-z0-9_-]+", "-", self.handoff_id.lower()).strip("-") or "handoff"
        return f"subjects/{self.subject}/handoffs/{slug}.md"

    def to_markdown(self) -> str:
        fm = _render_frontmatter(
            {
                "id": self.handoff_id,
                "kind": "teacher-handoff",
                "subject": self.subject,
                "knowledge_id": self.knowledge_id,
                "gap_id": self.gap_id,
                "status": self.status,
                "created_at": self.created_at,
            }
        )
        return (
            f"{fm}\n# External Handoff: {self.handoff_id}\n\n"
            f"- Problem locator: {self.problem_locator}\n"
            f"- Learner attempt: {self.learner_attempt}\n"
            f"- Exact blocker: {self.exact_blocker}\n"
            f"- Requested feedback: {self.requested_feedback}\n"
        )


class TargetedVariantSpec(BaseModel):
    """Single-measurement-point variant question contract with mandatory attribution."""

    model_config = ConfigDict(extra="ignore")

    target_kp_id: str
    target_gap_id: str = ""
    discriminating_pair: list[HypothesisClass] = Field(default_factory=list)
    original_problem: str
    variant_question: str
    held_constant_dimensions: list[str] = Field(default_factory=list)
    measured_step: str
    why_this_question: str
    expected_answer: str = ""


class WritebackReceipt(BaseModel):
    """Auditable receipt returned after any construct/timeline writeback operation."""

    model_config = ConfigDict(extra="ignore")

    mode: Literal["safe-auto", "preview", "manual"]
    applied: bool
    override_directive: str = "none"
    commit_id: str | None = None
    subject: str = ""
    kp_id: str = ""
    changed_files: list[str] = Field(default_factory=list)
    mastery: str = ""
    next_action: str = ""
    preview_diff: list[dict[str, object]] = Field(default_factory=list)
    undo_hint: str = ""
