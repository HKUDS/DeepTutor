"""Zero-embedding SQLite FTS5 lexical and passage-position store for SAG2.

Indexes Markdown, plain text, PDF, DOCX, PPTX, and XLSX files in milliseconds
with zero embedding or LLM calls at ingest time. Uses a mixed CJK + LaTeX +
alphanumeric tokenizer so Chinese STEM handouts, English grammar notes, and
formula tokens remain directly searchable via BM25.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import logging
from pathlib import Path
import re
import sqlite3
from typing import Any
import zipfile

from defusedxml import ElementTree as SafeET

from deeptutor.services.file_io import atomic_write_text

from .config import PROVIDER

logger = logging.getLogger(__name__)

DB_FILENAME = "sag2_index.sqlite3"
MANIFEST_FILENAME = "sag2_manifest.json"
SCHEMA_VERSION = 1

SUPPORTED_TEXT_EXTENSIONS = frozenset({".md", ".markdown", ".mdx", ".txt", ".rst", ".csv", ".tsv"})
SUPPORTED_EXTENSIONS = SUPPORTED_TEXT_EXTENSIONS | frozenset({".pdf", ".docx", ".pptx", ".xlsx"})

_LATEX_CMD_RE = re.compile(r"\\[A-Za-z]+")
_WORD_RE = re.compile(r"[A-Za-z0-9_]+(?:[-'][A-Za-z0-9_]+)*")
_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")

_SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;

CREATE TABLE IF NOT EXISTS sag2_documents (
    document_key TEXT PRIMARY KEY,
    file_name TEXT NOT NULL,
    file_path TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    file_size INTEGER NOT NULL,
    mtime REAL NOT NULL,
    passage_count INTEGER NOT NULL DEFAULT 0,
    indexed_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sag2_passages (
    passage_id INTEGER PRIMARY KEY AUTOINCREMENT,
    document_key TEXT NOT NULL,
    file_name TEXT NOT NULL,
    locator TEXT NOT NULL,
    passage_index INTEGER NOT NULL,
    content TEXT NOT NULL,
    tokenized TEXT NOT NULL,
    FOREIGN KEY(document_key) REFERENCES sag2_documents(document_key) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_sag2_passages_doc ON sag2_passages(document_key);

CREATE VIRTUAL TABLE IF NOT EXISTS sag2_passages_fts USING fts5(
    tokenized,
    content='sag2_passages',
    content_rowid='passage_id',
    tokenize='unicode61 remove_diacritics 0'
);

CREATE TRIGGER IF NOT EXISTS sag2_passages_ai AFTER INSERT ON sag2_passages BEGIN
    INSERT INTO sag2_passages_fts(rowid, tokenized) VALUES (new.passage_id, new.tokenized);
END;

CREATE TRIGGER IF NOT EXISTS sag2_passages_ad AFTER DELETE ON sag2_passages BEGIN
    INSERT INTO sag2_passages_fts(sag2_passages_fts, rowid, tokenized)
    VALUES ('delete', old.passage_id, old.tokenized);
END;

CREATE TRIGGER IF NOT EXISTS sag2_passages_au AFTER UPDATE ON sag2_passages BEGIN
    INSERT INTO sag2_passages_fts(sag2_passages_fts, rowid, tokenized)
    VALUES ('delete', old.passage_id, old.tokenized);
    INSERT INTO sag2_passages_fts(rowid, tokenized) VALUES (new.passage_id, new.tokenized);
END;
"""


@dataclass(frozen=True)
class PassageHit:
    """One ranked passage candidate returned from the SAG2 lexical store."""

    passage_id: int
    document_key: str
    file_name: str
    locator: str
    content: str
    bm25_score: float
    hop: int = 1

    def to_source_dict(self, *, judge_score: float | None = None) -> dict[str, Any]:
        return {
            "passage_id": self.passage_id,
            "document_key": self.document_key,
            "file_name": self.file_name,
            "locator": self.locator,
            "content": self.content,
            "score": round(judge_score if judge_score is not None else self.bm25_score, 4),
            "bm25_score": round(self.bm25_score, 4),
            "hop": self.hop,
        }


