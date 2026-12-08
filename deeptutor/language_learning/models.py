"""Data contracts for text materials and writing practice."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints

Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
MATERIAL_TEXT_LIMIT = 20_000
Text = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MATERIAL_TEXT_LIMIT)
]
Language = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


class MaterialInput(BaseModel):
    title: Title
    text: Text
    language: Language | None = None


class Material(MaterialInput):
    id: UUID
    source_kind: Literal["pasted", "cowriter", "docx"] = "pasted"
    source_ref: str | None = None
    created_at: datetime


class CoWriterMaterialInput(BaseModel):
    document_id: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{8,32}$")]
    language: Language | None = None


class TaskInput(BaseModel):
    title: Title
    instructions: Text
    target_language: Language
    level: Literal["A1", "A2", "B1", "B2", "C1", "C2"] | None = None
    task_type: Literal["scenario", "rewrite", "custom"] = "custom"
    material_id: UUID | None = None


class Task(TaskInput):
    id: UUID
    material_snapshot: Material | None = None
    created_at: datetime


class DraftInput(BaseModel):
    text: str = Field(max_length=20000)
    version: int = Field(ge=0)


class Attempt(BaseModel):
    id: UUID
    task_id: UUID
    draft_text: str
    draft_version: int
    updated_at: datetime


class SubmissionInput(BaseModel):
    submission_id: UUID
    draft_version: int = Field(ge=0)


class WritingAnnotation(BaseModel):
    kind: Literal["spelling", "grammar"]
    quote: str
    replacement: str
    explanation: str
    # UTF-16 code units, so browsers can slice the exact submitted text.
    start: int = Field(ge=0)
    end: int = Field(gt=0)


class WritingFeedback(BaseModel):
    annotations: list[WritingAnnotation]
    created_at: datetime


class Submission(BaseModel):
    id: UUID
    attempt_id: UUID
    revision_no: int
    draft_version: int
    text: str
    submitted_at: datetime
    feedback: WritingFeedback | None = None
