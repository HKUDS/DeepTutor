"""
Configuration Settings for DeepTutor

Environment Variables:
    LLM_RETRY__MAX_RETRIES: Retries of a background call, overriding
        "llm_task_max_retries" in the system settings (default: 8)
    LLM_RETRY__BASE_DELAY: Base delay between retries in seconds (default: 5.0)
    LLM_RETRY__EXPONENTIAL_BACKOFF: Whether to use exponential backoff (default: True)

    DEEPTUTOR_LIMITS__TOPIC_GENERATION__MAX_SOURCES: Sources a generated
        Mastery Path route may read (default: 16)
    DEEPTUTOR_LIMITS__TOPIC_GENERATION__MAX_SOURCE_EXCERPT: Characters kept
        from one source (default: 4000)
    DEEPTUTOR_LIMITS__TOPIC_GENERATION__MAX_SOURCE_TOTAL: Total characters the
        route's sources may occupy (default: 24000)
    DEEPTUTOR_LIMITS__TOPIC_GENERATION__MAX_KB_DOCUMENTS: Documents named per
        knowledge base when the model is shown its inventory (default: 60)

Examples:
    export LLM_RETRY__MAX_RETRIES=5
    export LLM_RETRY__BASE_DELAY=2.0
    export LLM_RETRY__EXPONENTIAL_BACKOFF=false
    export DEEPTUTOR_LIMITS__TOPIC_GENERATION__MAX_SOURCES=64
"""

from pydantic import BaseModel, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class LLMRetryConfig(BaseModel):
    base_delay: float = Field(default=5.0, description="Base delay between retries in seconds")
    exponential_backoff: bool = Field(
        default=True, description="Whether to use exponential backoff"
    )


class Settings(BaseSettings):
    # LLM retry configuration
    retry: LLMRetryConfig = Field(default_factory=LLMRetryConfig)

    # Deprecated: use retry instead
    @property
    def llm_retry(self):
        import warnings

        warnings.warn(
            "settings.llm_retry is deprecated, use settings.retry instead",
            DeprecationWarning,
            stacklevel=2,
        )
        return self.retry

    model_config = SettingsConfigDict(
        env_prefix="LLM_",
        env_nested_delimiter="__",
    )


class TopicGenerationLimits(BaseModel):
    """How much material one Mastery Path route generation may read.

    These are volume caps, not prompt shaping: raising them widens what a route
    can be built from, and the defaults are the values the code hardcoded before
    they became configurable.
    """

    max_sources: int = Field(default=16, ge=1, description="Sources read when generating a route")
    max_source_excerpt: int = Field(
        default=4_000, ge=1, description="Characters kept from a single source"
    )
    max_source_total: int = Field(
        default=24_000, ge=1, description="Characters all of a route's sources may occupy"
    )
    max_kb_documents: int = Field(
        default=60,
        ge=1,
        description=(
            "Documents named per knowledge base. A route has to be able to account for"
            " every file, which means seeing the list, but a large library would"
            " otherwise crowd out the excerpts."
        ),
    )

    @model_validator(mode="after")
    def _excerpt_fits_within_total(self) -> "TopicGenerationLimits":
        if self.max_source_excerpt > self.max_source_total:
            raise ValueError(
                "max_source_excerpt must not exceed max_source_total"
                f" ({self.max_source_excerpt} > {self.max_source_total})"
            )
        return self


class TopicMaterialLimits(BaseModel):
    """Text indexed for tutoring, independent of route generation."""

    max_chapter_chars: int = Field(default=24_000, ge=1)
    # Previously a 240k constant was declared but never applied. Leave the
    # shared total as the only whole-book ceiling unless configured.
    max_book_chars: int | None = Field(default=None, ge=1)
    max_notebook_chars: int = Field(default=120_000, ge=1)
    max_total_chars: int = Field(default=600_000, ge=1)
    max_chapters_per_book: int = Field(default=40, ge=1)


class BookInputLimits(BaseModel):
    """Reference count and text budget per source group for book creation."""

    max_source_refs: int = Field(default=32, ge=1)
    max_source_chars: int = Field(default=80_000, ge=1)


class BookEvidenceLimits(BaseModel):
    """Source text kept by exploration and passed to each writing stage."""

    record_chunk_chars: int = Field(default=3000, ge=1)
    max_report_chunks: int = Field(default=96, ge=1)
    kb_chunk_chars: int = Field(default=1200, ge=1)
    summary_chunks: int = Field(default=24, ge=1)
    summary_chunk_chars: int = Field(default=320, ge=1)
    spine_chunks: int = Field(default=18, ge=1)
    spine_chunk_chars: int = Field(default=280, ge=1)
    section_outline_chars: int = Field(default=1800, ge=1)
    section_chunks: int = Field(default=8, ge=1)
    subsection_chunks: int = Field(default=3, ge=1)
    subsection_chunk_chars: int = Field(default=320, ge=1)


class LimitsSettings(BaseSettings):
    topic_materials: TopicMaterialLimits = Field(default_factory=TopicMaterialLimits)
    book_evidence: BookEvidenceLimits = Field(default_factory=BookEvidenceLimits)
    book_inputs: BookInputLimits = Field(default_factory=BookInputLimits)

    # The `DEEPTUTOR_LIMITS__` prefix, not a bare `DEEPTUTOR_`, is what makes the
    # nested name read DEEPTUTOR_LIMITS__TOPIC_GENERATION__MAX_SOURCES:
    # pydantic-settings builds env names from prefix + field path, and "limits"
    # is the namespace itself rather than a field of it.
    topic_generation: TopicGenerationLimits = Field(default_factory=TopicGenerationLimits)

    model_config = SettingsConfigDict(
        env_prefix="DEEPTUTOR_LIMITS__",
        env_nested_delimiter="__",
    )


# Global settings instance
settings = Settings()
# Global source-limit instance
limits = LimitsSettings()
