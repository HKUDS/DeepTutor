"""Interface status copy must not follow a conversation's reply selector."""

import pytest

from deeptutor.agents.loop.pipeline import AgenticLoopPipeline
from deeptutor.agents.research.pipeline import ResearchPipeline
from deeptutor.capabilities.audio_overview.capability import AudioOverviewCapability
from deeptutor.capabilities.audio_overview.pipeline import AudioOverviewError
from deeptutor.core.context import UnifiedContext
from deeptutor.i18n import StatusI18n
from deeptutor.runtime.stream_bus import StreamBus
from deeptutor.services.prompt import get_prompt_manager


@pytest.mark.parametrize("language", ["en", "zh", "ja", "es", "zh-tw"])
def test_legacy_sdk_context_keeps_language_fallback(language):
    assert UnifiedContext(language=language).status_language == language


@pytest.mark.parametrize("ui_language,reply_language", [("zh", "ja"), ("en", "zh")])
def test_loop_display_copy_and_model_prompts_use_independent_packs(ui_language, reply_language):
    pipeline = AgenticLoopPipeline.__new__(AgenticLoopPipeline)
    pipeline.language = reply_language
    pipeline._prompts = pipeline._load_prompt_pack()
    pipeline._ui_prompts = pipeline._load_prompt_pack(language=ui_language)
    assert pipeline._t("labels.exploring") == pipeline._ui_prompts["labels"]["exploring"]
    assert pipeline._t("general") == pipeline._prompts["general"]
    # Loading display copy must not replace model prompt assets.
    assert pipeline.language == reply_language


def test_research_report_headings_follow_reply_language_while_trace_labels_follow_ui():
    pipeline = ResearchPipeline.__new__(ResearchPipeline)
    manager = get_prompt_manager()
    pipeline._prompts = manager.load_prompts("research", "pipeline", "en")
    pipeline._ui_prompts = manager.load_prompts("research", "pipeline", "zh")
    assert pipeline._t("labels.report_intro") == pipeline._ui_prompts["labels"]["report_intro"]
    assert pipeline._t("labels.references_heading") == "References"


@pytest.mark.asyncio
@pytest.mark.parametrize("ui_language,reply_language", [("en", "zh"), ("zh", "en")])
async def test_audio_prerequisite_error_follows_interface_language(ui_language, reply_language):
    context = UnifiedContext(language=reply_language, ui_language=ui_language)
    expected = StatusI18n("audio_overview", ui_language, module="capabilities").t("missing_kb")
    with pytest.raises(AudioOverviewError) as error:
        await AudioOverviewCapability().run(context, StreamBus())
    assert str(error.value) == expected
