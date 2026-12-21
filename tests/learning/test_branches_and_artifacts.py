"""Unit tests for Branch Learning and Pyramid Artifacts (L0-L3 + Retell Diff)."""

from __future__ import annotations

from pathlib import Path
import sqlite3

import pytest

from deeptutor.learning.artifacts import ArtifactStore, build_retell_diff
from deeptutor.learning.timeline import (
    LearningTimelineEngine,
    TimelineNotFoundError,
    blob_sha256,
)


def test_branch_fork_list_merge_and_promote_without_losing_history(tmp_path: Path) -> None:
    db_path = tmp_path / "timeline.sqlite3"
    proj_root = tmp_path / "tree"
    engine = LearningTimelineEngine(db_path=db_path, projection_root=proj_root)

    c_main1 = engine.commit(
        {"subjects/math/lesson.md": "# Lesson\nStep 1: Intro\nStep 2: Chain Rule\n"},
        subject="math",
        kp_id="math/calculus/chain-rule",
        action="lesson",
        summary="Main lesson steps",
        timestamp=1_700_000_000.0,
    )
    assert c_main1 is not None

    # Fork lightweight branch anchored at step 2
    b_side = engine.fork_branch(
        "side-chain-rule",
        anchor_step=2,
        concept="Why multiply by inner derivative g'(x)",
        timestamp=1_700_000_100.0,
    )
    assert b_side.name == "side-chain-rule"
    assert b_side.head_commit_id == c_main1.commit_id
    assert b_side.parent_branch == "main"
    assert b_side.anchor_step == 2
    assert b_side.concept == "Why multiply by inner derivative g'(x)"

    # Commit on branch without moving main
    c_branch = engine.commit(
        {"branches/chain-rule-intuition.md": "Zoom in: dy/dx = (dy/du)*(du/dx).\n"},
        subject="math",
        kp_id="math/calculus/chain-rule",
        action="explore",
        summary="Derived chain rule intuition",
        ref="side-chain-rule",
        timestamp=1_700_000_200.0,
    )
    assert c_branch is not None
    assert c_branch.parent_id == c_main1.commit_id
    assert engine.head("main") == c_main1.commit_id
    assert engine.head("side-chain-rule") == c_branch.commit_id

    branches = {b.name: b for b in engine.list_branches()}
    assert set(branches) == {"main", "side-chain-rule"}
    assert branches["side-chain-rule"].head_commit_id == c_branch.commit_id
    assert branches["side-chain-rule"].anchor_step == 2
    assert branches["side-chain-rule"].parent_branch == "main"

    # Merge using an existing summary blob in timeline_blobs
    summary_text = "# Summary\nChain rule multiplies outer and inner rates.\n"
    summary_sha = blob_sha256(summary_text)
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        "INSERT OR IGNORE INTO timeline_blobs (sha256, content, byte_len) VALUES (?, ?, ?)",
        (summary_sha, summary_text, len(summary_text.encode("utf-8"))),
    )
    conn.commit()
    conn.close()

    c_merge = engine.merge_branch(
        "side-chain-rule",
        target_branch="main",
        summary="Merged chain rule intuition back to main",
        summary_blob_sha256=summary_sha,
        timestamp=1_700_000_300.0,
    )
    assert c_merge.action == "merge"
    assert c_merge.parent_id == c_main1.commit_id
    assert c_merge.merged_from == "side-chain-rule"
    assert c_merge.trailers.merged_from == "side-chain-rule"
    assert c_merge.trailers.merged_from_commit_id == c_branch.commit_id
    assert engine.head("main") == c_merge.commit_id
    assert engine.head() == c_merge.commit_id

    # Fork a second branch with a stronger revised model and promote it to main
    engine.fork_branch("alt-curriculum", anchor_step="step-1", concept="Geometric view")
    c_alt = engine.commit(
        {
            "subjects/math/lesson.md": "# Lesson (Geometric)\nRate composition via tangent scaling.\n"
        },
        subject="math",
        kp_id="math/calculus/chain-rule",
        action="revise",
        summary="Geometric tangent scaling curriculum",
        ref="alt-curriculum",
        timestamp=1_700_000_400.0,
    )
    assert c_alt is not None

    promo = engine.promote_branch("alt-curriculum", target_main="main", timestamp=1_700_000_500.0)
    assert promo.promoted_branch == "alt-curriculum"
    assert promo.new_main_commit_id == c_alt.commit_id
    assert promo.previous_main_commit_id == c_merge.commit_id
    assert promo.backup_branch.startswith("backup/main-")
    assert engine.head("main") == c_alt.commit_id
    assert engine.head(promo.backup_branch) == c_merge.commit_id
    assert "Geometric" in (engine.read_file("subjects/math/lesson.md") or "")
    assert "Geometric" in (proj_root / "subjects/math/lesson.md").read_text(encoding="utf-8")

    # Duplicate / missing errors
    with pytest.raises(ValueError):
        engine.fork_branch("alt-curriculum")
    with pytest.raises(TimelineNotFoundError):
        engine.fork_branch("bad", parent_commit_id="nonexistent")
    with pytest.raises(ValueError):
        engine.merge_branch("main", target_branch="main")


