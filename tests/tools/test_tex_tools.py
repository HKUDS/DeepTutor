"""Tests for deeptutor.tools.tex_downloader and deeptutor.tools.tex_chunker.

Covers the happy paths (download + extract + locate main tex; section/paragraph
chunking), boundary inputs (empty, oversized, malformed archives, path-traversal
members) and the mocked network-failure branches. No real network access.
"""

from __future__ import annotations

import io
from pathlib import Path
import re
import tarfile
from unittest.mock import MagicMock
import zipfile

import pytest
import requests

from deeptutor.tools.tex_chunker import TexChunker
import deeptutor.tools.tex_downloader as tex_downloader_module
from deeptutor.tools.tex_downloader import (
    TexDownloader,
    TexDownloadResult,
    read_tex_file,
)

MIN_TEX = "\\documentclass{article}\n\\begin{document}\nHello arxiv.\n\\end{document}\n"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_tar_bytes(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def _make_zip_bytes(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _mock_response(content: bytes) -> MagicMock:
    response = MagicMock()
    response.content = content
    response.raise_for_status.return_value = None
    return response


@pytest.fixture()
def downloader(tmp_path: Path) -> TexDownloader:
    return TexDownloader(workspace_dir=str(tmp_path / "ws"))


# ---------------------------------------------------------------------------
# TexDownloader — construction and result object
# ---------------------------------------------------------------------------


class TestTexDownloaderBasics:
    def test_workspace_dir_created_recursively(self, tmp_path: Path) -> None:
        nested = tmp_path / "a" / "b" / "ws"
        TexDownloader(workspace_dir=str(nested))
        assert nested.is_dir()

    def test_existing_workspace_reused(self, tmp_path: Path) -> None:
        ws = tmp_path / "ws"
        ws.mkdir()
        marker = ws / "keep.txt"
        marker.write_text("keep", encoding="utf-8")
        TexDownloader(workspace_dir=str(ws))
        assert marker.read_text(encoding="utf-8") == "keep"

    def test_result_defaults(self) -> None:
        result = TexDownloadResult(success=False)
        assert result.success is False
        assert result.tex_path is None
        assert result.tex_content is None
        assert result.error is None


# ---------------------------------------------------------------------------
# TexDownloader — ArXiv ID extraction
# ---------------------------------------------------------------------------


class TestExtractArxivId:
    def test_abs_url(self, downloader: TexDownloader) -> None:
        assert downloader._extract_arxiv_id("https://arxiv.org/abs/1706.03762") == "1706.03762"

    def test_pdf_url_with_version(self, downloader: TexDownloader) -> None:
        assert downloader._extract_arxiv_id("https://arxiv.org/pdf/2401.12345v2") == "2401.12345"

    def test_unrelated_url_returns_none(self, downloader: TexDownloader) -> None:
        assert downloader._extract_arxiv_id("https://example.com/paper") is None

    def test_empty_url_returns_none(self, downloader: TexDownloader) -> None:
        assert downloader._extract_arxiv_id("") is None


# ---------------------------------------------------------------------------
# TexDownloader — download + extract happy paths (network mocked)
# ---------------------------------------------------------------------------


class TestDownloadHappyPaths:
    def test_tar_source_lands_in_paper_dir(self, downloader: TexDownloader, tmp_path: Path) -> None:
        payload = _make_tar_bytes({"main.tex": MIN_TEX.encode("utf-8")})

        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(
                tex_downloader_module.requests, "get", lambda *a, **k: _mock_response(payload)
            )
            result = downloader.download_arxiv_source(
                "https://arxiv.org/abs/1706.03762", arxiv_id="1706.03762"
            )

        assert result.success is True, result.error
        assert result.tex_path is not None
        assert Path(result.tex_path) == tmp_path / "ws" / "paper_1706.03762" / "main.tex"
        assert result.tex_content == MIN_TEX
        # temporary extraction dir is cleaned up, only the permanent paper dir remains
        assert [p.name for p in (tmp_path / "ws").iterdir()] == ["paper_1706.03762"]

    def test_zip_source_picks_paper_tex(self, downloader: TexDownloader, tmp_path: Path) -> None:
        payload = _make_zip_bytes({"paper.tex": MIN_TEX.encode("utf-8")})

        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(
                tex_downloader_module.requests, "get", lambda *a, **k: _mock_response(payload)
            )
            result = downloader.download_arxiv_source(
                "https://arxiv.org/pdf/2401.12345", arxiv_id="2401.12345"
            )

        assert result.success is True, result.error
        assert Path(result.tex_path).name == "main.tex"  # always finalised to main.tex
        assert result.tex_content == MIN_TEX

    def test_plain_bytes_treated_as_single_tex_file(self, downloader: TexDownloader) -> None:
        # Not a tar, not a zip → stored as <arxiv_id>.tex and still found.
        payload = b"some raw tex body without documentclass"

        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(
                tex_downloader_module.requests, "get", lambda *a, **k: _mock_response(payload)
            )
            result = downloader.download_arxiv_source(
                "https://arxiv.org/abs/2101.00001", arxiv_id="2101.00001"
            )

        assert result.success is True, result.error
        assert result.tex_content == "some raw tex body without documentclass"

    def test_arxiv_id_taken_from_url_when_arg_missing(self, downloader: TexDownloader) -> None:
        payload = _make_tar_bytes({"main.tex": MIN_TEX.encode("utf-8")})

        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(
                tex_downloader_module.requests, "get", lambda *a, **k: _mock_response(payload)
            )
            result = downloader.download_arxiv_source("https://arxiv.org/abs/2401.12345v2")

        assert result.success is True, result.error
        assert "paper_2401.12345" in result.tex_path


# ---------------------------------------------------------------------------
# TexDownloader — failure branches
# ---------------------------------------------------------------------------


class TestDownloadFailureBranches:
    def test_unextractable_id_fails_fast(self, downloader: TexDownloader) -> None:
        result = downloader.download_arxiv_source("https://example.com/no-id")
        assert result.success is False
        assert result.error == "Unable to extract ArXiv ID"

    def test_network_error_maps_to_download_failed(self, downloader: TexDownloader) -> None:
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(
                tex_downloader_module.requests,
                "get",
                lambda *a, **k: (_ for _ in ()).throw(
                    requests.exceptions.ConnectionError("conn refused")
                ),
            )
            result = downloader.download_arxiv_source(
                "https://arxiv.org/abs/1706.03762", arxiv_id="1706.03762"
            )

        assert result.success is False
        assert result.error is not None
        assert result.error.startswith("Download failed")
        assert "conn refused" in result.error

    def test_http_error_maps_to_download_failed(self, downloader: TexDownloader) -> None:
        response = MagicMock()
        response.raise_for_status.side_effect = requests.exceptions.HTTPError("404")

        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(tex_downloader_module.requests, "get", lambda *a, **k: response)
            result = downloader.download_arxiv_source(
                "https://arxiv.org/abs/1706.03762", arxiv_id="1706.03762"
            )

        assert result.success is False
        assert result.error is not None
        assert result.error.startswith("Download failed")
        assert "404" in result.error

    def test_processing_error_maps_to_processing_failed(self, downloader: TexDownloader) -> None:
        payload = _make_tar_bytes({"main.tex": MIN_TEX.encode("utf-8")})

        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(
                tex_downloader_module.requests, "get", lambda *a, **k: _mock_response(payload)
            )
            mp.setattr(
                downloader,
                "_find_main_tex",
                lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")),
            )
            result = downloader.download_arxiv_source(
                "https://arxiv.org/abs/1706.03762", arxiv_id="1706.03762"
            )

        assert result.success is False
        assert result.error == "Processing failed: boom"

    def test_archive_without_tex_reports_main_not_found(self, downloader: TexDownloader) -> None:
        payload = _make_tar_bytes({"README.txt": b"no tex here"})

        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(
                tex_downloader_module.requests, "get", lambda *a, **k: _mock_response(payload)
            )
            result = downloader.download_arxiv_source(
                "https://arxiv.org/abs/1706.03762", arxiv_id="1706.03762"
            )

        assert result.success is False
        assert result.error == "Main tex file not found"

    def test_tar_path_traversal_member_is_skipped(
        self, downloader: TexDownloader, tmp_path: Path
    ) -> None:
        # TarSlip guard: "../evil.tex" must not be written anywhere in the workspace.
        payload = _make_tar_bytes({"../evil.tex": b"malicious"})

        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(
                tex_downloader_module.requests, "get", lambda *a, **k: _mock_response(payload)
            )
            result = downloader.download_arxiv_source(
                "https://arxiv.org/abs/1706.03762", arxiv_id="1706.03762"
            )

        assert result.success is False
        assert result.error == "Main tex file not found"
        assert list(tmp_path.rglob("evil.tex")) == []


# ---------------------------------------------------------------------------
# TexDownloader — main tex selection priority
# ---------------------------------------------------------------------------


class TestFindMainTex:
    def test_prefers_main_tex_over_documentclass(
        self, downloader: TexDownloader, tmp_path: Path
    ) -> None:
        (tmp_path / " appendix.tex").write_text("\\documentclass{book}", encoding="utf-8")
        (tmp_path / "main.tex").write_text("main", encoding="utf-8")
        found = downloader._find_main_tex(tmp_path)
        assert found is not None and found.name == "main.tex"

    def test_falls_back_to_documentclass_file(
        self, downloader: TexDownloader, tmp_path: Path
    ) -> None:
        (tmp_path / "chapter.tex").write_text("no marker", encoding="utf-8")
        (tmp_path / "chapter-a.tex").write_text("\\documentclass{article}", encoding="utf-8")
        found = downloader._find_main_tex(tmp_path)
        assert found is not None and found.name == "chapter-a.tex"

    def test_falls_back_to_largest_tex(self, downloader: TexDownloader, tmp_path: Path) -> None:
        (tmp_path / "a.tex").write_text("x", encoding="utf-8")
        (tmp_path / "b.tex").write_text("x" * 500, encoding="utf-8")
        found = downloader._find_main_tex(tmp_path)
        assert found is not None and found.name == "b.tex"

    def test_no_tex_files_returns_none(self, downloader: TexDownloader, tmp_path: Path) -> None:
        (tmp_path / "notes.txt").write_text("nothing", encoding="utf-8")
        assert downloader._find_main_tex(tmp_path) is None

    def test_mixed_case_main_tex_matched(self, downloader: TexDownloader, tmp_path: Path) -> None:
        # Name comparison is case-insensitive for files that match the *.tex glob.
        (tmp_path / "Main.tex").write_text("mixed", encoding="utf-8")
        found = downloader._find_main_tex(tmp_path)
        assert found is not None and found.name == "Main.tex"

    @pytest.mark.parametrize("case_insensitive_glob", [False, True])
    def test_uppercase_extension_file_is_invisible(
        self,
        downloader: TexDownloader,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        case_insensitive_glob: bool,
    ) -> None:
        uppercase = tmp_path / "MAIN.TEX"
        uppercase.write_text("upper", encoding="utf-8")
        if case_insensitive_glob:
            rglob = Path.rglob

            def glob_with_uppercase(path: Path, pattern: str):
                if path == tmp_path and pattern == "*.tex":
                    return iter([uppercase])
                return rglob(path, pattern)

            monkeypatch.setattr(Path, "rglob", glob_with_uppercase)

        assert downloader._find_main_tex(tmp_path) is None


# ---------------------------------------------------------------------------
# read_tex_file convenience function
# ---------------------------------------------------------------------------


class TestReadTexFile:
    def test_reads_utf8_content(self, tmp_path: Path) -> None:
        tex = tmp_path / "paper.tex"
        tex.write_text("\\section{引言}\n内容", encoding="utf-8")
        assert read_tex_file(str(tex)) == "\\section{引言}\n内容"

    def test_invalid_utf8_bytes_are_ignored_not_raised(self, tmp_path: Path) -> None:
        tex = tmp_path / "broken.tex"
        tex.write_bytes(b"ok \\documentclass \xff\xfe end")
        content = read_tex_file(str(tex))
        assert content.startswith("ok \\documentclass")


# ---------------------------------------------------------------------------
# TexChunker — construction
# ---------------------------------------------------------------------------


class _StubEncoding:
    name = "cl100k_base"

    def encode(self, text: str) -> list[str]:
        return re.findall(r"\S{1,12}\s*|\s+", text)

    def decode(self, tokens: list[str]) -> str:
        return "".join(tokens)


def _cl100k_chunker(monkeypatch: pytest.MonkeyPatch, model: str | None = None) -> TexChunker:
    encoding = _StubEncoding()
    monkeypatch.setattr(
        "deeptutor.tools.tex_chunker.get_local_encoding", lambda selected_model: encoding
    )
    return TexChunker(model=model)


class TestTexChunkerInit:
    @pytest.mark.parametrize("model", [None, "definitely-not-a-real-model", "gpt-4o"])
    def test_uses_shared_local_encoding(
        self, monkeypatch: pytest.MonkeyPatch, model: str | None
    ) -> None:
        chunker = _cl100k_chunker(monkeypatch, model)
        assert chunker.encoder.name == "cl100k_base"


# ---------------------------------------------------------------------------
# TexChunker — token estimation and text cleaning
# ---------------------------------------------------------------------------


class TestEstimateTokens:
    def test_empty_string_is_zero_tokens(self, monkeypatch: pytest.MonkeyPatch) -> None:
        assert _cl100k_chunker(monkeypatch).estimate_tokens("") == 0

    def test_estimation_is_positive_and_monotonic(self, monkeypatch: pytest.MonkeyPatch) -> None:
        chunker = _cl100k_chunker(monkeypatch)
        short = chunker.estimate_tokens("one two three")
        longer = chunker.estimate_tokens("one two three four five six seven eight")
        assert short > 0
        assert longer > short

    def test_encoder_failure_falls_back_to_utf8_byte_estimate(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        chunker = _cl100k_chunker(monkeypatch)

        def _boom(text: str) -> list[int]:
            raise RuntimeError("encode failed")

        monkeypatch.setattr(chunker.encoder, "encode", _boom)
        text = "x" * 40
        assert chunker.estimate_tokens(text) == len(text.encode("utf-8"))


# ---------------------------------------------------------------------------
# TexChunker — chunking
# ---------------------------------------------------------------------------

SECTION_DOC = (
    "\\documentclass{article}\n\\begin{document}\n"
    + "\n\n".join(
        f"\\section{{Section {i}}}\nParagraph {i} explains topic {i} with words.\n"
        f"Second paragraph of section {i} adds more detail words here."
        for i in range(12)
    )
    + "\n\\end{document}\n"
)


class TestSplitTexIntoChunks:
    def test_offline_chinese_tex_stays_under_limit(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("deeptutor.tools.tex_chunker.get_local_encoding", lambda *args: None)
        content = "".join(
            f"\\section{{第{i}節}}\n學習內容涵蓋資料分析與實驗結果。請逐段閱讀。\n"
            for i in range(3)
        )
        chunker = TexChunker(model="gpt-4o")
        chunks = chunker.split_tex_into_chunks(content, max_tokens=60, overlap=0)
        assert len(chunks) > 1
        assert "".join(chunks) == content
        assert all(len(chunk.encode("utf-8")) <= 60 for chunk in chunks)

    def test_tiny_budget_limits_overlap_and_avoids_partial_commands(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("deeptutor.tools.tex_chunker.get_local_encoding", lambda *args: None)
        chunker = TexChunker()
        content = "\\textbf{A}\n\n1234567"
        chunks = chunker.split_tex_into_chunks(content, max_tokens=10, overlap=6)
        assert all(0 < len(chunk.encode()) <= 10 for chunk in chunks)
        assert chunks[-1].endswith("1234567")
        assert all(
            not chunk.startswith(("textbf", "extbf", "xtbf", "tbf", "bf", "f{"))
            for chunk in chunks[1:]
        )

    def test_overlap_keeps_what_fits_at_a_command_boundary(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("deeptutor.tools.tex_chunker.get_local_encoding", lambda *args: None)
        chunker = TexChunker()
        content = "\\textbf\n\n123456"
        assert chunker.split_tex_into_chunks(content, max_tokens=10, overlap=6) == [
            "\\textbf\n\n",
            "\n\n123456",
        ]

    def test_short_content_passes_through_verbatim(self, monkeypatch: pytest.MonkeyPatch) -> None:
        chunker = _cl100k_chunker(monkeypatch)
        content = "\\section{Intro}\nShort body."
        assert chunker.split_tex_into_chunks(content, max_tokens=10_000) == [content]

    def test_empty_content_returns_single_empty_chunk(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        chunker = _cl100k_chunker(monkeypatch)
        result = chunker.split_tex_into_chunks("", max_tokens=100)
        assert result == [""]

    def test_sectioned_document_splits_into_bounded_chunks(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        chunker = _cl100k_chunker(monkeypatch)
        max_tokens = 120
        chunks = chunker.split_tex_into_chunks(SECTION_DOC, max_tokens=max_tokens, overlap=0)
        assert len(chunks) > 1
        for chunk in chunks:
            assert chunker.estimate_tokens(chunk) <= max_tokens
        joined = "\n".join(chunks)
        for i in range(12):
            assert f"\\section{{Section {i}}}" in joined

    def test_single_oversized_section_splits_by_paragraphs(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        chunker = _cl100k_chunker(monkeypatch)
        body = "\n\n".join(
            f"Paragraph {i} contains several words of body text for testing." for i in range(40)
        )
        doc = f"\\section{{Huge}}\n{body}"
        max_tokens = 60
        chunks = chunker.split_tex_into_chunks(doc, max_tokens=max_tokens, overlap=0)
        assert len(chunks) > 1
        for chunk in chunks:
            assert chunker.estimate_tokens(chunk) <= max_tokens

    def test_document_without_sections_still_chunks(self, monkeypatch: pytest.MonkeyPatch) -> None:
        chunker = _cl100k_chunker(monkeypatch)
        doc = "\n\n".join(
            f"Plain paragraph number {i} with a handful of ordinary words." for i in range(40)
        )
        chunks = chunker.split_tex_into_chunks(doc, max_tokens=80, overlap=0)
        assert len(chunks) > 1
        for chunk in chunks:
            assert chunker.estimate_tokens(chunk) <= 80

    def test_overlap_connects_adjacent_chunks(self, monkeypatch: pytest.MonkeyPatch) -> None:
        chunker = _cl100k_chunker(monkeypatch)
        chunks = chunker.split_tex_into_chunks(SECTION_DOC, max_tokens=120, overlap=50)
        assert len(chunks) > 1
        # The second chunk must open with text taken from the tail of the first.
        assert any(chunks[1].startswith(chunks[0][-size:]) for size in range(8, len(chunks[0])))

    def test_long_single_sentence_splits_without_blank_chunks(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        chunker = _cl100k_chunker(monkeypatch)
        doc = "a" * 12000
        chunks = chunker.split_tex_into_chunks(doc, max_tokens=50, overlap=0)
        assert len(chunks) > 1
        assert all(part and chunker.estimate_tokens(part) <= 50 for part in chunks)
        assert "".join(chunks) == doc

    def test_tiny_max_tokens_never_hangs_or_crashes(self, monkeypatch: pytest.MonkeyPatch) -> None:
        chunker = _cl100k_chunker(monkeypatch)
        chunks = chunker.split_tex_into_chunks(SECTION_DOC, max_tokens=1, overlap=0)
        assert chunks  # produces something instead of failing


def test_offline_overlap_never_splits_a_utf8_character(monkeypatch):
    from deeptutor.tools.tex_chunker import TexChunker

    monkeypatch.setattr("deeptutor.tools.tex_chunker.get_local_encoding", lambda *_: None)
    chunker = TexChunker("unknown")
    text = "甲乙。 丙丁。 🦊测试。"
    chunks = chunker.split_tex_into_chunks(text, max_tokens=15, overlap=5)
    assert len(chunks) > 1
    assert all(chunk in text and len(chunk.encode("utf-8")) <= 15 for chunk in chunks)
    assert "".join(chunker.split_tex_into_chunks(text, max_tokens=15, overlap=0)) == text
