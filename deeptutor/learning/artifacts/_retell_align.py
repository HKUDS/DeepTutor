"""Slot normalization and alignment helpers for Teach Others retell diff."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .models import RetellNode

ParsedStep = tuple[str | None, str, bool, str]


def norm_text(text: str) -> str:
    return " ".join(text.strip().lower().split())


def parse_step(item: Mapping[str, Any] | str, idx: int) -> ParsedStep:
    if isinstance(item, str):
        return None, item.strip(), False, ""
    raw_id = item.get("id") or item.get("node_id") or item.get("key")
    node_id = str(raw_id).strip() if raw_id else None
    label = str(
        item.get("label")
        or item.get("title")
        or item.get("text")
        or item.get("content")
        or f"Step {idx + 1}"
    ).strip()
    is_error = bool(item.get("is_error") or item.get("error") or item.get("status") == "error")
    note = str(item.get("note") or item.get("error_reason") or "").strip()
    return node_id, label, is_error, note


def append_slot(
    learner_nodes: list[RetellNode],
    corrected_nodes: list[RetellNode],
    *,
    nid: str,
    ref_lbl: str | None,
    lrn_lbl: str | None,
    is_error: bool = False,
    note: str = "",
) -> tuple[int, int, int]:
    """Append aligned node pair to diagrams and return ``(matched, errors, missing)`` deltas."""
    slot = len(corrected_nodes)
    if ref_lbl is not None and lrn_lbl is None:
        learner_nodes.append(
            RetellNode(
                node_id=nid,
                slot_index=slot,
                label="",
                status="missing",
                border_style="dashed",
                is_empty_box=True,
                expected_label=ref_lbl,
                note="Omitted step",
            )
        )
        corrected_nodes.append(
            RetellNode(
                node_id=nid,
                slot_index=slot,
                label=ref_lbl,
                status="corrected",
                color="yellow",
                note="Filled omitted step",
            )
        )
        return (0, 0, 1)
    if ref_lbl is None and lrn_lbl is not None:
        learner_nodes.append(
            RetellNode(
                node_id=nid,
                slot_index=len(learner_nodes),
                label=lrn_lbl,
                status="error",
                color="red",
                note=note or "Unexpected extra step",
            )
        )
        return (0, 1, 0)
    assert ref_lbl is not None and lrn_lbl is not None
    if is_error or norm_text(lrn_lbl) != norm_text(ref_lbl):
        learner_nodes.append(
            RetellNode(
                node_id=nid,
                slot_index=slot,
                label=lrn_lbl,
                status="error",
                color="red",
                note=note or "Mismatch with reference",
                expected_label=ref_lbl,
            )
        )
        corrected_nodes.append(
            RetellNode(
                node_id=nid,
                slot_index=slot,
                label=ref_lbl,
                status="corrected",
                color="yellow",
                note=f"Corrected from: {lrn_lbl}",
            )
        )
        return (0, 1, 0)
    learner_nodes.append(
        RetellNode(node_id=nid, slot_index=slot, label=lrn_lbl or ref_lbl, status="correct")
    )
    corrected_nodes.append(
        RetellNode(node_id=nid, slot_index=slot, label=ref_lbl, status="correct")
    )
    return (1, 0, 0)


def align_by_id(
    ref_items: list[ParsedStep],
    learner_items: list[ParsedStep],
) -> tuple[list[RetellNode], list[RetellNode], int, int, int]:
    """Align learner steps to reference slots using explicit node IDs."""
    learner_by_id = {nid: (lbl, err, note) for nid, lbl, err, note in learner_items if nid}
    ref_ids = {nid for nid, _, _, _ in ref_items if nid}
    learner_nodes: list[RetellNode] = []
    corrected_nodes: list[RetellNode] = []
    matched = errors = missing = 0

    for slot, (ref_id, ref_lbl, _, _) in enumerate(ref_items):
        nid = ref_id or f"n{slot + 1}"
        found = learner_by_id.get(nid)
        if found is None:
            dm, de, dmiss = append_slot(
                learner_nodes, corrected_nodes, nid=nid, ref_lbl=ref_lbl, lrn_lbl=None
            )
        else:
            l_lbl, l_err, l_note = found
            dm, de, dmiss = append_slot(
                learner_nodes,
                corrected_nodes,
                nid=nid,
                ref_lbl=ref_lbl,
                lrn_lbl=l_lbl,
                is_error=l_err,
                note=l_note,
            )
        matched, errors, missing = matched + dm, errors + de, missing + dmiss

    for idx, (nid, l_lbl, _, l_note) in enumerate(learner_items):
        if nid and nid not in ref_ids:
            _, de, _ = append_slot(
                learner_nodes,
                corrected_nodes,
                nid=nid or f"extra-{idx + 1}",
                ref_lbl=None,
                lrn_lbl=l_lbl,
                note=l_note,
            )
            errors += de
    return learner_nodes, corrected_nodes, matched, errors, missing
