"""Stored language-reading records and their browser-facing projections."""

from __future__ import annotations

from typing import Annotated, Literal, Self

from pydantic import (
    BaseModel,
    Field,
    StrictBool,
    StringConstraints,
    ValidationInfo,
    field_validator,
    model_validator,
)

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
ChoiceIndex = Annotated[int, Field(strict=True, ge=0, le=3)]
Goal = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]
ImportMethod = Literal["url", "text", "library"]


class ReadingPosition(BaseModel):
    """Anchor in the original paragraphs, independent of translation and pane width."""

    paragraph_index: int | None = Field(default=None, strict=True, ge=0)
    fraction: float = Field(ge=0, le=1, strict=True)
    progress: float = Field(ge=0, le=1, strict=True)


class ArticleSummary(BaseModel):
    article_id: str
    document_id: str
    article_index: int
    title: str
    word_count: int
    created_at: float
    position: ReadingPosition | None = None
    last_read_at: float | None = None
    quiz_status: Literal["in_progress", "mastered"] | None = None


class LanguageArticle(ArticleSummary):
    content: str


class LanguageDocument(BaseModel):
    document_id: str
    title: str
    filename: str
    source_type: Literal["example", "upload", "url", "text", "library"]
    goal_prompt: str
    created_at: float
    updated_at: float
    articles: list[ArticleSummary]
    resume_article_id: str | None = None
    mastered_count: int = 0


class TranslationResult(BaseModel):
    kind: Literal["word", "phrase", "sentence"]
    translation: Text
    pos: Text | None = None
    note: str = ""

    @model_validator(mode="after")
    def lexical_details(self) -> Self:
        if self.kind != "sentence" and (not self.pos or not self.note.strip()):
            raise ValueError("A word or short phrase needs a part of speech and usage note.")
        return self


class LibraryReadingMaterial(BaseModel):
    material_id: str
    title: str
    filename: str


class TranslatedParagraph(BaseModel):
    index: Annotated[int, Field(strict=True, ge=0)]
    translation: Text


class ImmersiveTranslation(BaseModel):
    paragraphs: Annotated[list[TranslatedParagraph], Field(min_length=1)]

    @model_validator(mode="after")
    def aligned(self, info: ValidationInfo) -> Self:
        expected = (info.context or {}).get("paragraph_count", len(self.paragraphs))
        if [p.index for p in self.paragraphs] != list(range(expected)):
            raise ValueError("Translate every source paragraph once, in its original order.")
        return self


class ArticleTranslationProgress(BaseModel):
    status: Literal["running", "cancelled", "failed", "done"]
    job_id: str | None = None
    total: int
    paragraphs: list[TranslatedParagraph]


class SentencePart(BaseModel):
    text: Text
    role: Literal["subject", "verb", "object", "complement", "main", "clause", "modifier", "link"]
    explanation: Annotated[Text, Field(max_length=500)]


class SentenceAnalysis(BaseModel):
    translation: Annotated[Text, Field(max_length=6000)]
    structure: Annotated[Text, Field(max_length=1200)]
    parts: Annotated[list[SentencePart], Field(min_length=1, max_length=24)]


QuestionFocus = Literal[
    "main_idea",
    "detail",
    "cause_effect",
    "structure",
    "inference",
    "tone",
    "contextual_meaning",
    "scaffold",
]


class QuestionPrompt(BaseModel):
    id: Text
    prompt: Text
    choices: Annotated[list[Text], Field(min_length=4, max_length=4)]
    focus: QuestionFocus

    @field_validator("choices")
    @classmethod
    def distinct_choices(cls, choices: list[str]) -> list[str]:
        if len({" ".join(choice.casefold().split()) for choice in choices}) != 4:
            raise ValueError("Each question needs four distinct choices.")
        return choices


class GuidedQuestion(QuestionPrompt):
    correct_choice_index: ChoiceIndex
    explanation: Text
    evidence: Text


class QuizCompletion(BaseModel, extra="forbid"):
    completed: StrictBool
    completion_summary: Annotated[Text, Field(max_length=500)]

    @model_validator(mode="after")
    def validate_summary(self) -> Self:
        if not self.completed or not any(
            "\u4e00" <= char <= "\u9fff" for char in self.completion_summary
        ):
            raise ValueError("Completion requires a concise Chinese summary.")
        return self


class AdaptiveCandidates(BaseModel):
    on_correct: QuizCompletion | GuidedQuestion
    on_incorrect: GuidedQuestion


class GuidedQuestions(BaseModel):
    mode: Literal["guided"]
    questions: Annotated[list[GuidedQuestion], Field(min_length=1)]

    @field_validator("questions")
    @classmethod
    def distinct_ids(cls, questions: list[GuidedQuestion]) -> list[GuidedQuestion]:
        if len({question.id for question in questions}) != len(questions):
            raise ValueError("Question IDs must be unique within a quiz.")
        return questions


class QuestionVerdict(BaseModel):
    correct: bool
    correct_choice_index: ChoiceIndex
    explanation: str
    evidence: str


class QuizRecord(BaseModel):
    quiz_id: str
    article_id: str
    goal_prompt: str
    questions: list[QuestionPrompt]
    total: int
    created_at: float
    answers: dict[str, ChoiceIndex] | None
    score: int | None
    submitted_at: float | None
    verdicts: dict[str, QuestionVerdict] | None
    mode: Literal["guided"]
    completed: bool
    completion_summary: str | None


class ChatMessage(BaseModel):
    message_id: str
    article_id: str
    role: Literal["user", "assistant"]
    content: str
    quoted_text: str | None
    created_at: float


class ArticleWorkspace(BaseModel):
    document: LanguageDocument
    article: LanguageArticle
    quiz: QuizRecord | None
    chat: list[ChatMessage]
    immersive_translation: ImmersiveTranslation | None
    translation_progress: ArticleTranslationProgress | None = None
    translation_allowed: bool = True
    analysis_allowed: bool = True
    quiz_allowed: bool = True


class ReadingConflict(ValueError):
    """A persisted attempt or conversation changed in another request."""


class MissingRecord(LookupError):
    """The requested resource is absent from this workspace."""


class ModelUnavailable(RuntimeError):
    """The configured model could not produce a usable answer."""
