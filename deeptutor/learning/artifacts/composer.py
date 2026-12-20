"""Artifact extraction and cross-branch combination helpers."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from .models import Artifact, ArtifactLayer

if TYPE_CHECKING:
    from .store import ArtifactStore


def extract_artifact_op(
    store: ArtifactStore,
    source_id: str,
    *,
    step_indices: Sequence[int] | None = None,
    title: str | None = None,
    layer: ArtifactLayer | None = None,
    kind: str = "extract",
    terms: Sequence[str] | None = None,
    branch_name: str | None = None,
    source_commit_id: str | None = None,
) -> Artifact:
    """Extract selected steps from a longer source artifact while preserving lineage."""
    source = store.get_artifact(source_id)
    if step_indices is None:
        selected_steps = list(source.steps)
    else:
        selected_steps = []
        for idx in step_indices:
            if idx < 0 or idx >= len(source.steps):
                raise IndexError(f"step_index {idx} out of range for artifact {source_id!r}")
            selected_steps.append(source.steps[idx])

    return store.save_artifact(
        title=title or f"{source.title} (Extract)",
        layer=layer or source.layer,
        subject=source.subject,
        kp_id=source.kp_id,
        kind=kind,
        terms=list(terms) if terms is not None else source.terms,
        steps=selected_steps,
        source_commit_id=source_commit_id or source.source_commit_id,
        branch_name=branch_name or source.branch_name,
        parent_artifact_ids=[source_id],
        metadata={
            "extracted_step_indices": list(step_indices) if step_indices is not None else None
        },
    )


def combine_artifacts_op(
    store: ArtifactStore,
    source_ids: Sequence[str],
    *,
    title: str = "Combined Review Deck",
    subject: str | None = None,
    layer: ArtifactLayer = "L2_practice",
    kp_id: str | None = None,
    kind: str = "review-deck",
    branch_name: str = "main",
    source_commit_id: str | None = None,
) -> Artifact:
    """Combine L1/L2/L3 fragments across branches into a review deck artifact."""
    if not source_ids:
        raise ValueError("source_ids must not be empty")
    sources = [store.get_artifact(sid) for sid in source_ids]
    combined_terms = list(dict.fromkeys(term for src in sources for term in src.terms))
    combined_steps = [step for src in sources for step in src.steps]
    return store.save_artifact(
        title=title,
        layer=layer,
        subject=subject if subject is not None else sources[0].subject,
        kp_id=kp_id if kp_id is not None else sources[0].kp_id,
        kind=kind,
        terms=combined_terms,
        steps=combined_steps,
        source_commit_id=source_commit_id,
        branch_name=branch_name,
        parent_artifact_ids=list(source_ids),
        metadata={"source_branches": [src.branch_name for src in sources]},
    )
