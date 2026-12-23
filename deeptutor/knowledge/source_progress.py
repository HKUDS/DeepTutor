"""Aggregate source and provider progress without completing the parent task."""

from __future__ import annotations

from contextvars import ContextVar
from time import monotonic

from deeptutor.knowledge.progress_tracker import ProgressStage, ProgressTracker


class SourceProgress:
    """One source owns a slice of the batch. Only the batch emits terminal events."""

    def __init__(self, tracker: ProgressTracker, position: int, count: int, label: str):
        self.tracker = tracker
        self.task_id = tracker.task_id
        self.position = position
        self.count = count
        self.label = label
        self.indexed_count = 0
        self.percent = 0
        self.last_phase = ""
        self.last_write = 0.0
        self.last_current = 0

    def report(self, phase: str, current: int = 0, total: int = 0):
        start, end, key = PHASES[phase]
        now = monotonic()
        # A crawl can discover more pages. Its limit is not a known total.
        fraction = min(1, current / total) if total else 0
        if phase == "crawl":
            fraction = current / (current + 10)
        if (
            phase == self.last_phase
            and self.last_current
            and current != total
            and now - self.last_write < 0.3
        ):
            return
        self.last_phase, self.last_write, self.last_current = phase, now, current
        self.percent = max(self.percent, int(start + fraction * (end - start)))
        self.tracker.update(
            ProgressStage.PROCESSING_DOCUMENTS,
            message_key=key,
            message_params={"source": self.label, "current": current, "total": total},
            current=self.position * 100 + self.percent,
            total=self.count * 100,
        )

    def indexing(self, current: int, total: int):
        self.report("index", current, total)

    def update(self, stage, *, current=0, total=0, **kwargs):
        """DocumentAdder reports per-file and embedding batch counts."""
        self.indexing(current, total)


PHASES = {
    "start": (1, 1, "Checking {{source}}"),
    "download": (10, 60, "{{source}} · Downloaded {{current}}/{{total}} files"),
    "crawl": (5, 48, "{{source}} · Crawled {{current}} pages"),
    "save": (48, 60, "{{source}} · Saved {{current}}/{{total}} pages"),
    "prepare": (60, 60, "{{source}} · Preparing documents for indexing"),
    "chunk": (65, 65, "{{source}} · Splitting documents into chunks"),
    "index": (65, 95, "{{source}} · Indexing {{current}}/{{total}}"),
    "finish": (99, 99, "{{source}} · Finalizing sync"),
}

# Optional and scoped to one sync invocation, including asyncio.to_thread calls.
# Scheduled runs and CLI callers keep their standalone progress lifecycle.
active_source: ContextVar[SourceProgress | None] = ContextVar("active_source", default=None)


def report_source(phase: str, current: int = 0, total: int = 0):
    observer = active_source.get()
    if observer is not None:
        observer.report(phase, current, total)
