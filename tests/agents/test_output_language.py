"""Capture the prompts used by capabilities that fall back to en/zh assets."""

from __future__ import annotations

import json

import pytest

from deeptutor.agents.base_agent import BaseAgent
from deeptutor.agents.math_animator.agents.code_generator_agent import CodeGeneratorAgent
from deeptutor.agents.math_animator.agents.concept_analysis_agent import ConceptAnalysisAgent
from deeptutor.agents.math_animator.agents.concept_design_agent import ConceptDesignAgent
from deeptutor.agents.math_animator.agents.summary_agent import SummaryAgent
from deeptutor.agents.math_animator.agents.visual_review_agent import VisualReviewAgent
from deeptutor.agents.math_animator.models import ConceptAnalysis, RenderResult, SceneDesign
from deeptutor.agents.research.pipeline import ResearchPipeline
from deeptutor.agents.video_lesson.lesson_writer import LessonWriterAgent
from deeptutor.agents.vision_solver.vision_solver_agent import VisionSolverAgent
from deeptutor.capabilities.audio_overview.pipeline import AudioOverviewPipeline, RetrievedContext
from deeptutor.capabilities.audio_overview.request_config import AudioOverviewRequestConfig
from deeptutor.core.context import Attachment
from deeptutor.services.prompt.language import language_directive, language_label


@pytest.fixture
def captured_prompts(monkeypatch):
    calls = []
    monkeypatch.setattr(
        "deeptutor.agents.base_agent.get_agent_params",
        lambda _: {"temperature": 0.5, "max_tokens": 4096, "max_retries": 0},
    )

    async def fake_stream(self, **kwargs):
        calls.append(kwargs)
        yield json.dumps(
            {
                "learning_goal": "goal",
                "scene_outline": ["scene"],
                "summary_text": "summary",
                "code": "print('example')",
                "passed": True,
            }
        )

    monkeypatch.setattr(BaseAgent, "stream_llm", fake_stream)
    return calls


@pytest.mark.parametrize("language", ["ja", "es", "zh-tw"])
def test_research_applies_one_directive_at_the_shared_message_boundary(language):
    pipeline = ResearchPipeline.__new__(ResearchPipeline)
    pipeline.language = language
    messages = pipeline._build_system_user_messages("Return an outline or report.", "Topic")
    assert messages[0]["content"].endswith(language_directive(language).strip())
    assert (
        messages[0]["content"].count("[Language]")
        + messages[0]["content"].count("[语言要求 / Language]")
        == 1
    )


@pytest.mark.parametrize("language", ["ja", "es", "zh-tw"])
def test_video_lesson_keeps_selected_language_through_repairs(language, captured_prompts):
    agent = LessonWriterAgent(language=language)
    agent.start(user_input="Explain sine", history="")
    agent.add_feedback(previous="bad code", stage="render", errors=["syntax error"])
    prompt = agent._messages[0]["content"]
    assert prompt.endswith(language_directive(language).strip())
    assert "Lesson language: English." not in agent._messages[1]["content"]
    assert "讲解语言：简体中文。" not in agent._messages[1]["content"]


@pytest.mark.asyncio
@pytest.mark.parametrize("language", ["ja", "es", "zh-tw"])
async def test_audio_script_uses_full_language_in_both_prompts(language):
    calls = []

    async def complete(prompt, system_prompt):
        calls.append((prompt, system_prompt))
        return json.dumps(
            {
                "title": "Topic",
                "segments": [
                    {"speaker": "host", "text": "Question"},
                    {"speaker": "expert", "text": "Answer"},
                ],
            }
        )

    pipeline = AudioOverviewPipeline(
        language=language,
        system_prompt="Return JSON.",
        instruction_prompt="Make a script.",
        complete_func=complete,
    )
    await pipeline.generate_script(
        topic="Topic",
        context=RetrievedContext(answer="Facts", citations=[]),
        request_config=AudioOverviewRequestConfig(),
    )
    assert f"Language: {language_label(language)}" in calls[0][0]
    assert calls[0][1].endswith(language_directive(language).strip())


@pytest.mark.asyncio
@pytest.mark.parametrize("language", ["ja", "es", "zh-tw"])
async def test_geogebra_adds_language_without_altering_image(language, captured_prompts):
    agent = VisionSolverAgent(language=language, model="test-model")
    await agent._call_vision_llm("Geometry", "data:image/png;base64,AA==")
    messages = captured_prompts[0]["messages"]
    assert messages[0]["role"] == "system"
    assert messages[0]["content"] == language_directive(language).strip()
    assert messages[1]["content"][1]["image_url"]["url"] == "data:image/png;base64,AA=="


@pytest.mark.asyncio
@pytest.mark.parametrize("language", ["ja", "es", "zh-tw"])
async def test_math_animator_stages_keep_selected_language(language, captured_prompts, monkeypatch):
    analysis, design = ConceptAnalysis(), SceneDesign()
    render = RenderResult(output_mode="video")
    await ConceptAnalysisAgent(language=language).process(
        user_input="Sine", history_context="", output_mode="video", style_hint="", attachments=[]
    )
    await ConceptDesignAgent(language=language).process(
        user_input="Sine", output_mode="video", analysis=analysis, style_hint=""
    )
    generator = CodeGeneratorAgent(language=language)
    await generator.generate(
        user_input="Sine", output_mode="video", analysis=analysis, design=design
    )
    await generator.repair(
        user_input="Sine",
        output_mode="video",
        current_code="bad",
        error_message="syntax",
        attempt=1,
    )
    await SummaryAgent(language=language).process(
        user_input="Sine",
        output_mode="video",
        analysis=analysis,
        design=design,
        render_result=render,
    )
    monkeypatch.setattr(
        "deeptutor.agents.math_animator.agents.visual_review_agent.supports_vision", lambda *_: True
    )
    reviewer = VisualReviewAgent(language=language)
    monkeypatch.setattr(reviewer, "get_model", lambda: "test-vision")
    await reviewer.process(
        user_input="Sine",
        output_mode="video",
        current_code="code",
        render_result=render,
        attachments=[Attachment(type="image", base64="AA==")],
    )
    assert len(captured_prompts) == 6
    for call in captured_prompts:
        assert call["system_prompt"].endswith(language_directive(language).strip())
        if call.get("messages"):
            assert call["messages"][0]["content"] == call["system_prompt"]
