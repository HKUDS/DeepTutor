"""Structured dual-diagram Teach Others retell diff generator."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import difflib
from typing import Any

from ._retell_align import ParsedStep, align_by_id, append_slot, norm_text, parse_step
from .models import RetellDiagram, RetellDiffResult, RetellNode


def _align_by_sequence(
    ref_items: list[ParsedStep],
    learner_items: list[ParsedStep],
) -> tuple[list[RetellNode], list[RetellNode], int, int, int]:
    norm_ref = [norm_text(lbl) for _, lbl, _, _ in ref_items]
    norm_lrn = [norm_text(lbl) for _, lbl, _, _ in learner_items]
    matcher = difflib.SequenceMatcher(None, norm_ref, norm_lrn, autojunk=False)
    learner_nodes: list[RetellNode] = []
    corrected_nodes: list[RetellNode] = []
    matched = errors = missing = 0

    def _emit(ref_idx: int | None, lrn_idx: int | None) -> None:
        nonlocal matched, errors, missing
        slot = len(corrected_nodes)
        r_lbl = ref_items[ref_idx][1] if ref_idx is not None else None
        r_id = ref_items[ref_idx][0] if ref_idx is not None else None
        l_lbl = learner_items[lrn_idx][1] if lrn_idx is not None else None
        l_err = learner_items[lrn_idx][2] if lrn_idx is not None else False
        l_note = learner_items[lrn_idx][3] if lrn_idx is not None else ""
        nid = r_id or (f"n{slot + 1}" if ref_idx is not None else f"extra-{(lrn_idx or 0) + 1}")
        dm, de, dmiss = append_slot(
            learner_nodes,
            corrected_nodes,
            nid=nid,
            ref_lbl=r_lbl,
            lrn_lbl=l_lbl,
            is_error=l_err,
            note=l_note,
        )
        matched, errors, missing = matched + dm, errors + de, missing + dmiss

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for ri, li in zip(range(i1, i2), range(j1, j2), strict=True):
                _emit(ri, li)
        elif tag == "replace":
            pair_len = min(i2 - i1, j2 - j1)
            for off in range(pair_len):
                _emit(i1 + off, j1 + off)
            for ri in range(i1 + pair_len, i2):
                _emit(ri, None)
            for li in range(j1 + pair_len, j2):
                _emit(None, li)
        elif tag == "delete":
            for ri in range(i1, i2):
                _emit(ri, None)
        elif tag == "insert":
            for li in range(j1, j2):
                _emit(None, li)
    return learner_nodes, corrected_nodes, matched, errors, missing


def _chain_edges(nodes: Sequence[RetellNode]) -> list[tuple[str, str]]:
    return [(nodes[i].node_id, nodes[i + 1].node_id) for i in range(len(nodes) - 1)]


def build_retell_diff(
    reference_steps: Sequence[Mapping[str, Any] | str],
    learner_steps: Sequence[Mapping[str, Any] | str],
    *,
    title: str = "Teach Others Retell Diff",
    edges: Sequence[tuple[str, str]] | None = None,
) -> RetellDiffResult:
    """Compare learner retelling against reference model into dual visual-diff diagrams."""
    ref_items = [parse_step(item, idx) for idx, item in enumerate(reference_steps)]
    learner_items = [parse_step(item, idx) for idx, item in enumerate(learner_steps)]
    use_ids = (
        bool(ref_items)
        and all(nid is not None for nid, _, _, _ in ref_items)
        and any(nid is not None for nid, _, _, _ in learner_items)
    )
    align_fn = align_by_id if use_ids else _align_by_sequence
    learner_nodes, corrected_nodes, matched, errors, missing = align_fn(ref_items, learner_items)

    is_mastered = errors == 0 and missing == 0
    learner_diagram = RetellDiagram(
        role="learner_model",
        title=f"{title} (Learner)",
        nodes=learner_nodes,
        edges=list(edges) if edges is not None else _chain_edges(learner_nodes),
    )
    corrected_diagram = (
        None
        if is_mastered
        else RetellDiagram(
            role="corrected_model",
            title=f"{title} (Corrected)",
            nodes=corrected_nodes,
            edges=list(edges) if edges is not None else _chain_edges(corrected_nodes),
        )
    )
    summary = (
        "Mastered: retelling matches reference model with no errors or omissions."
        if is_mastered
        else f"Found {errors} error(s) and {missing} omission(s) across {len(ref_items)} reference step(s)."
    )
    return RetellDiffResult(
        is_mastered=is_mastered,
        learner_model=learner_diagram,
        corrected_model=corrected_diagram,
        error_count=errors,
        missing_count=missing,
        matched_count=matched,
        summary=summary,
    )
