"""Pydantic request/response schemas for the listening module."""

from typing import Annotated, Literal, Self

from pydantic import BaseModel, Field, NonNegativeInt, model_validator

from deeptutor.services.listening_speech import ListeningSpeechAnalysis


class ImportLink(BaseModel):
    url: str = Field(min_length=1, max_length=2048)


class ListeningCaptionRequest(ImportLink):
    session_id: str | None = None


class ListeningSource(BaseModel):
    provider: Literal["youtube", "bilibili"]
    video_id: str
    page: int = 1
    start_seconds: float = 0
    original_url: str


class ListeningAudioLink(BaseModel):
    provider: Literal["audio-link"] = "audio-link"
    name: str
    url: str


class ListeningLocalMedia(BaseModel):
    provider: Literal["local"] = "local"
    kind: Literal["audio", "video"]
    name: str
    media_type: str
    attachment_id: str


ListeningMedia = Annotated[
    ListeningSource | ListeningAudioLink | ListeningLocalMedia, Field(discriminator="provider")
]


class ListeningSession(BaseModel):
    session_id: str
    media: ListeningMedia


class CaptionCue(BaseModel):
    start_seconds: float
    text: str
    end_seconds: float | None = None


class ListeningCaptions(BaseModel):
    language: str = ""
    cues: list[CaptionCue] = Field(default_factory=list)


class ImportedCaptionCue(CaptionCue):
    start_seconds: float = Field(ge=0, allow_inf_nan=False)
    end_seconds: float = Field(gt=0, allow_inf_nan=False)
    text: str = Field(min_length=1)

    @model_validator(mode="after")
    def validate_time_range(self) -> Self:
        if self.end_seconds <= self.start_seconds:
            raise ValueError("A caption must end after it starts")
        return self


class ListeningCaptionTrack(BaseModel):
    name: str = Field(max_length=255, pattern=r"(?i)\.(vtt|srt)$")
    cues: list[ImportedCaptionCue] = Field(min_length=1)
    offset_seconds: float = Field(default=0, ge=-3600, le=3600, allow_inf_nan=False)


class AnalyzeListeningSpeechRequest(BaseModel):
    sentence: str = Field(min_length=1, max_length=1000)
    previous_sentences: list[str] = Field(default_factory=list, max_length=2)
    next_sentences: list[str] = Field(default_factory=list, max_length=2)
    language: str = Field(default="zh", max_length=32)
    force: bool = False


class ListeningSpeechAnalysisMap(BaseModel):
    analyses: dict[str, ListeningSpeechAnalysis] = Field(default_factory=dict)


class ListeningSpeechAnalysisResult(BaseModel):
    key: str
    analysis: ListeningSpeechAnalysis
    cached: bool = False


class ListeningTranslationMap(BaseModel):
    translations: dict[str, str] = Field(default_factory=dict)
    active: bool = False
    completed: int = 0
    total: int = 0


class TranslateListeningCaptionsRequest(BaseModel):
    sentences: list[str] = Field(min_length=1, max_length=2000)
    target_language: str = Field(default="zh", max_length=32)
    force: bool = False


class TranscribeListeningCaptionsRequest(BaseModel):
    language: str | None = Field(default=None, max_length=32)


class ListeningTranscriptionStatus(BaseModel):
    active: bool = False
    stage: Literal["idle", "downloading", "extracting", "transcribing"] = "idle"
    completed: int = 0
    total: int = 0


class DictationAttempt(BaseModel):
    draft: str = Field(max_length=16384)
    slots: list[Annotated[str, Field(max_length=256)]] | None = Field(default=None, max_length=2000)
    checked: str | None = Field(default=None, max_length=16384)
    score: int | None = Field(default=None, ge=0, le=100)
    first_score: int | None = Field(default=None, ge=0, le=100)
    attempts: int = Field(ge=0)
    replays: int = Field(ge=0)
    revealed: bool


class DictationProgress(BaseModel):
    track: str = Field(min_length=1, max_length=100)
    current: int = Field(ge=0)
    rows: dict[NonNegativeInt, DictationAttempt] = Field(max_length=50000)
