"""Pydantic models for Pyramid Artifacts (L0-L3) and Teach Others retell diffs."""

from __future__ import annotations

import time
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

ArtifactLayer = Literal["L0_map", "L1_model", "L2_practice", "L3_retell"]


class Artifact(BaseModel):
    """One content-addressed learning artifact in the L0-L3 pyramid."""

    model_config = ConfigDict(extra="ignore")

    id: str
    title: str
    subject: str = "general"
    kp_id: str = ""
    layer: ArtifactLayer
    kind: str = "note"
    terms: list[str] = Field(default_factory=list)
    steps: list[dict[str, Any] | str] = Field(default_factory=list)
    content: str = ""
    blob_sha256: str = ""
    source_commit_id: str | None = None
    branch_name: str = "main"
    parent_artifact_ids: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: float = Field(default_factory=time.time)


class RetellNode(BaseModel):
    """Single node inside a learner or corrected Teach Others concept diagram."""

    model_config = ConfigDict(extra="ignore")

    node_id: str
    slot_index: int
    label: str
    status: Literal["correct", "error", "missing", "corrected"]
    color: Literal["default", "red", "yellow"] = "default"
    border_style: Literal["solid", "dashed"] = "solid"
    is_empty_box: bool = False
    note: str = ""
    expected_label: str | None = None


class RetellDiagram(BaseModel):
    """Structured node/edge diagram for Teach Others comparison."""

    model_config = ConfigDict(extra="ignore")

    role: Literal["learner_model", "corrected_model"]
    title: str = ""
    nodes: list[RetellNode] = Field(default_factory=list)
    edges: list[tuple[str, str]] = Field(default_factory=list)


class RetellDiffResult(BaseModel):
    """Dual-diagram Teach Others diff comparing learner recall against reference model."""

    model_config = ConfigDict(extra="ignore")

    is_mastered: bool
    learner_model: RetellDiagram
    corrected_model: RetellDiagram | None = None
    error_count: int = 0
    missing_count: int = 0
    matched_count: int = 0
    summary: str = ""
