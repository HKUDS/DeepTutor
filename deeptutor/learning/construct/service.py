"""High-level orchestration uniting knowledge construction with the native timeline engine."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Literal

from deeptutor.learning.timeline.engine import LearningTimelineEngine
from deeptutor.learning.timeline.objects import CommitTrailers, LearningCommit
from deeptutor.learning.timeline.retention import RetentionSnapshot, compute_kp_retention
from deeptutor.services.path_service import get_path_service

from .diagnosis import (
    apply_external_resolution,
    enforce_diagnosis_gates,
    falsify_hypothesis,
    promote_mastery_with_delayed_transfer,
)
from .model_promotion import promote_model_card
from .schemas import (
    HypothesisClass,
    KnowledgeGapCard,
    KnowledgePointCard,
    ReusableModelCard,
    SourceRegistrationCard,
    TeacherHandoffCard,
    WritebackReceipt,
)
from .variant_contract import detect_natural_language_override

_STATE_PREFIX = ".construct/cards/"


def _json_state_path(kind: str, card_id: str) -> str:
    safe_id = card_id.replace("/", "__").replace(" ", "_")
    return f"{_STATE_PREFIX}{kind}/{safe_id}.json"


class KnowledgeConstructService:
    """Coordinates KnowledgePoint, KnowledgeGap, ReusableModel, and Timeline commits."""

    def __init__(
        self,
        *,
        db_path: Path | None = None,
        projection_root: Path | None = None,
        default_mode: Literal["safe-auto", "preview", "manual"] = "safe-auto",
    ) -> None:
        if db_path is None:
            path_svc = get_path_service()
            db_path = path_svc.user_data_dir / ".runtime" / "learning_timeline.sqlite3"
            if projection_root is None:
                projection_root = path_svc.workspace_root / "learning_tree"
        self.engine = LearningTimelineEngine(db_path=db_path, projection_root=projection_root)
        self.default_mode = default_mode

    def _apply_or_preview(
        self,
        updates: dict[str, str | None],
        *,
        subject: str,
        kp_id: str,
        action: str,
        summary: str,
        trailers: CommitTrailers,
        mode: Literal["safe-auto", "preview", "manual"] | None = None,
        user_utterance: str = "",
        mastery: str = "",
        next_action: str = "",
        timestamp: float | None = None,
    ) -> WritebackReceipt:
        effective_mode = mode or self.default_mode
        override = detect_natural_language_override(user_utterance)
        if override == "do_not_store":
            return WritebackReceipt(
                mode=effective_mode,
                applied=False,
                override_directive=override,
                subject=subject,
                kp_id=kp_id,
                mastery=mastery,
                next_action="Skipped persistence per user instruction.",
            )
        if override == "preview_first" or effective_mode in {"preview", "manual"}:
            preview_items = [
                {"path": p, "preview_chars": len(body or ""), "deleted": body is None}
                for p, body in sorted(updates.items())
                if not p.startswith(_STATE_PREFIX)
            ]
            return WritebackReceipt(
                mode=effective_mode,
                applied=False,
                override_directive=override,
                subject=subject,
                kp_id=kp_id,
                changed_files=[item["path"] for item in preview_items],
                mastery=mastery,
                next_action=next_action or "Awaiting confirmation to commit previewed changes.",
                preview_diff=preview_items,
            )

        trailers = trailers.model_copy(
            update={"write_mode": effective_mode, "override_directive": override}
        )
        committed = self.engine.commit(
            updates,
            subject=subject,
            kp_id=kp_id,
            action=action,
            summary=summary,
            trailers=trailers,
            timestamp=timestamp,
        )
        visible_paths = [
            p
            for p in (committed.changed_paths if committed else [])
            if not p.startswith(_STATE_PREFIX)
        ]
        return WritebackReceipt(
            mode=effective_mode,
            applied=committed is not None,
            override_directive=override,
            commit_id=committed.commit_id if committed else None,
            subject=subject,
            kp_id=kp_id,
            changed_files=visible_paths,
            mastery=mastery,
            next_action=next_action,
            undo_hint=(f"revert {committed.commit_id}" if committed else ""),
        )

    def upsert_knowledge_point(
        self,
        card: KnowledgePointCard,
        *,
        mode: Literal["safe-auto", "preview", "manual"] | None = None,
        user_utterance: str = "",
        timestamp: float | None = None,
    ) -> WritebackReceipt:
        updates = {
            card.canonical_path: card.to_markdown(),
            _json_state_path("knowledge", card.knowledge_id): card.model_dump_json(indent=2),
        }
        return self._apply_or_preview(
            updates,
            subject=card.subject,
            kp_id=card.knowledge_id,
            action="upsert-kp",
            summary=f"Knowledge point: {card.title}",
            trailers=CommitTrailers(channel="ai", evidence_refs=list(card.source_ids)),
            mode=mode,
            user_utterance=user_utterance,
            timestamp=timestamp,
        )

    def record_diagnosis_gap(
        self,
        gap: KnowledgeGapCard,
        *,
        probe_count: int = 0,
        shared_intervention: bool = False,
        learner_requested_teaching: bool = False,
        strict_gates: bool = True,
        outcome: Literal["", "correct", "partial", "incorrect", "not-assessed"] = "incorrect",
        independent: bool | None = True,
        hints_used: int = 0,
        mode: Literal["safe-auto", "preview", "manual"] | None = None,
        user_utterance: str = "",
        timestamp: float | None = None,
    ) -> tuple[KnowledgeGapCard, WritebackReceipt]:
        validated = enforce_diagnosis_gates(
            gap,
            probe_count=probe_count,
            shared_intervention=shared_intervention,
            learner_requested_teaching=learner_requested_teaching,
            strict=strict_gates,
        )
        updates = {
            validated.canonical_path: validated.to_markdown(),
            _json_state_path("gaps", validated.gap_id): validated.model_dump_json(indent=2),
        }
        receipt = self._apply_or_preview(
            updates,
            subject=validated.subject,
            kp_id=validated.knowledge_id,
            action="diagnose-gap",
            summary=f"[{validated.write_class}] {validated.observable_problem[:80]}",
            trailers=CommitTrailers(
                channel="ai",
                evidence_refs=list(validated.evidence_ids),
                diagnosis_status=validated.diagnosis_status,
                mastery_state=validated.mastery,
                outcome=outcome,
                independent=independent,
                hints_used=hints_used,
            ),
            mode=mode,
            user_utterance=user_utterance,
            mastery=validated.mastery,
            next_action=validated.next_action,
            timestamp=timestamp,
        )
        return validated, receipt

    def falsify_gap_hypothesis(
        self,
        gap_id: str,
        hypothesis_class: HypothesisClass,
        *,
        contradicting_evidence: str,
        evidence_ref: str = "",
        timestamp: float | None = None,
    ) -> tuple[KnowledgeGapCard, WritebackReceipt]:
        existing = self.get_gap(gap_id)
        if existing is None:
            raise KeyError(f"Unknown gap_id: {gap_id!r}")
        updated = falsify_hypothesis(
            existing,
            hypothesis_class,
            contradicting_evidence=contradicting_evidence,
            evidence_ref=evidence_ref,
        )
        updates = {
            updated.canonical_path: updated.to_markdown(),
            _json_state_path("gaps", updated.gap_id): updated.model_dump_json(indent=2),
        }
        receipt = self._apply_or_preview(
            updates,
            subject=updated.subject,
            kp_id=updated.knowledge_id,
            action="falsify-hypothesis",
            summary=f"Falsified {hypothesis_class.value} on {updated.gap_id}",
            trailers=CommitTrailers(
                channel="ai",
                evidence_refs=[r for r in [evidence_ref, *updated.evidence_ids] if r],
                diagnosis_status=updated.diagnosis_status,
                mastery_state=updated.mastery,
            ),
            mastery=updated.mastery,
            next_action=updated.next_action,
            timestamp=timestamp,
        )
        return updated, receipt

    def reconcile_external_feedback(
        self,
        gap_id: str,
        *,
        channel: str,
        resolution_summary: str,
        evidence_id: str,
        user_utterance: str = "",
        timestamp: float | None = None,
    ) -> tuple[KnowledgeGapCard, WritebackReceipt]:
        existing = self.get_gap(gap_id)
        if existing is None:
            raise KeyError(f"Unknown gap_id: {gap_id!r}")
        override = detect_natural_language_override(user_utterance)
        updated = apply_external_resolution(
            existing,
            channel=channel,
            resolution_summary=resolution_summary,
            evidence_id=evidence_id,
            schedule_delayed_check=(override != "no_review"),
        )
        updates = {
            updated.canonical_path: updated.to_markdown(),
            _json_state_path("gaps", updated.gap_id): updated.model_dump_json(indent=2),
        }
        receipt = self._apply_or_preview(
            updates,
            subject=updated.subject,
            kp_id=updated.knowledge_id,
            action="reconcile-external",
            summary=f"Resolved via {channel}: {resolution_summary[:80]}",
            trailers=CommitTrailers(
                channel=channel,
                evidence_refs=list(updated.evidence_ids),
                mastery_state=updated.mastery,
                outcome="not-assessed",
            ),
            user_utterance=user_utterance,
            mastery=updated.mastery,
            next_action=updated.next_action,
            timestamp=timestamp,
        )
        return updated, receipt

    def record_transfer_check(
        self,
        gap_id: str,
        *,
        independent: bool,
        novel_transfer: bool,
        elapsed_seconds: float,
        evidence_id: str,
        timestamp: float | None = None,
    ) -> tuple[KnowledgeGapCard, WritebackReceipt]:
        existing = self.get_gap(gap_id)
        if existing is None:
            raise KeyError(f"Unknown gap_id: {gap_id!r}")
        updated = promote_mastery_with_delayed_transfer(
            existing,
            independent=independent,
            novel_transfer=novel_transfer,
            elapsed_seconds=elapsed_seconds,
            evidence_id=evidence_id,
        )
        updates = {
            updated.canonical_path: updated.to_markdown(),
            _json_state_path("gaps", updated.gap_id): updated.model_dump_json(indent=2),
        }
        receipt = self._apply_or_preview(
            updates,
            subject=updated.subject,
            kp_id=updated.knowledge_id,
            action="transfer-check",
            summary=f"Transfer check -> mastery={updated.mastery}",
            trailers=CommitTrailers(
                channel="ai",
                evidence_refs=list(updated.evidence_ids),
                mastery_state=updated.mastery,
                outcome="correct",
                independent=independent,
                hints_used=0 if independent else 1,
            ),
            mastery=updated.mastery,
            next_action=updated.next_action,
            timestamp=timestamp,
        )
        return updated, receipt

    def save_model_card(
        self,
        card: ReusableModelCard,
        *,
        promote: bool = False,
        mode: Literal["safe-auto", "preview", "manual"] | None = None,
        user_utterance: str = "",
        timestamp: float | None = None,
    ) -> tuple[ReusableModelCard, WritebackReceipt]:
        final_card = promote_model_card(card) if promote else card
        updates = {
            final_card.canonical_path: final_card.to_markdown(),
            _json_state_path("models", final_card.model_id): final_card.model_dump_json(indent=2),
        }
        receipt = self._apply_or_preview(
            updates,
            subject=final_card.subject,
            kp_id=final_card.knowledge_id,
            action="promote-model" if promote else "draft-model",
            summary=f"Model [{final_card.status}]: {final_card.title}",
            trailers=CommitTrailers(
                channel=final_card.synthesis_source,
                evidence_refs=list(final_card.promotion_evidence_ids),
            ),
            mode=mode,
            user_utterance=user_utterance,
            next_action="Schedule fresh delayed transfer check (model creation does not change mastery).",
            timestamp=timestamp,
        )
        return final_card, receipt

    def register_source(
        self,
        card: SourceRegistrationCard,
        *,
        timestamp: float | None = None,
    ) -> WritebackReceipt:
        updates = {
            card.canonical_path: card.to_markdown(),
            _json_state_path("sources", card.source_id): card.model_dump_json(indent=2),
        }
        return self._apply_or_preview(
            updates,
            subject=card.subject,
            kp_id=card.knowledge_ids[0] if card.knowledge_ids else "",
            action="ingest-source",
            summary=f"Ingested source: {card.title}",
            trailers=CommitTrailers(
                channel="external",
                evidence_refs=[card.source_id, f"sha256:{card.sha256[:12]}"],
            ),
            next_action="Review newly registered source material.",
            timestamp=timestamp,
        )

    def create_teacher_handoff(
        self,
        card: TeacherHandoffCard,
        *,
        timestamp: float | None = None,
    ) -> WritebackReceipt:
        updates = {
            card.canonical_path: card.to_markdown(),
            _json_state_path("handoffs", card.handoff_id): card.model_dump_json(indent=2),
        }
        return self._apply_or_preview(
            updates,
            subject=card.subject,
            kp_id=card.knowledge_id,
            action="teacher-handoff",
            summary=f"Created handoff pack for {card.gap_id}",
            trailers=CommitTrailers(channel="teacher", evidence_refs=[card.gap_id]),
            next_action="Share handoff pack with teacher and reconcile returned feedback.",
            timestamp=timestamp,
        )

    def get_gap(self, gap_id: str) -> KnowledgeGapCard | None:
        raw = self.engine.read_file(_json_state_path("gaps", gap_id))
        return KnowledgeGapCard.model_validate_json(raw) if raw else None

    def list_cards(
        self, kind: Literal["knowledge", "gaps", "models", "sources", "handoffs"]
    ) -> list[dict[str, Any]]:
        prefix = f"{_STATE_PREFIX}{kind}/"
        files = self.engine.list_files(prefix=prefix)
        out: list[dict[str, Any]] = []
        for _, raw in sorted(files.items()):
            try:
                out.append(json.loads(raw))
            except json.JSONDecodeError:
                continue
        return out

    def retention_for_kp(self, kp_id: str, *, now: float | None = None) -> RetentionSnapshot:
        commits = self.engine.log(kp_id=kp_id, limit=500)
        return compute_kp_retention(commits, kp_id=kp_id, now=now)

    def revert_commit(self, commit_id: str, *, reason: str = "") -> LearningCommit | None:
        return self.engine.revert(commit_id, reason=reason)
