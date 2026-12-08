"""``get_learning_snapshot`` — module B's read-only learning view for A (决议 D6).

Stub: returns an empty snapshot with the final shape, so A can wire the
injection now. The real reader replaces the body; the signature stays.
"""

from __future__ import annotations

from datetime import datetime, timezone

from deeptutor.services.companion.contracts import LearningSnapshot


def get_learning_snapshot(user_id: str) -> LearningSnapshot:
    """Read-only. Never raises; an empty snapshot means "nothing known yet"."""
    return LearningSnapshot(user_id=user_id, generated_at=datetime.now(timezone.utc))


__all__ = ["get_learning_snapshot"]
