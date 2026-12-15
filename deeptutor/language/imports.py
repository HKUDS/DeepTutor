"""Import independently readable copies of web, pasted and existing library material."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
import sqlite3
from urllib.parse import urlsplit
from uuid import uuid4

from markdown_it import MarkdownIt

from deeptutor.multi_user.learning_access import learning_material_allowed
from deeptutor.reading.models import MaterialManifest, MaterialNotFound, ReadingError
from deeptutor.reading.store import ReadingStore
from deeptutor.services.web_source.markdown import strip_leading_snapshot_provenance
from deeptutor.tools.web_fetch import fetch_url_as_markdown

from . import splitter
from .models import ImportMethod, LanguageDocument, LibraryReadingMaterial, MissingRecord
from .storage import LanguageReadingStore

MAX_WEB_CHARS = 500_000


async def create_document(
    store: LanguageReadingStore,
    *,
    title: str,
    paragraphs: list[str],
    goal: str,
    filename: str = "",
    source_path: Path | None = None,
    method: ImportMethod | None = None,
    reference: str = "",
) -> LanguageDocument:
    passages = await splitter.split_passages(paragraphs)
    document_id = uuid4().hex
    await asyncio.to_thread(
        store.insert_document,
        document_id=document_id,
        title=title,
        filename=filename,
        passages=passages,
        goal_prompt=goal.strip(),
        source_path=source_path,
        import_method=method,
        source_reference=reference,
    )
    return await asyncio.to_thread(store.document, document_id)


def _web_paragraphs(markdown: str, title: str) -> list[str]:
    # Keep the visible link text and paragraph boundaries; never render remote embeds.
    tokens = MarkdownIt().enable("table").parse(strip_leading_snapshot_provenance(markdown))
    blocks = []
    for i, token in enumerate(tokens):
        if token.type in {"code_block", "fence"}:
            blocks.append(token.content)
        elif token.type == "inline":
            value = "".join(
                "\n" if child.type in {"softbreak", "hardbreak"} else child.content
                for child in token.children or []
                if child.type in {"text", "code_inline", "softbreak", "hardbreak"}
            ).strip()
            if i == 1 and tokens[0].type == "heading_open" and value == title:
                continue
            if value:
                blocks.append(value)
    return splitter.normalize_paragraphs(blocks)


async def import_url(store: LanguageReadingStore, url: str, goal: str) -> LanguageDocument:
    page = await fetch_url_as_markdown(url, max_chars=MAX_WEB_CHARS)
    if not page.ok:
        raise ReadingError(page.error or "Could not read this web page.")
    if page.truncated:
        raise ReadingError(
            "This page exceeds the web import limit. Upload the document to import it in full."
        )
    title = page.title.strip()
    paragraphs = await asyncio.to_thread(_web_paragraphs, page.markdown, title)
    if not paragraphs:
        raise ReadingError("The page contained no readable article text.")
    return await create_document(
        store,
        title=title or urlsplit(url).hostname or url,
        paragraphs=paragraphs,
        goal=goal,
        method="url",
        reference=page.url or url,
    )


def _library_manifests(reading: ReadingStore) -> Iterator[MaterialManifest]:
    # Opening ReadingCatalogStore normally initializes/migrates it. Read only the
    # identity mapping here, including aliases of the same file; ReadingStore owns
    # the manifest and extracted text. Pre-catalog materials remain selectable.
    catalog = reading.root / "_catalog.sqlite3"
    registered = set()
    if catalog.is_file():
        with closing(sqlite3.connect(catalog.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            rows = db.execute(
                "SELECT material_id, content_id, status, render_mode FROM reading_materials"
            ).fetchall()
        for material_id, content_id, status, mode in rows:
            registered.update((material_id, content_id))
            if (
                status != "ready"
                or mode not in {"text", "pdf", "epub"}
                or not learning_material_allowed(material_id)
            ):
                continue
            try:
                yield reading.manifest(material_id)
            except MaterialNotFound:
                continue
    for manifest in reading.list_materials():
        if manifest.material_id not in registered and learning_material_allowed(
            manifest.material_id
        ):
            yield manifest


def _readable_materials(reading: ReadingStore) -> Iterator[MaterialManifest]:
    for material in _library_manifests(reading):
        if material.render_mode not in {"text", "pdf", "epub"} or material.unit_count == 0:
            continue
        # Older manifests can omit the character count even when their unit files exist.
        if material.char_count or any(
            reading.unit_text(material.material_id, locator).strip()
            for locator in range(1, material.unit_count + 1)
        ):
            yield material


def list_library_materials() -> list[LibraryReadingMaterial]:
    return [
        LibraryReadingMaterial(
            material_id=m.material_id, title=m.title or m.filename, filename=m.filename
        )
        for m in sorted(
            _readable_materials(ReadingStore()), key=lambda m: m.created_at, reverse=True
        )
    ]


def library_paragraphs(material_id: str) -> tuple[str, str, list[str]]:
    reading = ReadingStore()
    material = next((m for m in _readable_materials(reading) if m.material_id == material_id), None)
    if material is None:
        raise MissingRecord("This material is unavailable for reading in this workspace.")
    units = (
        reading.unit_text(material_id, locator) for locator in range(1, material.unit_count + 1)
    )
    if material.content_format == "web_markdown":
        paragraphs = [p for unit in units for p in _web_paragraphs(unit, material.title)]
    else:
        paragraphs = splitter.normalize_paragraphs(units)
    return material.title or material.filename, material.filename, paragraphs
