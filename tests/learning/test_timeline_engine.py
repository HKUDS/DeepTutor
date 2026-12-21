"""Tests for the native Git-semantics learning timeline engine (zero real git)."""

from __future__ import annotations

from pathlib import Path
import sqlite3

import pytest

from deeptutor.learning.timeline import (
    CommitConflictError,
    CommitTrailers,
    LearningTimelineEngine,
    compute_kp_retention,
)


def test_blob_dedup_commit_diff_blame_revert_and_projection(tmp_path: Path) -> None:
    db_path = tmp_path / "timeline.sqlite3"
    proj_root = tmp_path / "learning_tree"
    engine = LearningTimelineEngine(db_path=db_path, projection_root=proj_root)

    c1 = engine.commit(
        {
            "subjects/math/models/chain-rule.md": "# Chain Rule\nStep 1: outer derivative\n",
        },
        subject="math",
        kp_id="math/calculus/chain-rule",
        action="draft-model",
        summary="Initial chain rule draft",
        trailers=CommitTrailers(evidence_refs=["ev:1"], outcome="incorrect", independent=True),
        timestamp=1_700_000_000.0,
    )
    assert c1 is not None
    assert (proj_root / "subjects/math/models/chain-rule.md").is_file()
    assert (proj_root / "dashboard.md").is_file()

    # Identical content skips empty commit
    noop = engine.commit(
        {"subjects/math/models/chain-rule.md": "# Chain Rule\nStep 1: outer derivative\n"},
        subject="math",
        kp_id="math/calculus/chain-rule",
        summary="No-op",
    )
    assert noop is None

    # Optimistic CAS rejects stale parent
    with pytest.raises(CommitConflictError):
        engine.commit(
            {"subjects/math/models/chain-rule.md": "stale"},
            expected_parent="deadbeef",
        )

    c2 = engine.commit(
        {
            "subjects/math/models/chain-rule.md": (
                "# Chain Rule\nStep 1: outer derivative\nStep 2: multiply inner derivative\n"
            ),
        },
        subject="math",
        kp_id="math/calculus/chain-rule",
        action="promote-model",
        summary="Added inner derivative multiplier",
        trailers=CommitTrailers(evidence_refs=["ev:2"], outcome="correct", independent=True),
        expected_parent=c1.commit_id,
        timestamp=1_700_000_000.0 + 2 * 86400.0,
    )
    assert c2 is not None

    # Unified diff between c1 and c2
    hunks = engine.diff(c1.commit_id, c2.commit_id)
    assert len(hunks) == 1
    assert hunks[0].added_lines == 1
    assert "+Step 2: multiply inner derivative" in hunks[0].unified_diff

    # Line-level blame attributes line 2 to c1 and line 3 to c2 with evidence_refs
    blame_lines = engine.blame("subjects/math/models/chain-rule.md")
    assert len(blame_lines) == 3
    assert blame_lines[1].commit_id == c1.commit_id
    assert blame_lines[1].evidence_refs == ["ev:1"]
    assert blame_lines[2].commit_id == c2.commit_id
    assert blame_lines[2].evidence_refs == ["ev:2"]

    # Non-destructive revert restores c1 content and creates a new revert commit
    c3 = engine.revert(c2.commit_id, reason="Test undo")
    assert c3 is not None
    assert c3.reverts_commit_id == c2.commit_id
    restored = engine.read_file("subjects/math/models/chain-rule.md")
    assert restored == "# Chain Rule\nStep 1: outer derivative\n"
    assert (proj_root / "subjects/math/models/chain-rule.md").read_text(
        encoding="utf-8"
    ) == restored

    # Verify blob deduplication in SQLite (c1 & c3 share the exact same blob)
    conn = sqlite3.connect(str(db_path))
    blob_count = conn.execute("SELECT COUNT(*) FROM timeline_blobs").fetchone()[0]
    conn.close()
    assert blob_count == 2


def test_timeline_driven_retention_curve_distinguishes_delayed_vs_same_session(
    tmp_path: Path,
) -> None:
    engine = LearningTimelineEngine(db_path=tmp_path / "ret.sqlite3")
    t0 = 1_700_000_000.0
    kp = "physics/em/lenz-law"

    engine.commit(
        {"subjects/physics/reviews/r1.md": "attempt 1"},
        subject="physics",
        kp_id=kp,
        action="review",
        summary="Initial correct",
        trailers=CommitTrailers(outcome="correct", independent=True, hints_used=0),
        timestamp=t0,
    )
    # Immediate repeat 10 minutes later should NOT inflate stability strongly
    engine.commit(
        {"subjects/physics/reviews/r2.md": "attempt 2"},
        subject="physics",
        kp_id=kp,
        action="review",
        summary="Same-session repeat",
        trailers=CommitTrailers(outcome="correct", independent=True, hints_used=0),
        timestamp=t0 + 600.0,
    )
    snap_same_session = compute_kp_retention(engine.log(kp_id=kp), kp_id=kp, now=t0 + 1200.0)

    # Delayed independent retrieval 3 days later grows stability substantially
    engine.commit(
        {"subjects/physics/reviews/r3.md": "attempt 3"},
        subject="physics",
        kp_id=kp,
        action="review",
        summary="Delayed independent transfer",
        trailers=CommitTrailers(outcome="correct", independent=True, hints_used=0),
        timestamp=t0 + 3 * 86400.0,
    )
    snap_delayed = compute_kp_retention(engine.log(kp_id=kp), kp_id=kp, now=t0 + 3 * 86400.0)
    assert snap_delayed.stability_days > snap_same_session.stability_days * 1.5

    # Two lapses shrink stability and trigger recurring_lapse_warning
    engine.commit(
        {"subjects/physics/reviews/r4.md": "lapse 1"},
        subject="physics",
        kp_id=kp,
        action="review",
        summary="Lapse 1",
        trailers=CommitTrailers(outcome="incorrect", independent=True),
        timestamp=t0 + 5 * 86400.0,
    )
    engine.commit(
        {"subjects/physics/reviews/r5.md": "lapse 2"},
        subject="physics",
        kp_id=kp,
        action="review",
        summary="Lapse 2",
        trailers=CommitTrailers(outcome="incorrect", independent=True),
        timestamp=t0 + 6 * 86400.0,
    )
    snap_lapsed = compute_kp_retention(engine.log(kp_id=kp), kp_id=kp, now=t0 + 6 * 86400.0)
    assert snap_lapsed.stability_days < snap_delayed.stability_days
    assert snap_lapsed.recurring_lapse_warning is True