def tokenize_for_fts(text: str) -> str:
    """Tokenize mixed English, LaTeX commands, numbers, and CJK unigrams/bigrams."""
    if not text:
        return ""
    tokens: list[str] = []
    for match in _LATEX_CMD_RE.finditer(text):
        cmd = match.group(0).lstrip("\\").lower()
        if cmd:
            tokens.append(f"tex_{cmd}")
            tokens.append(cmd)
    for match in _WORD_RE.finditer(text):
        word = match.group(0).lower()
        if word:
            tokens.append(word)
    for match in _CJK_RUN_RE.finditer(text):
        run = match.group(0)
        length = len(run)
        for idx, ch in enumerate(run):
            tokens.append(ch)
            if idx + 1 < length:
                tokens.append(run[idx : idx + 2])
    return " ".join(tokens)


def build_fts_query(query: str, *, max_terms: int = 24) -> str:
    """Build a safe FTS5 OR-query from mixed-language text without syntax errors."""
    raw_tokens = tokenize_for_fts(query).split()
    seen: set[str] = set()
    ordered: list[str] = []
    # Prefer longer/bigram/alphanumeric terms over single-character CJK noise first.
    for tok in sorted(raw_tokens, key=lambda item: (-len(item), raw_tokens.index(item))):
        if tok in seen or not tok:
            continue
        seen.add(tok)
        ordered.append(tok)
        if len(ordered) >= max_terms:
            break
    if not ordered:
        return ""
    escaped = ['"' + tok.replace('"', "") + '"' for tok in ordered]
    return " OR ".join(escaped)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _split_passages(
    text: str,
    *,
    locator: str,
    passage_chars: int = 900,
    passage_overlap: int = 120,
) -> list[tuple[str, str]]:
    cleaned = text.strip()
    if not cleaned:
        return []
    if len(cleaned) <= passage_chars:
        return [(locator, cleaned)]
    step = max(100, passage_chars - passage_overlap)
    chunks: list[tuple[str, str]] = []
    start = 0
    part = 1
    while start < len(cleaned):
        segment = cleaned[start : start + passage_chars].strip()
        if segment:
            chunks.append((f"{locator}#part-{part}", segment))
            part += 1
        if start + passage_chars >= len(cleaned):
            break
        start += step
    return chunks


def extract_document_sections(path: Path) -> list[tuple[str, str]]:
    """Extract ``(locator, text)`` sections from a supported file with zero LLM calls."""
    suffix = path.suffix.lower()
    if suffix in SUPPORTED_TEXT_EXTENSIONS:
        raw = path.read_text(encoding="utf-8", errors="replace")
        return _extract_markdown_sections(raw, default_locator=path.name)
    if suffix == ".pdf":
        return _extract_pdf_sections(path)
    if suffix == ".docx":
        return _extract_docx_sections(path)
    if suffix == ".pptx":
        return _extract_pptx_sections(path)
    if suffix == ".xlsx":
        return _extract_xlsx_sections(path)
    return []


def _extract_markdown_sections(text: str, *, default_locator: str) -> list[tuple[str, str]]:
    sections: list[tuple[str, str]] = []
    current_heading = default_locator
    buf: list[str] = []
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            if buf:
                body = "\n".join(buf).strip()
                if body:
                    sections.append((current_heading, body))
                buf = []
            current_heading = line.lstrip("# ").strip() or default_locator
        buf.append(line)
    if buf:
        body = "\n".join(buf).strip()
        if body:
            sections.append((current_heading, body))
    return sections


def _extract_pdf_sections(path: Path) -> list[tuple[str, str]]:
    sections: list[tuple[str, str]] = []
    try:
        import pymupdf  # type: ignore[import-not-found]

        with pymupdf.open(path) as pdf:
            for idx, page in enumerate(pdf, start=1):
                txt = (page.get_text("text") or "").strip()
                if txt:
                    sections.append((f"page-{idx}", txt))
        return sections
    except Exception:
        pass
    try:
        from pypdf import PdfReader  # type: ignore[import-not-found]

        reader = PdfReader(str(path))
        for idx, page in enumerate(reader.pages, start=1):
            txt = (page.extract_text() or "").strip()
            if txt:
                sections.append((f"page-{idx}", txt))
    except Exception as exc:
        logger.warning("SAG2 could not extract text from PDF %s: %s", path.name, exc)
    return sections


def _extract_docx_sections(path: Path) -> list[tuple[str, str]]:
    try:
        from docx import Document  # type: ignore[import-not-found]

        doc = Document(str(path))
        lines: list[str] = []
        for para in doc.paragraphs:
            text = para.text.strip()
            if text:
                lines.append(text)
        for table in doc.tables:
            for row in table.rows:
                cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
                if cells:
                    lines.append(" | ".join(cells))
        joined = "\n".join(lines).strip()
        return [("docx-body", joined)] if joined else []
    except Exception as exc:
        logger.warning("SAG2 could not extract text from DOCX %s: %s", path.name, exc)
        return []


