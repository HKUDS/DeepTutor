"""Native Git-semantics learning timeline engine (zero external git dependency)."""

from .engine import CommitConflictError, LearningTimelineEngine, TimelineNotFoundError
from .objects import (
    BlameLine,
    CommitTrailers,
    DiffFileHunk,
    LearningCommit,
    TreeManifest,
    blob_sha256,
)
from .projector import project_tree_to_directory
from .retention import RetentionSnapshot, compute_kp_retention

__all__ = [
    "BlameLine",
    "CommitConflictError",
    "CommitTrailers",
    "DiffFileHunk",
    "LearningCommit",
    "LearningTimelineEngine",
    "RetentionSnapshot",
    "TimelineNotFoundError",
    "TreeManifest",
    "blob_sha256",
    "compute_kp_retention",
    "project_tree_to_directory",
]
