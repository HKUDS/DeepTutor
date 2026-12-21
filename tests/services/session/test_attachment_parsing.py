from __future__ import annotations

import base64
from pathlib import Path

import pytest

from deeptutor.services.config.runtime_settings import ChatAttachmentLimits
from deeptutor.services.parsing.types import ParsedDocument
from deeptutor.services.session.attachment_parsing import parse_chat_pdf_attachments
from deeptutor.services.storage.attachment_store import LocalDiskAttachmentStore


@pytest.mark.asyncio
async def test_pdf_fallback_extraction_in_worker_preserves_batch_and_limits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import pymupdf

    from deeptutor.utils import document_extractor

    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((40, 60), "PDF attachment text")
        pdf_bytes = pdf.tobytes()
    monkeypatch.setattr(
        document_extractor, "_current_limits", lambda: (len(pdf_bytes), len(pdf_bytes), 1000, 1000)
    )

    def fail_in_parent(*args: object, **kwargs: object) -> None:
        pytest.fail("PDF fallback extraction ran in the API process")

    monkeypatch.setattr(document_extractor, "extract_documents_from_records", fail_in_parent)
    records = [
        {"id": "pdf", "filename": "notes.PDF", "base64": base64.b64encode(pdf_bytes).decode()},
        {"id": "text", "filename": "notes.txt", "base64": base64.b64encode(b"over quota").decode()},
    ]

    texts, updated = await document_extractor.extract_chat_documents(records)

    assert "PDF attachment text" in texts[0]
    assert "total attachment quota exceeded" in texts[1]
    assert [record["id"] for record in updated] == ["pdf", "text"]
    assert all(record["base64"] == "" for record in updated)


@pytest.mark.asyncio
@pytest.mark.parametrize("with_fresh_pdf", [False, True])
async def test_stored_pdf_keeps_its_place_among_new_uploads(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, with_fresh_pdf: bool
) -> None:
    from deeptutor.utils.document_extractor import extract_chat_documents

    store = LocalDiskAttachmentStore(root=tmp_path / "attachments")
    url = await store.put(
        session_id="session", attachment_id="old", filename="old.PDF", data=b"Optics"
    )
    records = [
        {"id": "old", "filename": "old.PDF", "url": url},
        {"id": "text", "filename": "notes.txt", "base64": base64.b64encode(b"Notes").decode()},
    ]
    expected = ["[File: old.PDF]\nOptics", "[File: notes.txt]\nNotes"]
    if with_fresh_pdf:
        import pymupdf

        with pymupdf.open() as pdf:
            pdf.new_page().insert_text((40, 60), "Algebra")
            data = pdf.tobytes()
        await store.put(session_id="session", attachment_id="new", filename="new.pdf", data=data)
        records.append(
            {"id": "new", "filename": "new.pdf", "base64": base64.b64encode(data).decode()}
        )
        expected.append("[File: new.pdf]\nAlgebra")

    class Parser:
        def active_engine(self) -> str:
            return "custom"

        def parse(self, path: Path, **_: object) -> ParsedDocument:
            return ParsedDocument(markdown="Algebra" if path.name.endswith("new.pdf") else "Optics")

    monkeypatch.setattr("deeptutor.services.parsing.get_parse_service", lambda: Parser())
    texts, updated = await extract_chat_documents(records)
    _, contexts = await parse_chat_pdf_attachments(
        updated, attachment_store=store, session_id="session", document_texts=texts
    )
    assert contexts == expected


