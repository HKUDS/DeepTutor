"""Book figure blocks must sanitize flowchart-only syntax out of Mermaid mindmaps."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from deeptutor.agents.visualize.models import ReviewResult, VisualizationAnalysis
from deeptutor.book.blocks.base import BlockContext
from deeptutor.book.blocks.figure import FigureGenerator
from deeptutor.book.models import Block, BlockStatus, BlockType, Chapter, Page

_DIRTY_MINDMAP = """mindmap
  root((计算专题核心技巧))
    nodeChai[拆项]:::chai
      chai1[分裂项法]
    integers[整数]:::numClass
    fractionsDecimals[小数与分数]:::numClass
classDef chai fill:#1f77b4,color:#fff,stroke:#333,stroke-width:2px
classDef numClass fill:#2ca02c,color:#fff
class root rootClass;
class integers,fractionsDecimals numClass;"""

_CLEAN_MINDMAP = """mindmap
  root((计算专题核心技巧))
    nodeChai[拆项]
      chai1[分裂项法]
    integers[整数]
    fractionsDecimals[小数与分数]"""

_STYLED_FLOWCHART = """flowchart TD
  A[Input]:::primary --> B[Output]
classDef primary fill:#1f77b4,color:#fff
class B primary;"""


def _context(variant: str = "mindmap") -> BlockContext:
    chapter = Chapter(
        id="ch-fig", title="Calculation Techniques", summary="Core calculation tricks"
    )
    block = Block(type=BlockType.FIGURE, params={"variant": variant})
    return BlockContext(
        book_id="book-fig",
        chapter=chapter,
        page=Page(id="page-fig", book_id="book-fig", chapter_id=chapter.id),
        block=block,
        rag_enabled=False,
    )


async def _run_figure(
    *,
    chart_type: str,
    generated_code: str,
    monkeypatch: pytest.MonkeyPatch,
    render_type: str = "mermaid",
    repair_result: ReviewResult | None = None,
    variant: str = "mindmap",
) -> tuple[Block, MagicMock]:
    from deeptutor.agents.visualize import pipeline as pipeline_module
    from deeptutor.services.llm import config as config_module

    pipeline = MagicMock()
    pipeline.run_analysis = AsyncMock(
        return_value=VisualizationAnalysis(
            render_type=render_type,
            description="Concept overview.",
            chart_type=chart_type,
        )
    )
    pipeline.run_code_generation = AsyncMock(return_value=generated_code)
    pipeline.run_repair = AsyncMock(
        return_value=repair_result
        or ReviewResult(optimized_code=generated_code, changed=False, review_notes="")
    )
    monkeypatch.setattr(pipeline_module, "VisualizePipeline", MagicMock(return_value=pipeline))
    monkeypatch.setattr(
        config_module,
        "get_llm_config",
        lambda: SimpleNamespace(api_key="test", base_url="", api_version=""),
    )
    block = await FigureGenerator().generate(_context(variant=variant))
    return block, pipeline


@pytest.mark.asyncio
async def test_figure_generator_sanitizes_mindmap_before_validation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    block, pipeline = await _run_figure(
        chart_type="mindmap",
        generated_code=_DIRTY_MINDMAP,
        monkeypatch=monkeypatch,
    )

    assert block.status == BlockStatus.READY
    assert block.payload["render_type"] == "mermaid"
    assert block.payload["code"]["content"] == _CLEAN_MINDMAP
    pipeline.run_repair.assert_not_awaited()


@pytest.mark.asyncio
async def test_figure_generator_preserves_flowchart_styling(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    block, pipeline = await _run_figure(
        chart_type="flowchart",
        generated_code=_STYLED_FLOWCHART,
        monkeypatch=monkeypatch,
        variant="flowchart",
    )

    assert block.status == BlockStatus.READY
    assert block.payload["code"]["content"] == _STYLED_FLOWCHART
    pipeline.run_repair.assert_not_awaited()


@pytest.mark.asyncio
async def test_figure_generator_repairs_structural_mindmap_defect_and_sanitizes_repair(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    broken_two_roots = "mindmap\n  Root A\n    Child A\n  Root B\n    Child B"
    block, pipeline = await _run_figure(
        chart_type="mindmap",
        generated_code=broken_two_roots,
        repair_result=ReviewResult(
            optimized_code=_DIRTY_MINDMAP,
            changed=True,
            review_notes="Merged duplicate roots.",
        ),
        monkeypatch=monkeypatch,
    )

    assert block.status == BlockStatus.READY
    pipeline.run_repair.assert_awaited_once()
    assert block.payload["code"]["content"] == _CLEAN_MINDMAP


@pytest.mark.asyncio
async def test_figure_generator_preserves_educational_css_labels_in_mindmap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    educational_mindmap = (
        "mindmap\n"
        "  root((CSS Vocabulary))\n"
        "    style Node color: red\n"
        "    classDef CSS fill:red\n"
        "    Other"
    )
    block, pipeline = await _run_figure(
        chart_type="mindmap",
        generated_code=educational_mindmap,
        monkeypatch=monkeypatch,
    )

    assert block.status == BlockStatus.READY
    assert block.payload["code"]["content"] == educational_mindmap
    pipeline.run_repair.assert_not_awaited()


@pytest.mark.asyncio
async def test_figure_generator_sanitizes_explicit_mindmap_render_type_and_sets_mermaid_lang(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    block, pipeline = await _run_figure(
        chart_type="mindmap",
        generated_code=_DIRTY_MINDMAP,
        monkeypatch=monkeypatch,
        render_type="mindmap",
    )

    assert block.status == BlockStatus.READY
    assert block.payload["render_type"] == "mindmap"
    assert block.payload["code"]["language"] == "mermaid"
    assert block.payload["code"]["content"] == _CLEAN_MINDMAP
    pipeline.run_repair.assert_not_awaited()