def _extract_pptx_sections(path: Path) -> list[tuple[str, str]]:
    sections: list[tuple[str, str]] = []
    try:
        with zipfile.ZipFile(path, "r") as zf:

            def _slide_sort_key(name: str) -> tuple[int, str]:
                match = re.search(r"slide(\d+)\.xml$", name)
                return (int(match.group(1)) if match else 10**9, name)

            slide_names = sorted(
                (
                    name
                    for name in zf.namelist()
                    if name.startswith("ppt/slides/slide") and name.endswith(".xml")
                ),
                key=_slide_sort_key,
            )
            for idx, slide_name in enumerate(slide_names, start=1):
                xml_bytes = zf.read(slide_name)
                root = SafeET.fromstring(xml_bytes)
                texts = [
                    node.text.strip()
                    for node in root.iter()
                    if node.tag.endswith("}t") and node.text and node.text.strip()
                ]
                if texts:
                    sections.append((f"slide-{idx}", "\n".join(texts)))
    except Exception as exc:
        logger.warning("SAG2 could not extract text from PPTX %s: %s", path.name, exc)
    return sections


def _extract_xlsx_sections(path: Path) -> list[tuple[str, str]]:
    sections: list[tuple[str, str]] = []
    try:
        import openpyxl  # type: ignore[import-not-found]

        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        try:
            for sheet in wb.worksheets:
                rows: list[str] = []
                for row in sheet.iter_rows(values_only=True):
                    vals = [
                        str(cell).strip() for cell in row if cell is not None and str(cell).strip()
                    ]
                    if vals:
                        rows.append(" | ".join(vals))
                if rows:
                    sections.append((f"sheet:{sheet.title}", "\n".join(rows)))
        finally:
            wb.close()
    except Exception as exc:
        logger.warning("SAG2 could not extract text from XLSX %s: %s", path.name, exc)
    return sections


