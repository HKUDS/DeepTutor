"""arXiv search metadata and provider failure handling."""

import asyncio
from datetime import datetime
from unittest.mock import Mock

import pytest

arxiv = pytest.importorskip("arxiv")


@pytest.mark.asyncio
async def test_search_preserves_archive_and_original_url(monkeypatch):
    from deeptutor.tools.paper_search_tool import ArxivSearchTool

    tool = ArxivSearchTool()
    ids = ["quant-ph/0201082v1", "solv-int/9501001v2", "1706.03762v12"]
    results = [
        arxiv.Result(entry_id=f"https://arxiv.org/abs/{key}", published=datetime(2002, 1, 1))
        for key in ids
    ]
    monkeypatch.setattr(tool.client, "results", lambda search: iter(results))

    papers = await tool.search_papers("test", years_limit=None)

    assert [p["arxiv_id"] for p in papers] == ["quant-ph/0201082", "solv-int/9501001", "1706.03762"]
    assert [p["url"] for p in papers] == [result.entry_id for result in results]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "attempts"),
    [
        (asyncio.TimeoutError(), 1),
        (ConnectionError("offline"), 1),
        (arxiv.HTTPError("https://export.arxiv.org/api/query", 0, 503), 1),
        (arxiv.HTTPError("https://export.arxiv.org/api/query", 0, 429), 2),
    ],
)
async def test_paper_search_reports_provider_failure(monkeypatch, error, attempts):
    from deeptutor.tools.builtin import PaperSearchToolWrapper

    results = Mock(side_effect=error)
    monkeypatch.setattr(arxiv.Client, "results", results)
    monkeypatch.setattr("deeptutor.tools.paper_search_tool._RETRY_DELAY_S", 0)

    result = await PaperSearchToolWrapper().execute(query="graph learning")

    assert results.call_count == attempts
    assert result.success is False
    assert result.metadata["error"] is True
    assert "temporarily unavailable" in result.content


@pytest.mark.asyncio
async def test_paper_search_accepts_empty_results_after_rate_limit(monkeypatch):
    from deeptutor.tools.builtin import PaperSearchToolWrapper

    limited = arxiv.HTTPError("https://export.arxiv.org/api/query", 0, 429)
    results = Mock(side_effect=[limited, iter(())])
    monkeypatch.setattr(arxiv.Client, "results", results)
    monkeypatch.setattr("deeptutor.tools.paper_search_tool._RETRY_DELAY_S", 0)

    result = await PaperSearchToolWrapper().execute(query="graph learning")

    assert results.call_count == 2
    assert result.success is True
    assert "No arXiv preprints found" in result.content
