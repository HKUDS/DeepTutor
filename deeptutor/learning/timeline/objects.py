"""Content-addressed object primitives extracted from Git semantics."""

from __future__ import annotations

from collections.abc import Mapping
import hashlib
import json
import time
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


def blob_sha256(content: str) -> str:
    """Return the deterministic SHA-256 content address for a text blob."""
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def tree_sha256(entries: Mapping[str, str]) -> str:
    """Return the deterministic SHA-256 address for a sorted path->blob mapping."""
    canonical = json.dumps(dict(sorted(entries.items())), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class TreeManifest(BaseModel):
    """Immutable snapshot mapping logical relative paths to content-addressed blob hashes."""

    model_config = ConfigDict(extra="ignore")

    entries: dict[str, str] = Field(default_factory=dict)
    tree_sha: str = ""

    @classmethod
    def from_entries(cls, entries: Mapping[str, str]) -> TreeManifest:
        normalized = {str(k).lstrip("/"): str(v) for k, v in sorted(entries.items())}
        return cls(entries=normalized, tree_sha=tree_sha256(normalized))


class CommitTrailers(BaseModel):
    """Structured learning metadata attached to every timeline commit."""

    model_config = ConfigDict(extra="ignore")

    channel: str = "ai"
    evidence_refs: list[str] = Field(default_factory=list)
    diagnosis_status: str = ""
    mastery_state: str = ""
    outcome: Literal["", "correct", "partial", "incorrect", "not-assessed"] = ""
    independent: bool | None = None
    hints_used: int = 0
    stability_days: float | None = None
    write_mode: Literal["safe-auto", "preview", "manual"] = "safe-auto"
    override_directive: str = ""
    merged_from: str | None = None
    merged_from_commit_id: str | None = None


class LearningCommit(BaseModel):
    """One causal, reversible node in the learner's versioned knowledge timeline."""

    model_config = ConfigDict(extra="ignore")

    seq: int = 0
    commit_id: str
    parent_id: str | None = None
    timestamp: float = Field(default_factory=time.time)
    subject: str = "general"
    kp_id: str = ""
    action: str = "update"
    summary: str = ""
    changed_paths: list[str] = Field(default_factory=list)
    trailers: CommitTrailers = Field(default_factory=CommitTrailers)
    tree_sha: str = ""
    reverts_commit_id: str | None = None
    merged_from: str | None = None


class DiffFileHunk(BaseModel):
    """Unified diff for one logical path between two timeline commits."""

    model_config = ConfigDict(extra="ignore")

    path: str
    status: Literal["added", "modified", "deleted"]
    added_lines: int = 0
    removed_lines: int = 0
    unified_diff: str = ""


class BlameLine(BaseModel):
    """Line-level provenance attributing each line to its introducing commit and evidence."""

    model_config = ConfigDict(extra="ignore")

    line_number: int
    text: str
    commit_id: str
    timestamp: float
    action: str
    summary: str
    evidence_refs: list[str] = Field(default_factory=list)


class BranchInfo(BaseModel):
    """Lightweight learning branch metadata anchored to a timeline commit."""

    model_config = ConfigDict(extra="ignore")

    name: str
    head_commit_id: str | None = None
    parent_branch: str | None = None
    parent_commit_id: str | None = None
    anchor_step: int | str | None = None
    concept: str = ""
    created_at: float = Field(default_factory=time.time)


class PromoteBranchResult(BaseModel):
    """Outcome of promoting a learning branch to become the main timeline."""

    model_config = ConfigDict(extra="ignore")

    promoted_branch: str
    target_main: str
    new_main_commit_id: str
    previous_main_commit_id: str
    backup_branch: str