class SAG2LexicalStore:
    """SQLite FTS5 lexical store backing a SAG2 knowledge base version."""

    def __init__(self, storage_dir: Path) -> None:
        self.storage_dir = Path(storage_dir)
        self.db_path = self.storage_dir / DB_FILENAME
        self.manifest_path = self.storage_dir / MANIFEST_FILENAME

    def _connect(self) -> sqlite3.Connection:
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.executescript(_SCHEMA_SQL)
        return conn

    def upsert_files(
        self,
        file_paths: Iterable[str | Path],
        *,
        passage_chars: int = 900,
        passage_overlap: int = 120,
        document_key_fn=None,
    ) -> dict[str, int]:
        """Incrementally index changed or new files and return counters."""
        indexed = 0
        skipped = 0
        now_iso = datetime.now(timezone.utc).isoformat()
        conn = self._connect()
        try:
            with conn:
                for raw_path in file_paths:
                    path = Path(raw_path).expanduser().resolve()
                    if not path.is_file() or path.suffix.lower() not in SUPPORTED_EXTENSIONS:
                        continue
                    stat = path.stat()
                    sha = _sha256_file(path)
                    doc_key = document_key_fn(path) if document_key_fn else path.name
                    existing = conn.execute(
                        "SELECT sha256, file_size FROM sag2_documents WHERE document_key = ?",
                        (doc_key,),
                    ).fetchone()
                    if (
                        existing
                        and existing["sha256"] == sha
                        and existing["file_size"] == stat.st_size
                    ):
                        skipped += 1
                        continue

                    sections = extract_document_sections(path)
                    passages: list[tuple[str, str]] = []
                    for locator, body in sections:
                        passages.extend(
                            _split_passages(
                                body,
                                locator=locator,
                                passage_chars=passage_chars,
                                passage_overlap=passage_overlap,
                            )
                        )
                    if not passages:
                        # Keep a minimal filename passage so even scanned/image-only
                        # documents remain discoverable before async OCR enrichment.
                        passages = [("metadata", f"Document: {path.name}")]

                    conn.execute("DELETE FROM sag2_passages WHERE document_key = ?", (doc_key,))
                    conn.execute(
                        """INSERT INTO sag2_documents
                           (document_key, file_name, file_path, sha256, file_size, mtime,
                            passage_count, indexed_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                           ON CONFLICT(document_key) DO UPDATE SET
                             file_name=excluded.file_name,
                             file_path=excluded.file_path,
                             sha256=excluded.sha256,
                             file_size=excluded.file_size,
                             mtime=excluded.mtime,
                             passage_count=excluded.passage_count,
                             indexed_at=excluded.indexed_at""",
                        (
                            doc_key,
                            path.name,
                            str(path),
                            sha,
                            stat.st_size,
                            stat.st_mtime,
                            len(passages),
                            now_iso,
                        ),
                    )
                    conn.executemany(
                        """INSERT INTO sag2_passages
                           (document_key, file_name, locator, passage_index, content, tokenized)
                           VALUES (?, ?, ?, ?, ?, ?)""",
                        [
                            (doc_key, path.name, loc, idx, body, tokenize_for_fts(body))
                            for idx, (loc, body) in enumerate(passages)
                        ],
                    )
                    indexed += 1

            doc_count, passage_count = self._counts(conn)
        finally:
            conn.close()

        self._write_manifest(doc_count=doc_count, passage_count=passage_count, updated_at=now_iso)
        return {
            "indexed": indexed,
            "skipped": skipped,
            "doc_count": doc_count,
            "passage_count": passage_count,
        }

    def search_bm25(
        self,
        query: str,
        *,
        top_k: int = 12,
        document_keys: Sequence[str] | None = None,
        hop: int = 1,
    ) -> list[PassageHit]:
        """Run BM25 lexical search, strictly pre-filtered by ``document_keys`` if given."""
        if not self.db_path.is_file():
            return []
        fts_query = build_fts_query(query)
        if not fts_query:
            return []

        scoped_keys = [str(k).strip() for k in (document_keys or ()) if str(k).strip()]
        conn = self._connect()
        try:
            if scoped_keys:
                placeholders = ",".join("?" for _ in scoped_keys)
                sql = f"""
                    SELECT p.passage_id, p.document_key, p.file_name, p.locator, p.content,
                           bm25(sag2_passages_fts) AS rank_score
                    FROM sag2_passages_fts
                    JOIN sag2_passages p ON p.passage_id = sag2_passages_fts.rowid
                    WHERE sag2_passages_fts MATCH ?
                      AND (p.document_key IN ({placeholders}) OR p.file_name IN ({placeholders}))
                    ORDER BY rank_score ASC
                    LIMIT ?
                """  # nosec B608 - placeholders are generated "?" slots with bound params
                params: list[Any] = [fts_query, *scoped_keys, *scoped_keys, max(1, top_k)]
            else:
                sql = """
                    SELECT p.passage_id, p.document_key, p.file_name, p.locator, p.content,
                           bm25(sag2_passages_fts) AS rank_score
                    FROM sag2_passages_fts
                    JOIN sag2_passages p ON p.passage_id = sag2_passages_fts.rowid
                    WHERE sag2_passages_fts MATCH ?
                    ORDER BY rank_score ASC
                    LIMIT ?
                """
                params = [fts_query, max(1, top_k)]

            rows = conn.execute(sql, params).fetchall()
        finally:
            conn.close()

        hits: list[PassageHit] = []
        for row in rows:
            # SQLite FTS5 bm25() returns negative scores where more-negative is better.
            raw_rank = float(row["rank_score"])
            positive_score = 1.0 / (1.0 + max(0.0, raw_rank)) if raw_rank >= 0 else abs(raw_rank)
            hits.append(
                PassageHit(
                    passage_id=int(row["passage_id"]),
                    document_key=str(row["document_key"]),
                    file_name=str(row["file_name"]),
                    locator=str(row["locator"]),
                    content=str(row["content"]),
                    bm25_score=positive_score,
                    hop=hop,
                )
            )
        return hits

    def stats(self) -> dict[str, int]:
        if not self.db_path.is_file():
            return {"doc_count": 0, "passage_count": 0}
        conn = self._connect()
        try:
            doc_count, passage_count = self._counts(conn)
        finally:
            conn.close()
        return {"doc_count": doc_count, "passage_count": passage_count}

    @staticmethod
    def _counts(conn: sqlite3.Connection) -> tuple[int, int]:
        docs = int(conn.execute("SELECT COUNT(*) FROM sag2_documents").fetchone()[0])
        passages = int(conn.execute("SELECT COUNT(*) FROM sag2_passages").fetchone()[0])
        return docs, passages

    def _write_manifest(self, *, doc_count: int, passage_count: int, updated_at: str) -> None:
        payload = {
            "provider": PROVIDER,
            "schema_version": SCHEMA_VERSION,
            "doc_count": doc_count,
            "passage_count": passage_count,
            "updated_at": updated_at,
        }
        atomic_write_text(
            self.manifest_path,
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        )
