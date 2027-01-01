"""Assessment values shared by producers, persistence, and the HTTP API."""

from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, field_validator

AssessmentSource = Literal[
    "deep_question", "mastery_path", "immersive_reading", "book", "partner_chat", "import", "manual"
]
QuestionOriginType = Literal["conversation", "external_import", "document_analysis", "manual"]
AssessmentType = Literal["quiz", "focus_check", "qualitative", "review"]
AssessmentResult = Literal["correct", "incorrect", "partial", "ungraded", "voided"]

ASSESSMENT_SOURCES = frozenset(get_args(AssessmentSource))
QUESTION_ORIGIN_TYPES = frozenset(get_args(QuestionOriginType))
ASSESSMENT_TYPES = frozenset(get_args(AssessmentType))
ASSESSMENT_RESULTS = frozenset(get_args(AssessmentResult))


VerdictResult = Literal["correct", "partial", "incorrect", "ungraded"]
# A provider verdict below this confidence is recorded as ``ungraded``.
FINAL_CONFIDENCE = 0.8


class Verdict(BaseModel):
    model_config = ConfigDict(extra="forbid")
    result: VerdictResult
    confidence: float = Field(ge=0, le=1)
    feedback: str = Field(min_length=1, max_length=2000)
    reference_answer: str = Field(default="", max_length=6000)
    # The single most important element still missing or wrong (#2364), so the
    # tutor can ask exactly for it instead of drifting into side questions.
    missing: str = ""

    @field_validator("missing", mode="before")
    @classmethod
    def _bounded_missing(cls, value):
        # Optional advisory text: never let its shape invalidate a verdict.
        return str(value or "").strip()[:1000]

    def receipt(self):
        final = self.result != "ungraded" and self.confidence >= FINAL_CONFIDENCE
        result = self.result if final else "ungraded"
        receipt = {
            "result": result,
            "final": final,
            "needs_clarification": not final,
            "is_correct": True if result == "correct" else False if result == "incorrect" else None,
            "feedback": self.feedback,
            "confidence": self.confidence,
            **({"reference_answer": self.reference_answer} if self.reference_answer else {}),
        }
        if self.missing.strip() and result != "correct":
            receipt["missing"] = self.missing.strip()
        return receipt
