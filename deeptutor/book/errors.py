"""Lightweight public exceptions for the Book runtime."""


class BookPausedError(RuntimeError):
    """Raised when a paused book rejects compilation work."""


class SpineSynthesisError(RuntimeError):
    """No usable chapter spine could be built from the model's output.

    Structured calls fail open in several ways that all look like an answer:
    a capped stream is discarded, malformed JSON is dropped, or the payload
    has no chapters. Saving the old one-chapter "Overview" placeholder in
    that case turns a failed generation into a successful-looking
    ``spine_ready`` book. Callers must surface this instead.
    """


__all__ = ["BookPausedError", "SpineSynthesisError"]