@pytest.mark.asyncio
async def test_non_pdf_batch_does_not_read_parser_settings(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(
        "deeptutor.services.session.attachment_parsing.get_chat_attachment_limits",
        lambda: (_ for _ in ()).throw(AssertionError("settings should not be read")),
    )
    records, contexts = await parse_chat_pdf_attachments(
        [{"id": "txt", "filename": "notes.txt", "extracted_text": "hello"}],
        attachment_store=LocalDiskAttachmentStore(root=tmp_path / "attachments"),
        session_id="session",
        document_texts=["[File: notes.txt]\nhello"],
    )

    assert records[0]["extracted_text"] == "hello"
    assert contexts == ["[File: notes.txt]\nhello"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "engine, unchanged, native_complete, reuse",
    [
        ("text_only", True, True, True),
        ("text_only", False, True, False),
        ("text_only", True, False, False),
        ("mineru", True, True, False),
    ],
)
async def test_chat_pdf_reuses_native_markdown_only_for_matching_text_only_input(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    engine: str,
    unchanged: bool,
    native_complete: bool,
    reuse: bool,
) -> None:
    import pymupdf

    from deeptutor.utils import document_extractor

    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((40, 60), "Original PDF text")
        data = pdf.tobytes()
    store = LocalDiskAttachmentStore(root=tmp_path / "attachments")
    await store.put(
        session_id="session",
        attachment_id="pdf",
        filename="notes.pdf",
        data=data if unchanged else b"other bytes",
    )
    if not native_complete:
        monkeypatch.setattr(document_extractor, "_current_limits", lambda: (10000, 10000, 30, 1000))
    native_contexts, native_records = await document_extractor.extract_chat_documents(
        [{"id": "pdf", "filename": "notes.pdf", "base64": base64.b64encode(data).decode()}]
    )
    calls = []

    class Parser:
        def active_engine(self) -> str:
            return engine

        def parse(self, path: Path, **_: object) -> ParsedDocument:
            calls.append(path)
            return ParsedDocument(markdown="# Configured parser output")

    monkeypatch.setattr("deeptutor.services.parsing.get_parse_service", lambda: Parser())
    records, contexts = await parse_chat_pdf_attachments(
        native_records, attachment_store=store, session_id="session", document_texts=native_contexts
    )

    expected = "--- Page 1 ---\nOriginal PDF text" if reuse else "# Configured parser output"
    assert len(calls) == (0 if reuse else 1)
    assert records[0]["extracted_text"] == expected
    assert contexts == [f"[File: notes.pdf]\n{expected}"]
    assert "_native_pdf_markdown" not in records[0]


@pytest.mark.asyncio
async def test_chat_pdf_always_uses_configured_parser(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    store = LocalDiskAttachmentStore(root=tmp_path / "attachments")
    await store.put(session_id="session", attachment_id="pdf", filename="notes.pdf", data=b"pdf")

    class Parser:
        def parse(self, path: Path, **_: object) -> ParsedDocument:
            assert path.name == "pdf_notes.pdf"
            return ParsedDocument(markdown="# Parsed layout\n\n![figure](image.png)")

    monkeypatch.setattr("deeptutor.services.parsing.get_parse_service", lambda: Parser())
    records, contexts = await parse_chat_pdf_attachments(
        [
            {
                "id": "pdf",
                "filename": "notes.pdf",
                "extracted_text": "native text",
                "extracted_chars": 11,
            }
        ],
        attachment_store=store,
        session_id="session",
        document_texts=["[File: notes.pdf]\nnative text"],
    )

    assert records[0]["extracted_text"] == "# Parsed layout\n\n![figure](image.png)"
    assert contexts == ["[File: notes.pdf]\n# Parsed layout\n\n![figure](image.png)"]


@pytest.mark.asyncio
@pytest.mark.parametrize("native_contexts", [True, False])
async def test_same_name_pdfs_keep_distinct_contexts_in_upload_order(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, native_contexts: bool
) -> None:
    store = LocalDiskAttachmentStore(root=tmp_path / "attachments")
    records = []
    contexts = []
    for topic in ("Optics", "Algebra"):
        await store.put(
            session_id="session", attachment_id=topic, filename="report.pdf", data=topic.encode()
        )
        records.append({"id": topic, "filename": "report.pdf", "extracted_text": f"Native {topic}"})
        if native_contexts:
            contexts.append(f"[File: report.pdf]\nNative {topic}")

    class Parser:
        def parse(self, path: Path, **_: object) -> ParsedDocument:
            return ParsedDocument(markdown=path.read_text(encoding="utf-8"))

    monkeypatch.setattr("deeptutor.services.parsing.get_parse_service", lambda: Parser())
    parsed, texts = await parse_chat_pdf_attachments(
        records, attachment_store=store, session_id="session", document_texts=contexts
    )

    assert [record["extracted_text"] for record in parsed] == ["Optics", "Algebra"]
    assert texts == ["[File: report.pdf]\nOptics", "[File: report.pdf]\nAlgebra"]


@pytest.mark.asyncio
async def test_unreadable_pdf_does_not_replace_its_same_name_neighbor(tmp_path: Path) -> None:
    store = LocalDiskAttachmentStore(root=tmp_path / "attachments")
    records = [
        {"id": "missing", "filename": "report.pdf", "extracted_chars": 0},
        {"id": "readable", "filename": "report.pdf", "extracted_text": "Algebra"},
    ]
    _, texts = await parse_chat_pdf_attachments(
        records,
        attachment_store=store,
        session_id="session",
        document_texts=[
            "[File: report.pdf — could not be read: bad header]",
            "[File: report.pdf]\nAlgebra",
        ],
    )

    assert len(texts) == 2
    assert "could not be read" in texts[0]
    assert texts[1] == "[File: report.pdf]\nAlgebra"


@pytest.mark.asyncio
async def test_configured_parser_keeps_native_image_page_markers(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    store = LocalDiskAttachmentStore(root=tmp_path / "attachments")
    await store.put(session_id="session", attachment_id="pdf", filename="notes.pdf", data=b"pdf")

    class Parser:
        def parse(self, path: Path, **_: object) -> ParsedDocument:
            return ParsedDocument(markdown="# Parsed layout")

    monkeypatch.setattr("deeptutor.services.parsing.get_parse_service", lambda: Parser())
    native = (
        "--- Page 1 ---\nNative text\n[图片 1: image-01.png]"
        "\n\n--- Page 2 ---\nMore text\n[图片 1: image-01.png]"
    )
    records, contexts = await parse_chat_pdf_attachments(
        [{"id": "pdf", "filename": "notes.pdf", "extracted_text": native}],
        attachment_store=store,
        session_id="session",
        document_texts=[f"[File: notes.pdf]\n{native}"],
    )

    extracted = records[0]["extracted_text"]
    assert extracted.startswith("# Parsed layout")
    assert "--- Page 1 ---\n[图片 1: image-01.png]" in extracted
    assert "--- Page 2 ---\n[图片 1: image-01.png]" in extracted
    assert contexts == [f"[File: notes.pdf]\n{extracted}"]


@pytest.mark.asyncio
async def test_image_page_markers_survive_parser_text_quota(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    store = LocalDiskAttachmentStore(root=tmp_path / "attachments")
    await store.put(session_id="session", attachment_id="pdf", filename="notes.pdf", data=b"pdf")

    class Parser:
        def parse(self, path: Path, **_: object) -> ParsedDocument:
            return ParsedDocument(markdown="P" * 500)

    monkeypatch.setattr("deeptutor.services.parsing.get_parse_service", lambda: Parser())
    monkeypatch.setattr(
        "deeptutor.services.session.attachment_parsing.get_chat_attachment_limits",
        lambda: ChatAttachmentLimits(1000, 1000, 120, 120),
    )
    records, contexts = await parse_chat_pdf_attachments(
        [
            {
                "id": "pdf",
                "filename": "notes.pdf",
                "extracted_text": "--- Page 1 ---\n[图片 1: image-01.png]",
            }
        ],
        attachment_store=store,
        session_id="session",
        document_texts=[],
    )

    extracted = records[0]["extracted_text"]
    assert len(extracted) == records[0]["extracted_chars"] == 120
    delivery = records[0]["_delivery"]
    assert delivery["original_chars"] == 500
    assert delivery["chars"] == len(extracted.split("\n\n[Embedded", 1)[0])
    assert delivery["reason"] == "document_limit"
    assert extracted.endswith("--- Page 1 ---\n[图片 1: image-01.png]")
    assert contexts == [f"[File: notes.pdf]\n{extracted}"]


@pytest.mark.asyncio
async def test_scan_pdf_uses_parser_and_reports_structured_progress(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    store = LocalDiskAttachmentStore(root=tmp_path / "attachments")
    await store.put(session_id="session", attachment_id="scan", filename="scan.pdf", data=b"image")
    progress: list[tuple[str, str, str]] = []

    class Parser:
        def parse(self, path: Path, *, on_output=None) -> ParsedDocument:
            assert path.name == "scan_scan.pdf"
            if on_output:
                on_output("MinerU page 1/1")
            return ParsedDocument(markdown="![page](page-1.png)")

    monkeypatch.setattr("deeptutor.services.parsing.get_parse_service", lambda: Parser())
    records, contexts = await parse_chat_pdf_attachments(
        [{"id": "scan", "filename": "scan.pdf", "extracted_text": "", "extracted_chars": 0}],
        attachment_store=store,
        session_id="session",
        document_texts=[],
        on_progress=lambda aid, phase, detail: progress.append((aid, phase, detail)),
    )

    assert records[0]["extracted_text"] == "![page](page-1.png)"
    assert contexts == ["[File: scan.pdf]\n![page](page-1.png)"]
    assert [phase for _, phase, _ in progress] == [
        "submitting",
        "parsing",
        "retrieving",
        "completed",
    ]


@pytest.mark.asyncio
async def test_parser_failure_is_not_reported_as_empty_success(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    store = LocalDiskAttachmentStore(root=tmp_path / "attachments")
    await store.put(session_id="session", attachment_id="bad", filename="bad.pdf", data=b"pdf")

    class Parser:
        def parse(self, path: Path, **_: object) -> ParsedDocument:
            raise RuntimeError("parser unavailable")

    monkeypatch.setattr("deeptutor.services.parsing.get_parse_service", lambda: Parser())
    records, contexts = await parse_chat_pdf_attachments(
        [{"id": "bad", "filename": "bad.pdf"}],
        attachment_store=store,
        session_id="session",
        document_texts=[],
    )

    assert records[0]["extracted_text"] == ""
    assert "parser unavailable" in records[0]["extraction_error"]
    assert "could not be read" in contexts[0]


@pytest.mark.asyncio
async def test_parser_failure_preserves_usable_native_pdf_text(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    store = LocalDiskAttachmentStore(root=tmp_path / "attachments")
    await store.put(session_id="session", attachment_id="pdf", filename="notes.pdf", data=b"pdf")
    progress: list[str] = []

    class Parser:
        def parse(self, path: Path, **_: object) -> ParsedDocument:
            raise RuntimeError("configured parser offline")

    monkeypatch.setattr("deeptutor.services.parsing.get_parse_service", lambda: Parser())
    records, contexts = await parse_chat_pdf_attachments(
        [
            {
                "id": "pdf",
                "filename": "notes.pdf",
                "extracted_text": "native text",
                "extracted_chars": 11,
            }
        ],
        attachment_store=store,
        session_id="session",
        document_texts=["[File: notes.pdf]\nnative text"],
        on_progress=lambda _aid, phase, _detail: progress.append(phase),
    )

    assert records[0]["extracted_text"] == "native text"
    assert records[0]["_delivery"]["fallback"] is True
    assert records[0]["_delivery"]["chars"] == 11
    assert "configured parser offline" in records[0]["parser_error"]
    assert "extraction_error" not in records[0]
    assert contexts == ["[File: notes.pdf]\nnative text"]
    assert progress == ["submitting", "fallback"]


@pytest.mark.asyncio
async def test_parsed_pdf_delivery_uses_remaining_quota_and_never_restores_excess_fallback(
    monkeypatch, tmp_path
):
    store = LocalDiskAttachmentStore(root=tmp_path / "attachments")
    inputs = []
    for key in ("a", "b", "c"):
        await store.put(session_id="s", attachment_id=key, filename="notes.pdf", data=b"pdf")
        inputs.append({"id": key, "filename": "notes.pdf", "extracted_text": "native"})

    class Parser:
        def parse(self, path, **kwargs):
            return ParsedDocument(markdown="parsed")

    monkeypatch.setattr("deeptutor.services.parsing.get_parse_service", lambda: Parser())
    monkeypatch.setattr(
        "deeptutor.services.session.attachment_parsing.get_chat_attachment_limits",
        lambda: ChatAttachmentLimits(1000, 1000, 8, 10),
    )
    records, _ = await parse_chat_pdf_attachments(
        inputs, attachment_store=store, session_id="s", document_texts=[]
    )
    first, second, last = (r["_delivery"] for r in records)
    assert first["chars"] == first["original_chars"] == 6
    assert "reason" not in first
    assert (second["chars"], second["original_chars"], second["reason"]) == (4, 6, "turn_limit")
    assert last["chars"] == 0 and last["reason"] == "turn_limit"
    assert records[-1]["extracted_text"] == ""


@pytest.mark.asyncio
async def test_fallback_uses_only_the_remaining_text_budget(monkeypatch, tmp_path):
    store = LocalDiskAttachmentStore(root=tmp_path / "attachments")
    for key in ("a", "b"):
        await store.put(session_id="s", attachment_id=key, filename="notes.pdf", data=b"pdf")

    class Parser:
        def parse(self, path, **kwargs):
            if path.name.startswith("a_"):
                return ParsedDocument(markdown="expanded")
            raise RuntimeError("offline")

    monkeypatch.setattr("deeptutor.services.parsing.get_parse_service", lambda: Parser())
    monkeypatch.setattr(
        "deeptutor.services.session.attachment_parsing.get_chat_attachment_limits",
        lambda: ChatAttachmentLimits(1000, 1000, 10, 10),
    )
    records, _ = await parse_chat_pdf_attachments(
        [{"id": key, "filename": "notes.pdf", "extracted_text": "native"} for key in ("a", "b")],
        attachment_store=store,
        session_id="s",
        document_texts=[],
    )
    delivery = records[1]["_delivery"]
    assert (delivery["chars"], delivery["original_chars"]) == (2, 6)
    assert delivery["reason"] == "turn_limit" and delivery["fallback"]
    assert records[1]["extracted_text"].startswith("na... (truncated")
