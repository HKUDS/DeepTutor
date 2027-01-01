"""Answer with a failure the page can explain by its code."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from fastapi import HTTPException

from deeptutor.services.feedback import FeedbackError


@contextmanager
def explained() -> Iterator[None]:
    try:
        yield
    except FeedbackError as exc:
        raise HTTPException(
            status_code=exc.status, detail={"error_code": exc.code, "message": str(exc)}
        ) from exc


__all__ = ["explained"]
