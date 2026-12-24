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
    task_type: Literal["scenario", "rewrite", "custom", "free"] = "custom"
    material_id: UUID | None = None


class Task(TaskInput):
    id: UUID
    material_snapshot: Material | None = None
    created_at: datetime
    automatic_title: bool | None = None


class TaskTitleInput(BaseModel):
    title: Title


class TaskMaterialInput(BaseModel):
    material_id: UUID | None


class DraftInput(BaseModel):
    text: str = Field(max_length=20000)
    version: int = Field(ge=0)
    word_count: int | None = Field(default=None, ge=0, le=20_000)


WritingGuidanceMode = Literal["plan", "hint", "paragraph", "evaluation", "patterns"]
PatternSource = Literal["selection", "paragraph"]


class SentencePattern(BaseModel):
    label: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    template: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=350)]
    explanation: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)
    ]


class SentencePatterns(BaseModel):
    patterns: list[SentencePattern] = Field(min_length=2, max_length=3)


class EvaluationSuggestion(BaseModel):
    advice: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
    quote: str = Field(default="", max_length=500)
    addressed: bool = False


class EvaluationSuggestionInput(BaseModel):
    addressed: bool


class EvaluationStrength(BaseModel):
    label: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    quote: str = Field(min_length=1, max_length=500)
    explanation: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)
    ]


class DraftEvaluation(BaseModel):
    summary: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
    strengths: list[EvaluationStrength] = Field(max_length=3)
    suggestions: list[EvaluationSuggestion] = Field(min_length=1, max_length=2)


class WritingGuidanceInput(BaseModel):
    mode: WritingGuidanceMode
    text: str = Field(max_length=20_000)
    draft_version: int = Field(ge=0)
    selection: str = Field(default="", max_length=3_000)
    selection_start: int | None = Field(default=None, ge=0, le=40_000)
    pattern_source: PatternSource | None = None
    previous_patterns: list[Annotated[str, StringConstraints(max_length=350)]] = Field(
        default_factory=list, max_length=3
    )


class WritingGuidance(BaseModel):
    id: UUID
    attempt_id: UUID
    created_at: datetime
    mode: WritingGuidanceMode
    message: str
    draft_version: int
    draft_text: str
    selection: str = ""
    selection_start: int | None = None
    pattern_source: PatternSource | None = None
    patterns: list[SentencePattern] = Field(default_factory=list)
    strengths: list[EvaluationStrength] = Field(default_factory=list)
    suggestions: list[EvaluationSuggestion] = Field(default_factory=list)


class Attempt(BaseModel):
    id: UUID
    task_id: UUID
    draft_text: str
    draft_version: int
    updated_at: datetime


WritingMarkColor = Literal["yellow", "purple", "green"]


class WritingMarkInput(BaseModel):
    id: UUID
    draft_version: int = Field(ge=0)
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    color: WritingMarkColor


class WritingMarkUpdate(BaseModel):
    color: WritingMarkColor | None = None
    addressed: bool | None = None


class WritingMark(BaseModel):
    id: UUID
    start: int
    end: int
    draft_text: str
    quote: str
    color: WritingMarkColor
    addressed: bool = False


class SubmissionInput(BaseModel):
    submission_id: UUID
    draft_version: int = Field(ge=0)
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=240)] = ""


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


class DraftReviewInput(BaseModel):
    text: str = Field(min_length=1, max_length=20_000)
    draft_version: int = Field(ge=0)


class DraftReview(BaseModel):
    id: UUID
    attempt_id: UUID
    created_at: datetime
    text: str
    draft_version: int
    annotations: list[WritingAnnotation]
    ignored_annotations: list[int] = Field(default_factory=list)


class Submission(BaseModel):
    id: UUID
    attempt_id: UUID
    revision_no: int
    draft_version: int
    text: str
    submitted_at: datetime
    feedback: WritingFeedback | None = None
    note: str = ""


class RevisionChange(BaseModel):
    kind: Literal["equal", "added", "removed"]
    text: str
