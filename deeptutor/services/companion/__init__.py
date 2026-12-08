"""学伴 (companion) module B: agreements and scheduling.

Cross-module calls go only through :mod:`deeptutor.services.companion.contracts`.
"""

from deeptutor.services.companion.snapshot import get_learning_snapshot

__all__ = ["get_learning_snapshot"]
