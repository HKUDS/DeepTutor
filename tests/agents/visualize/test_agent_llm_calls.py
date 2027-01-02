"""The visualize agents must call the LLM through their own agent seam.

Reaching for ``deeptutor.services.llm.complete`` directly silently drops what
``BaseAgent.call_llm`` carries: the image attachments the analysis stage was
given, the trace metadata the Activity panel renders, and the per-agent
api_key / base_url / binding routing (regression from #707).
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from deeptutor.agents.base_agent import BaseAgent
from deeptutor.agents.visualize.agents.analysis_agent import AnalysisAgent
from deeptutor.agents.visualize.agents.code_generator_agent import CodeGeneratorAgent
from deeptutor.agents.visualize.agents.review_agent import ReviewAgent
from deeptutor.agents.visualize.models import VisualizationAnalysis


def _record_call_llm(monkeypatch: pytest.MonkeyPatch, reply: str) -> dict[str, Any]:
    """Capture the kwargs an agent hands to ``BaseAgent.call_llm``."""
    recorded: dict[str, Any] = {}

    async def _call_llm(self: BaseAgent, **kwargs: Any) -> str:
        recorded.update(kwargs)
        return reply

    monkeypatch.setattr(BaseAgent, "call_llm", _call_llm)
    return recorded


@pytest.mark.asyncio
async def test_analysis_agent_forwards_attachments_and_trace(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reply = json.dumps(
        {
            "render_type": "svg",
            "description": "a bar chart",
            "data_description": "two series",
            "chart_type": "bar",
            "visual_elements": ["bars"],
            "rationale": "simple comparison",
        }
    )
    recorded = _record_call_llm(monkeypatch, reply)
    attachments = [object()]

    await AnalysisAgent().process(
        user_input="chart our revenue",
        history_context="",
        render_mode="svg",
        attachments=attachments,  # type: ignore[arg-type]
    )

    assert recorded["attachments"] is attachments
    assert recorded["stage"] == "analyzing"
    assert recorded["trace_meta"]["call_kind"] == "viz_analysis"
    assert recorded["response_format"] == {"type": "json_object"}


@pytest.mark.asyncio
async def test_code_generator_agent_emits_its_trace(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorded = _record_call_llm(monkeypatch, "```svg\n<svg/>\n```")
    analysis = VisualizationAnalysis(
        render_type="svg",
        description="a bar chart",
        data_description="two series",
        chart_type="bar",
        visual_elements=["bars"],
        rationale="simple comparison",
    )

    await CodeGeneratorAgent().process(
        user_input="chart our revenue",
        history_context="",
        analysis=analysis,
    )

    assert recorded["stage"] == "generating"
    assert recorded["trace_meta"]["call_kind"] == "viz_code_generation"


@pytest.mark.asyncio
async def test_code_generator_sanitizes_mindmap_but_keeps_flowchart_styling(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dirty_mindmap = (
        "```mermaid\n"
        "mindmap\n"
        "  root((计算专题核心技巧))\n"
        "    nodeChai[拆项]:::chai\n"
        "      chai1[分裂项法]\n"
        "classDef chai fill:#1f77b4,color:#fff\n"
        "class root rootClass;\n"
        "```"
    )
    _record_call_llm(monkeypatch, dirty_mindmap)
    mindmap_analysis = VisualizationAnalysis(
        render_type="mermaid",
        description="mindmap",
        data_description="hierarchy",
        chart_type="mindmap",
        visual_elements=["nodes"],
        rationale="hierarchical concepts",
    )

    result = await CodeGeneratorAgent().process(
        user_input="make a mindmap",
        history_context="",
        analysis=mindmap_analysis,
    )

    assert "classDef" not in result
    assert "class root" not in result
    assert ":::chai" not in result
    assert "nodeChai[拆项]" in result

    flowchart = (
        "```mermaid\n"
        "flowchart TD\n"
        "  A[Start]:::primary --> B[End]\n"
        "classDef primary fill:#1f77b4,color:#fff\n"
        "class B primary;\n"
        "```"
    )
    _record_call_llm(monkeypatch, flowchart)
    flow_analysis = VisualizationAnalysis(
        render_type="mermaid",
        description="flowchart",
        data_description="steps",
        chart_type="flowchart",
        visual_elements=["boxes"],
        rationale="sequential steps",
    )

    flow_result = await CodeGeneratorAgent().process(
        user_input="make a flowchart",
        history_context="",
        analysis=flow_analysis,
    )

    assert "classDef primary fill:#1f77b4,color:#fff" in flow_result
    assert "A[Start]:::primary --> B[End]" in flow_result
    assert "class B primary;" in flow_result


@pytest.mark.asyncio
async def test_review_agent_sanitizes_repaired_mindmap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repaired_payload = json.dumps(
        {
            "optimized_code": (
                "mindmap\n"
                "  root((Topic))\n"
                "    nodeA[Branch]:::accent\n"
                "classDef accent fill:#09f\n"
                "class root accent;\n"
            ),
            "changed": True,
            "review_notes": "Merged extra root.",
        }
    )

    async def _stream_llm(self: BaseAgent, **kwargs: Any):
        yield repaired_payload

    monkeypatch.setattr(BaseAgent, "stream_llm", _stream_llm)
    analysis = VisualizationAnalysis(
        render_type="mermaid",
        description="mindmap",
        data_description="hierarchy",
        chart_type="mindmap",
        visual_elements=["nodes"],
        rationale="hierarchical concepts",
    )

    review = await ReviewAgent().process(
        user_input="make a mindmap",
        analysis=analysis,
        code="mindmap\n  A\n  B",
        error="Mermaid mindmap output must contain exactly one non-empty root node.",
    )

    assert "classDef" not in review.optimized_code
    assert "class root" not in review.optimized_code
    assert ":::accent" not in review.optimized_code
    assert "nodeA[Branch]" in review.optimized_code
    assert review.changed is True


@pytest.mark.asyncio
async def test_review_agent_marks_changed_when_sanitizing_unchanged_reply(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repaired_payload = json.dumps(
        {
            "optimized_code": (
                "mindmap\n  root((Topic))\n    nodeA[Branch]:::accent\nclassDef accent fill:#09f\n"
            ),
            "changed": False,
            "review_notes": "No structural edits.",
        }
    )

    async def _stream_llm(self: BaseAgent, **kwargs: Any):
        yield repaired_payload

    monkeypatch.setattr(BaseAgent, "stream_llm", _stream_llm)
    analysis = VisualizationAnalysis(
        render_type="mermaid",
        description="mindmap",
        data_description="hierarchy",
        chart_type="mindmap",
        visual_elements=["nodes"],
        rationale="hierarchical concepts",
    )

    review = await ReviewAgent().process(
        user_input="make a mindmap",
        analysis=analysis,
        code="mindmap\n  root((Topic))\n    nodeA[Branch]:::accent\n",
        error="Mermaid mindmap does not support flowchart styling directives.",
    )

    assert review.changed is True
    assert review.optimized_code == "mindmap\n  root((Topic))\n    nodeA[Branch]\n"


@pytest.mark.asyncio
async def test_code_generator_preserves_educational_css_labels_in_mindmap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    educational_mindmap = (
        "```mermaid\n"
        "mindmap\n"
        "  root((CSS Vocabulary))\n"
        "    style Node color: red\n"
        "    classDef CSS fill:red\n"
        "    Other\n"
        "```"
    )
    _record_call_llm(monkeypatch, educational_mindmap)
    analysis = VisualizationAnalysis(
        render_type="mermaid",
        description="mindmap",
        data_description="hierarchy",
        chart_type="mindmap",
        visual_elements=["nodes"],
        rationale="hierarchical concepts",
    )

    result = await CodeGeneratorAgent().process(
        user_input="make a CSS vocabulary mindmap",
        history_context="",
        analysis=analysis,
    )

    assert result == (
        "mindmap\n"
        "  root((CSS Vocabulary))\n"
        "    style Node color: red\n"
        "    classDef CSS fill:red\n"
        "    Other"
    )
