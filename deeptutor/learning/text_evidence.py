"""Bounded, verbatim evidence from the Markdown and text documents in a mixed lesson."""

from __future__ import annotations

from collections.abc import Iterator
import hashlib
from pathlib import Path
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from deeptutor.knowledge.manifest import iter_kb_documents
from deeptutor.services.rag.source_pages import SourcePageError

TEXT_EXTENSIONS = frozenset({".md", ".markdown", ".txt"})
_MAX_FILE_BYTES = 1024 * 1024
_MAX_TOTAL_BYTES = 8 * _MAX_FILE_BYTES
_MAX_DOCUMENTS = 128
_PASSAGE_CHARS = 2400
_PASSAGE_STEP = 2000
_TERMS = re.compile(r"[\u3400-\u9fff]+|[^\W_]+", re.UNICODE)
_HAN = re.compile(r"[\u3400-\u9fff]")


class TextReadLimitExceeded(SourcePageError):
    """The selected document cannot fit in the bounded text read."""


class TextSourceRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["text"] = "text"
    kb_ref: str
    document_key: str
    source_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    start: int = Field(ge=0)
    end: int = Field(gt=0)


def _read_document(kb_ref: str, key: str, limit: int = _MAX_FILE_BYTES) -> tuple[str, bytes]:
    from deeptutor.multi_user.knowledge_access import resolve_kb_document_path

    path = resolve_kb_document_path(kb_ref, key)
    if (
        path is None
        or Path(key).suffix.lower() not in TEXT_EXTENSIONS
        or path.suffix.lower() not in TEXT_EXTENSIONS
    ):
        raise SourcePageError("The selected text document is unavailable or access was revoked.")
    try:
        with path.open("rb") as handle:
            data = handle.read(limit + 1)
        if len(data) > limit:
            raise TextReadLimitExceeded("The selected text document exceeds the lesson read limit.")
        text = data.decode("utf-8-sig")
    except (OSError, UnicodeError) as exc:
        raise SourcePageError("The selected text document could not be read as UTF-8.") from exc
    if "\x00" in text:
        raise SourcePageError("The selected text document contains binary data.")
    return text, data


def validate_text_passage(ref: TextSourceRef, entry: dict[str, Any]) -> None:
    text, data = _read_document(ref.kb_ref, ref.document_key)
    passage = entry.get("text")
    quote = entry.get("quote", "")
    if (
        hashlib.sha256(data).hexdigest() != ref.source_digest
        or not ref.start < ref.end <= len(text)
        or ref.end - ref.start > _PASSAGE_CHARS
        or not isinstance(passage, str)
        or not passage.strip()
        or text[ref.start : ref.end] != passage
        or not isinstance(quote, str)
        or quote not in passage
    ):
        raise SourcePageError("The cited text passage has changed or no longer matches its source.")


def _terms(text: str) -> set[str]:
    tokens: set[str] = set()
    for word in _TERMS.findall(text.casefold()):
        if _HAN.fullmatch(word[:1]):
            tokens.update(word[i : i + 2] for i in range(max(1, len(word) - 1)))
        elif len(word) > 1:
            tokens.add(word)
    return tokens


def text_document_keys(kb_ref: str) -> Iterator[str]:
    from deeptutor.multi_user.knowledge_access import resolve_kb_document_root

    root = resolve_kb_document_root(kb_ref)
    if root is not None:
        for path in iter_kb_documents(root):
            if path.suffix.lower() in TEXT_EXTENSIONS:
                yield path.relative_to(root).as_posix()


def collect_text_passages(
    scope: dict[str, list[str] | None],
    *,
    skipped: dict[str, list[tuple[str, str]]] | None = None,
    inventory: list[tuple[str, str, str]] | None = None,
) -> list[tuple[dict[str, Any], set[str]]]:
    """Read selected originals once per preparation, including targeted retries."""
    passages: list[tuple[dict[str, Any], set[str]]] = []
    remaining = _MAX_TOTAL_BYTES
    documents_seen = 0
    for kb, selected in scope.items():
        keys = text_document_keys(kb) if selected is None else dict.fromkeys(selected)
        for key in keys:
            if Path(key).suffix.lower() not in TEXT_EXTENSIONS:
                continue
            if remaining <= 0 or documents_seen >= _MAX_DOCUMENTS:
                return passages
            documents_seen += 1
            try:
                text, data = _read_document(kb, key, min(remaining, _MAX_FILE_BYTES))
            except SourcePageError as exc:
                if skipped is None and selected is not None:
                    raise
                if skipped is not None:
                    reason = (
                        "oversized_text_documents"
                        if isinstance(exc, TextReadLimitExceeded)
                        else "unreadable_text_documents"
                    )
                    skipped.setdefault(reason, []).append((kb, key))
                continue
            remaining -= len(data)
            digest = hashlib.sha256(data).hexdigest()
            if inventory is not None:
                inventory.append((kb, key, digest))
            start = 0
            while start < len(text):
                end = min(start + _PASSAGE_CHARS, len(text))
                passage = text[start:end]
                terms = _terms(passage)
                if terms:
                    ref = TextSourceRef(
                        kb_ref=kb, document_key=key, source_digest=digest, start=start, end=end
                    )
                    passages.append(({"ref": ref.model_dump(), "text": passage}, terms))
                if end == len(text):
                    break
                start += _PASSAGE_STEP
    return passages


def match_text_passages(
    passages: list[tuple[dict[str, Any], set[str]]], query: str
) -> list[dict[str, Any]]:
    terms = _terms(query)
    scored = [(len(terms & tokens), entry) for entry, tokens in passages]
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [entry for score, entry in scored[:8] if score]
