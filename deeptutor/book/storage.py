"""
Book Storage
============

Per-book directory + per-page file persistence with atomic writes.

Layout (relative to ``data/user/workspace/book/``)::

    book_{book_id}/
    ├── manifest.json    # Book metadata
    ├── spine.json       # Spine
    ├── progress.json    # Progress
    ├── inputs.json      # Captured BookInputs
    ├── learning_captures.json  # Captured learning items
    ├── log.md           # Append-only operation log
    ├── pages/
    │   └── {page_id}.json
    └── assets/
        └── ...
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import re
import shutil
from typing import Any

from deeptutor.services.file_io import atomic_write_text as _atomic_write_text
from deeptutor.services.path_service import PathService, get_path_service

from .models import (
    Book,
    BookInputs,
    ChapterEvidence,
    ExplorationReport,
    LearningCapture,
    LearningCaptureStatus,
    Page,
    Progress,
    Spine,
    pages_in_reading_order,
)

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# Atomic JSON helpers
# ─────────────────────────────────────────────────────────────────────────────


def _atomic_write_json(path: Path, payload: Any) -> None:
    text = json.dumps(payload, ensure_ascii=False, indent=2, default=str)
    _atomic_write_text(path, text)


_SAFE_ID = re.compile(r"[^A-Za-z0-9_-]")


def _safe_book_id(book_id: str) -> str:
    """Validate a caller-supplied id before it becomes a directory name.

    Book ids arrive in request bodies and are used verbatim as directory names.
    Silently deleting invalid characters is unsafe because ``../bk_1`` would
    alias the real ``bk_1``. Reject invalid input instead.
    """
    value = (book_id or "").strip()
    if not value or _SAFE_ID.search(value):
        raise ValueError(f"Invalid book id: {book_id!r}")
    return value


def _safe_page_id(page_id: str) -> str:
    value = (page_id or "").strip()
    if not value or _SAFE_ID.search(value):
        raise ValueError(f"Invalid page id: {page_id!r}")
    return value


def _read_json(path: Path) -> Any | None:
    if not path.exists():
        return None
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning(f"Failed to read JSON {path}: {exc}")
        return None


# ─────────────────────────────────────────────────────────────────────────────
# Public API
# ─────────────────────────────────────────────────────────────────────────────


class BookStorage:
    """Wrapper around the on-disk book layout.

    Every method here is synchronous and every write goes through an atomic
    replace, and that is what keeps the read-modify-write helpers below (e.g.
    :meth:`upsert_learning_capture`) safe: DeepTutor serves from a single
    process, so a sync call from an ``async def`` route holds the event loop for
    its whole duration and cannot interleave with another request.

    That invariant is the thing to preserve. A read-modify-write helper must not
    ``await`` between its read and its write — and if this store ever moves to
    ``asyncio.to_thread`` or a multi-worker server, these helpers need real
    locking before it does. (There used to be an ``asyncio.Lock`` here that
    nothing ever acquired, which read as protection that was not present.)
    """

    def __init__(self, *, path_service: PathService | None = None) -> None:
        self._path_service = path_service

    @property
    def path_service(self) -> PathService:
        return self._path_service or get_path_service()

    # ── Path helpers ─────────────────────────────────────────────────────

    def book_root(self, book_id: str) -> Path:
        return self.path_service.get_book_root(_safe_book_id(book_id))

    def ensure_book_root(self, book_id: str) -> Path:
        return self.path_service.ensure_book_root(_safe_book_id(book_id))

    def list_book_ids(self) -> list[str]:
        root = self.path_service.get_book_dir()
        if not root.exists():
            return []
        ids = []
        for child in root.iterdir():
            if child.is_dir() and child.name.startswith("book_"):
                candidate = child.name[len("book_") :]
                try:
                    ids.append(_safe_book_id(candidate))
                except ValueError:
                    logger.warning("Skipping invalid book directory: %s", child)
        return ids

    def book_exists(self, book_id: str) -> bool:
        try:
            return self.book_root(book_id).exists()
        except ValueError:
            return False

    # ── Manifest ─────────────────────────────────────────────────────────

    def save_book(self, book: Book) -> None:
        book_id = _safe_book_id(book.id)
        self.ensure_book_root(book_id)
        _atomic_write_json(
            self.path_service.get_book_manifest_file(book_id), book.model_dump(mode="json")
        )

    def load_book(self, book_id: str) -> Book | None:
        try:
            path = self.path_service.get_book_manifest_file(_safe_book_id(book_id))
        except ValueError:
            return None
        data = _read_json(path)
        if data is None:
            return None
        try:
            return Book.model_validate(data)
        except Exception as exc:
            logger.warning(f"Failed to validate Book {book_id}: {exc}")
            return None

    # ── Inputs (immutable snapshot) ─────────────────────────────────────

    def save_inputs(self, book_id: str, inputs: BookInputs) -> None:
        book_id = _safe_book_id(book_id)
        self.ensure_book_root(book_id)
        _atomic_write_json(
            self.path_service.get_book_inputs_file(book_id), inputs.model_dump(mode="json")
        )

    def load_inputs(self, book_id: str) -> BookInputs | None:
        book_id = _safe_book_id(book_id)
        data = _read_json(self.path_service.get_book_inputs_file(book_id))
        if data is None:
            return None
        try:
            return BookInputs.model_validate(data)
        except Exception as exc:
            logger.warning(f"Failed to validate BookInputs {book_id}: {exc}")
            return None

    # ── Spine ────────────────────────────────────────────────────────────

    def save_spine(self, spine: Spine) -> None:
        book_id = _safe_book_id(spine.book_id)
        self.ensure_book_root(book_id)
        _atomic_write_json(
            self.path_service.get_book_spine_file(book_id),
            spine.model_dump(mode="json"),
        )

    def load_spine(self, book_id: str) -> Spine | None:
        book_id = _safe_book_id(book_id)
        data = _read_json(self.path_service.get_book_spine_file(book_id))
        if data is None:
            return None
        try:
            return Spine.model_validate(data)
        except Exception as exc:
            logger.warning(f"Failed to validate Spine {book_id}: {exc}")
            return None

    # ── Exploration report (Stage 2 — Source sweep) ────────────────────

    def _exploration_path(self, book_id: str) -> Path:
        return self.book_root(book_id) / "exploration.json"

    def save_exploration(self, book_id: str, report: ExplorationReport) -> None:
        self.ensure_book_root(book_id)
        report.book_id = report.book_id or book_id
        _atomic_write_json(self._exploration_path(book_id), report.model_dump(mode="json"))

    def load_exploration(self, book_id: str) -> ExplorationReport | None:
        data = _read_json(self._exploration_path(book_id))
        if data is None:
            return None
        try:
            return ExplorationReport.model_validate(data)
        except Exception as exc:
            logger.warning(f"Failed to validate ExplorationReport {book_id}: {exc}")
            return None

    # ── Chapter evidence (post-spine, page-scoped source pack) ────────

    def _evidence_dir(self, book_id: str) -> Path:
        return self.book_root(book_id) / "evidence"

    def chapter_evidence_path(self, book_id: str, chapter_id: str) -> Path:
        return self._evidence_dir(book_id) / f"{_safe_book_id(chapter_id)}.json"

    def save_chapter_evidence(self, evidence: ChapterEvidence) -> None:
        book_id = _safe_book_id(evidence.book_id)
        path = self.chapter_evidence_path(book_id, evidence.chapter_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write_json(path, evidence.model_dump(mode="json"))

    def load_chapter_evidence(self, book_id: str, chapter_id: str) -> ChapterEvidence | None:
        try:
            path = self.chapter_evidence_path(_safe_book_id(book_id), chapter_id)
        except ValueError:
            return None
        data = _read_json(path)
        if data is None:
            return None
        try:
            return ChapterEvidence.model_validate(data)
        except Exception as exc:
            logger.warning(f"Failed to validate ChapterEvidence {path}: {exc}")
            return None

    # ── Progress ─────────────────────────────────────────────────────────

    def save_progress(self, progress: Progress) -> None:
        book_id = _safe_book_id(progress.book_id)
        self.ensure_book_root(book_id)
        _atomic_write_json(
            self.path_service.get_book_progress_file(book_id),
            progress.model_dump(mode="json"),
        )

    # ── Learning Captures ───────────────────────────────────────────────

    def get_learning_captures_path(self, book_id: str) -> Path:
        return self.path_service.get_book_learning_captures_file(_safe_book_id(book_id))

    def _sort_captures(self, captures: list[LearningCapture]) -> list[LearningCapture]:
        return sorted(captures, key=lambda c: c.updated_at, reverse=True)

    def load_learning_captures(
        self, book_id: str, *, status: LearningCaptureStatus | None = None
    ) -> list[LearningCapture]:
        data = _read_json(self.get_learning_captures_path(book_id))
        if not isinstance(data, list):
            return []

        captures: list[LearningCapture] = []
        for raw in data:
            if not isinstance(raw, dict):
                continue
            try:
                capture = LearningCapture.model_validate(raw)
            except Exception as exc:
                logger.warning("Failed to validate LearningCapture for %s: %s", book_id, exc)
                continue
            if status is not None and capture.status != status:
                continue
            captures.append(capture)

        return self._sort_captures(captures)

    def load_learning_capture(self, book_id: str, capture_id: str) -> LearningCapture | None:
        for capture in self.load_learning_captures(book_id):
            if capture.id == capture_id:
                return capture
        return None

    def save_learning_captures(self, book_id: str, captures: list[LearningCapture]) -> None:
        self.ensure_book_root(book_id)
        _atomic_write_json(
            self.get_learning_captures_path(book_id),
            [capture.model_dump(mode="json") for capture in self._sort_captures(captures)],
        )

    def upsert_learning_capture(self, capture: LearningCapture) -> None:
        captures = self.load_learning_captures(capture.book_id)
        updated = False
        for idx, existing in enumerate(captures):
            if existing.id == capture.id:
                captures[idx] = capture
                updated = True
                break
        if not updated:
            captures.append(capture)
        self.save_learning_captures(capture.book_id, captures)

    def load_progress(self, book_id: str) -> Progress | None:
        book_id = _safe_book_id(book_id)
        data = _read_json(self.path_service.get_book_progress_file(book_id))
        if data is None:
            return None
        try:
            return Progress.model_validate(data)
        except Exception as exc:
            logger.warning(f"Failed to validate Progress {book_id}: {exc}")
            return None

    # ── Pages ────────────────────────────────────────────────────────────

    def save_page(self, page: Page) -> None:
        book_id = _safe_book_id(page.book_id)
        page_id = _safe_page_id(page.id)
        self.ensure_book_root(book_id)
        _atomic_write_json(
            self.path_service.get_book_page_file(book_id, page_id),
            page.model_dump(mode="json"),
        )

    def load_page(self, book_id: str, page_id: str) -> Page | None:
        try:
            book_id = _safe_book_id(book_id)
            page_id = _safe_page_id(page_id)
        except ValueError:
            return None
        data = _read_json(self.path_service.get_book_page_file(book_id, page_id))
        if data is None:
            return None
        try:
            return Page.model_validate(data)
        except Exception as exc:
            logger.warning(f"Failed to validate Page {page_id}: {exc}")
            return None

    def list_pages(self, book_id: str) -> list[Page]:
        pages_dir = self.path_service.get_book_pages_dir(_safe_book_id(book_id))
        if not pages_dir.exists():
            return []
        result: list[Page] = []
        for child in pages_dir.iterdir():
            if child.suffix != ".json":
                continue
            data = _read_json(child)
            if data is None:
                continue
            try:
                result.append(Page.model_validate(data))
            except Exception as exc:
                logger.warning(f"Skipping invalid page file {child}: {exc}")
        return pages_in_reading_order(result, self.load_spine(book_id))

    def delete_page(self, book_id: str, page_id: str) -> bool:
        try:
            path = self.path_service.get_book_page_file(
                _safe_book_id(book_id), _safe_page_id(page_id)
            )
        except ValueError:
            return False
        if path.exists():
            path.unlink()
            return True
        return False

    # ── Log (append-only) ────────────────────────────────────────────────

    def append_log(self, book_id: str, message: str, *, op: str = "info") -> None:
        path = self.path_service.get_book_log_file(_safe_book_id(book_id))
        path.parent.mkdir(parents=True, exist_ok=True)
        ts = datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")
        line = f"- `{ts}Z` **{op}** — {message.strip()}\n"
        with open(path, "a", encoding="utf-8") as f:
            f.write(line)

    # ── Delete ───────────────────────────────────────────────────────────

    def delete_book(self, book_id: str) -> bool:
        root = self.book_root(book_id)
        if not root.exists():
            return False
        shutil.rmtree(root, ignore_errors=True)
        return not root.exists()


_storages: dict[str, BookStorage] = {}


def get_book_storage() -> BookStorage:
    key = str(get_path_service().workspace_root.resolve())
    if key not in _storages:
        _storages[key] = BookStorage()
    return _storages[key]


__all__ = ["BookStorage", "get_book_storage"]
