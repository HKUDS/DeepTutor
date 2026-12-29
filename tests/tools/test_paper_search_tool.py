"""arXiv search metadata keeps the full identifier while dropping the version."""

from datetime import datetime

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