def test_pyramid_artifacts_save_extract_and_combine_share_timeline_blobs(tmp_path: Path) -> None:
    db_path = tmp_path / "timeline.sqlite3"
    engine = LearningTimelineEngine(db_path=db_path)
    c_main = engine.commit({"init.md": "init"}, subject="physics", kp_id="physics/em/lenz")
    assert c_main is not None
    engine.fork_branch("practice-branch", anchor_step=1, concept="Lenz applications")
    c_branch = engine.commit(
        {"practice.md": "drill"}, subject="physics", kp_id="physics/em/lenz", ref="practice-branch"
    )
    assert c_branch is not None

    store = ArtifactStore(engine=engine)
    l0_map = store.save_artifact(
        title="Electromagnetism Concept Map",
        subject="physics",
        kp_id="physics/em",
        layer="L0_map",
        kind="concept-map",
        terms=["flux", "induced emf", "Lenz law"],
        steps=[
            {"id": "s0", "title": "Magnetic Flux", "text": "Phi = B * A * cos(theta)"},
            {"id": "s1", "title": "Faraday Law", "text": "emf = -dPhi/dt"},
            {"id": "s2", "title": "Lenz Law", "text": "Opposes change in flux"},
            {"id": "s3", "title": "Eddy Currents", "text": "Damping in conductors"},
        ],
        source_commit_id=c_main.commit_id,
        branch_name="main",
    )
    assert l0_map.layer == "L0_map"
    assert l0_map.source_commit_id == c_main.commit_id

    # Extract steps 1 and 2 into an L1 model artifact with lineage
    l1_model = store.extract_artifact(
        l0_map.id,
        step_indices=[1, 2],
        title="Faraday-Lenz Core Model",
        layer="L1_model",
    )
    assert l1_model.parent_artifact_ids == [l0_map.id]
    assert len(l1_model.steps) == 2
    assert l1_model.steps[0]["id"] == "s1"
    assert l1_model.steps[1]["id"] == "s2"

    with pytest.raises(IndexError):
        store.extract_artifact(l0_map.id, step_indices=[99])

    l2_practice = store.save_artifact(
        title="Coil Withdrawal Drill",
        subject="physics",
        kp_id="physics/em/lenz",
        layer="L2_practice",
        kind="drill",
        terms=["Lenz law", "right-hand rule"],
        steps=[{"id": "p1", "title": "Identify flux decrease"}],
        source_commit_id=c_branch.commit_id,
        branch_name="practice-branch",
    )
    l3_retell = store.save_artifact(
        title="Feynman Explanation of Lenz Law",
        subject="physics",
        kp_id="physics/em/lenz",
        layer="L3_retell",
        kind="retell",
        terms=["energy conservation", "flux"],
        steps=[{"id": "r1", "title": "Nature resists sudden flux change"}],
        source_commit_id=c_branch.commit_id,
        branch_name="practice-branch",
    )

    deck = store.combine_artifacts(
        [l1_model.id, l2_practice.id, l3_retell.id],
        title="Lenz Law Master Review Deck",
        subject="physics",
        layer="L2_practice",
        kp_id="physics/em/lenz",
    )
    assert deck.parent_artifact_ids == [l1_model.id, l2_practice.id, l3_retell.id]
    assert len(deck.steps) == 4
    assert "right-hand rule" in deck.terms
    assert "energy conservation" in deck.terms

    # Verify all blobs live in timeline_blobs in the same SQLite DB
    conn = sqlite3.connect(str(db_path))
    blob_match = conn.execute(
        "SELECT COUNT(*) FROM timeline_blobs WHERE sha256 = ?", (deck.blob_sha256,)
    ).fetchone()[0]
    conn.close()
    assert blob_match == 1


def test_build_retell_diff_mastered_and_errors_with_omissions() -> None:
    ref_steps = [
        "Identify outer function f(u)",
        "Differentiate outer f'(u)",
        "Multiply by inner derivative g'(x)",
    ]

    # 1. No errors or omissions -> only learner_model returned and is_mastered=True
    mastered = build_retell_diff(ref_steps, ref_steps)
    assert mastered.is_mastered is True
    assert mastered.corrected_model is None
    assert mastered.error_count == 0
    assert mastered.missing_count == 0
    assert [n.status for n in mastered.learner_model.nodes] == ["correct", "correct", "correct"]

    # 2. Error on step 2 (red) + omission on step 3 (dashed empty box) -> isomorphic corrected_model (yellow)
    diff = build_retell_diff(
        ref_steps,
        [
            "Identify outer function f(u)",
            "Integrate outer F(u)",
        ],
    )
    assert diff.is_mastered is False
    assert diff.error_count == 1
    assert diff.missing_count == 1
    assert diff.corrected_model is not None
    assert len(diff.learner_model.nodes) == 3
    assert len(diff.corrected_model.nodes) == 3
    assert diff.learner_model.edges == diff.corrected_model.edges

    err_node = diff.learner_model.nodes[1]
    assert err_node.status == "error"
    assert err_node.color == "red"

    miss_node = diff.learner_model.nodes[2]
    assert miss_node.status == "missing"
    assert miss_node.border_style == "dashed"
    assert miss_node.is_empty_box is True
    assert miss_node.label == ""

    assert diff.corrected_model.nodes[0].status == "correct"
    assert diff.corrected_model.nodes[1].status == "corrected"
    assert diff.corrected_model.nodes[1].color == "yellow"
    assert diff.corrected_model.nodes[1].label == "Differentiate outer f'(u)"
    assert diff.corrected_model.nodes[2].status == "corrected"
    assert diff.corrected_model.nodes[2].color == "yellow"
    assert diff.corrected_model.nodes[2].label == "Multiply by inner derivative g'(x)"

    # 3. ID-aligned structured nodes
    id_diff = build_retell_diff(
        [
            {"id": "a", "label": "Flux changes"},
            {"id": "b", "label": "Induced current opposes flux change"},
        ],
        [
            {"id": "a", "label": "Flux changes"},
        ],
    )
    assert id_diff.is_mastered is False
    assert id_diff.missing_count == 1
    assert id_diff.learner_model.nodes[1].is_empty_box is True
    assert id_diff.corrected_model is not None
    assert id_diff.corrected_model.nodes[1].color == "yellow"
