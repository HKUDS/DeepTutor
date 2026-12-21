"""A source book with ten chapters must be able to say so.

The ideation prompt asked for 3-8 chapters and the code clamped at 8. A
reader who asked to keep the source's chapters could only get there by
hand-editing the proposal, and the rationale stayed wrong when they did.
"""

from __future__ import annotations

from deeptutor.book.agents.ideation_agent import IdeationAgent
from deeptutor.book.inputs import IdeationContext


def test_ideation_accepts_a_chapter_count_above_eight() -> None:
    proposal = IdeationAgent._coerce_proposal(
        {"title": "Ten chapters", "estimated_chapters": 10},
        IdeationContext(user_intent="Keep the source book's ten chapters."),
    )
    assert proposal.estimated_chapters == 10


def test_ideation_still_bounds_absurd_counts() -> None:
    proposal = IdeationAgent._coerce_proposal(
        {"title": "Too many", "estimated_chapters": 999},
        IdeationContext(user_intent="x"),
    )
    assert proposal.estimated_chapters == 30
