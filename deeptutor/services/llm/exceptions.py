"""
LLM Service Exceptions
======================

Custom exception classes for the LLM service.
Provides a consistent exception hierarchy for better error handling.
Maintains parity with upstream dev branch.
"""


class LLMError(Exception):
    """Base exception for all LLM-related errors."""

    # Any mapped failure can interrupt a stream after a delta reached the reader.
    partial_response: bool = False
    # Finished copy for the reader. ``str(exc)`` adds provider and status
    # prefixes for logs, which this sentence already states.
    user_message: str = ""
    # Structured facts about a provider failure that are safe to show.
    provider_failure: dict[str, object] | None = None

    def __init__(
        self,
        message: str,
        details: dict[str, object] | None = None,
        provider: str | None = None,
    ):
        super().__init__(message)
        self.message = message
        self.details = details or {}
        self.provider = provider

    def __str__(self) -> str:
        provider_prefix = f"[{self.provider}] " if self.provider else ""
        if self.details:
            return f"{provider_prefix}{self.message} (details: {self.details})"
        return f"{provider_prefix}{self.message}"


class LLMConfigError(LLMError):
    """Raised when there's an error in LLM configuration."""

    pass


class LLMProviderError(LLMError):
    """Raised when there's an error with the LLM provider."""

    pass


class LLMReasoningBudgetExhausted(LLMProviderError):
    """The model exhausted its output budget while producing only reasoning."""

    error_code = "reasoning_budget_exhausted"
    retryable = True

    def __init__(self, message: str, *, diagnostics: dict[str, object] | None = None):
        super().__init__(message)
        self.diagnostics = diagnostics or {}


class LLMChatGPTPlanUsageLimit(LLMProviderError):
    """The user must review their ChatGPT plan or connected app limits."""

    error_code = "chatgpt_plan_usage_limit"
    retryable = False


class LLMChatGPTPlanLoginRequired(LLMProviderError):
    """A confirmed credential failure needs a fresh sign-in."""

    error_code = "chatgpt_plan_login_required"
    retryable = False


class LLMProviderTransportError(LLMProviderError):
    """A retryable provider connection or response-stream failure."""

    error_code = "provider_transport"
    retryable = True

    def __init__(self, message: str, *, partial_response: bool = False):
        super().__init__(message)
        self.partial_response = partial_response


class LLMCircuitBreakerError(LLMError):
    """Raised when circuit breaker blocks LLM execution."""

    pass


class LLMOperationPaused(LLMProviderTransportError):
    """An uncertain operation must not be replaced by an automatic retry."""

    error_code = "provider_operation_paused"
    retryable = False

    def __init__(self, reason: str):
        super().__init__(
            f"Provider operation paused: {reason}. No replacement was submitted; "
            "the remote operation may still be running.",
            partial_response=True,
        )


class LLMAPIError(LLMError):
    """
    Raised when an API call to an LLM provider fails.
    Standardizes status_code and provider name.
    """

    def __init__(
        self,
        message: str,
        status_code: int | None = None,
        provider: str | None = None,
        details: dict[str, object] | None = None,
    ):
        super().__init__(message, details, provider)
        self.status_code = status_code

    def __str__(self) -> str:
        parts = []
        if self.provider:
            parts.append(f"[{self.provider}]")
        if self.status_code:
            parts.append(f"HTTP {self.status_code}")
        parts.append(self.message)
        return " ".join(parts)


class LLMTimeoutError(LLMAPIError):
    """Raised when an API call times out."""

    def __init__(
        self,
        message: str = "Request timed out",
        timeout: float | None = None,
        provider: str | None = None,
    ):
        super().__init__(message, status_code=408, provider=provider)
        self.timeout = timeout


class LLMRateLimitError(LLMAPIError):
    """Raised when rate limited by the API."""

    def __init__(
        self,
        message: str = "Rate limit exceeded",
        retry_after: float | None = None,
        provider: str | None = None,
    ):
        super().__init__(message, status_code=429, provider=provider)
        self.retry_after = retry_after


class LLMAuthenticationError(LLMAPIError):
    """Raised when authentication fails (invalid API key, etc.)."""

    def __init__(
        self,
        message: str = "Authentication failed",
        provider: str | None = None,
    ):
        super().__init__(message, status_code=401, provider=provider)


class LLMModelNotFoundError(LLMAPIError):
    """Raised when the requested model is not found."""

    def __init__(
        self,
        message: str = "Model not found",
        model: str | None = None,
        provider: str | None = None,
    ):
        super().__init__(message, status_code=404, provider=provider)
        self.model = model


class LLMParseError(LLMError):
    """Raised when parsing LLM output fails."""

    def __init__(
        self,
        message: str = "Failed to parse LLM output",
        provider: str | None = None,
        details: dict[str, object] | None = None,
    ):
        super().__init__(message, details=details, provider=provider)


# Multi-provider specific aliases for mapping rules
class ProviderQuotaExceededError(LLMRateLimitError):
    pass


class ProviderContextWindowError(LLMAPIError):
    pass


__all__ = [
    "LLMError",
    "LLMConfigError",
    "LLMProviderError",
    "LLMProviderTransportError",
    "LLMReasoningBudgetExhausted",
    "LLMCircuitBreakerError",
    "LLMAPIError",
    "LLMTimeoutError",
    "LLMRateLimitError",
    "LLMAuthenticationError",
    "LLMModelNotFoundError",
    "LLMParseError",
    "ProviderQuotaExceededError",
    "ProviderContextWindowError",
]
