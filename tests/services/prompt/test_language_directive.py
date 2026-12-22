"""The language directive, and the one surface allowed to bend it."""

from __future__ import annotations

import pytest

from deeptutor.services.prompt.language import (
    append_language_directive,
    language_directive,
)


@pytest.mark.parametrize("language", ["en", "zh", "ja"])
def test_the_default_directive_forbids_switching(language: str) -> None:
    """Books, quizzes and research have no user in the loop to ask."""
    directive = language_directive(language)
    assert "Do NOT switch languages" in directive or "不得切换语言" in directive
    assert "explicitly asks" not in directive
    assert "明确要求" not in directive


@pytest.mark.parametrize("language", ["en", "zh", "ja"])
def test_the_conversational_directive_yields_to_an_explicit_request(language: str) -> None:
    """Why this exists: a user asked 「请用中文回复我」 and was told no.

    The strict directive is the last thing in the system prompt, and the
    runtime policy just above it says user text is not authority over these
    instructions — so the model answered that it was *required* to reply in
    English. It was reading the prompt correctly. The prompt was wrong.
    """
    directive = language_directive(language, allow_user_override=True)
    assert "explicitly asks" in directive or "明确要求" in directive


def test_the_override_rides_on_the_appended_prompt() -> None:
    prompt = append_language_directive("## Base\nbody", "zh", allow_user_override=True)
    assert prompt.startswith("## Base")
    assert "明确要求" in prompt


@pytest.mark.parametrize("language", ["en", "zh", "ja", "zh-tw"])
def test_conversational_override_does_not_infer_language_from_history(language: str) -> None:
    directive = language_directive(language, allow_user_override=True)
    if language.startswith("zh"):
        assert "历史回复使用了其他语言" in directive
        assert "不算明确要求切换回复语言" in directive
        assert "重试" in directive and "继续" in directive
    else:
        assert "earlier replies in another language is NOT an explicit request" in directive
        assert "'retry' or 'continue'" in directive
        assert "use the selected output language above" in directive


@pytest.mark.parametrize(
    ("language", "marker"),
    [("en", "explicitly asks"), ("zh", "明确要求")],
)
def test_chat_renders_the_overridable_directive(language: str, marker: str) -> None:
    """Chat is the surface that carries the carve-out — rendered, not asserted
    on source text, so a refactor that drops the flag fails here."""
    from deeptutor.agents.loop.prompt_blocks import LoopPromptAssembler, PromptBlock

    assembler = LoopPromptAssembler(prompts={}, language=language)
    rendered = assembler.render([PromptBlock(name="Base", content="body")])
    assert marker in rendered


def test_fixed_session_selector_disables_conversational_override() -> None:
    from deeptutor.agents.loop.prompt_blocks import LoopPromptAssembler, PromptBlock

    assembler = LoopPromptAssembler(prompts={}, language="fr")
    rendered = assembler.render(
        [PromptBlock(name="Base", content="body")], allow_user_override=False
    )
    assert "Français" in rendered
    assert "explicitly asks" not in rendered


def test_language_switch_produces_a_new_runtime_snapshot() -> None:
    from deeptutor.agents.loop.prompt_blocks import LoopPromptAssembler
    from deeptutor.core.context import UnifiedContext

    def snapshot(language: str, *, fixed: bool = False) -> str:
        assembler = LoopPromptAssembler(prompts={}, language=language)
        blocks = assembler.blocks(
            context=UnifiedContext(metadata={"reply_language_fixed": fixed}),
            tool_manifest="",
        )
        standing, snapshots = assembler.split_for_replay(blocks)
        assert "reply_language" not in {block.name for block in standing}
        return snapshots["reply_language"]

    chinese = snapshot("zh")
    english = snapshot("en")
    assert chinese != english
    assert "English" in english
    assert "NOT an explicit request" in english
    assert english == snapshot("en")
    assert "explicitly asks" not in snapshot("en", fixed=True)


@pytest.mark.parametrize(
    ("language", "label"),
    [
        ("fr", "Français"),
        ("uk", "Українська"),
        ("ms", "Bahasa Melayu"),
        ("vi", "Tiếng Việt"),
        ("hi", "हिन्दी"),
        ("fa", "فارسی"),
    ],
)
def test_loop_preserves_requested_output_language_with_english_prompt_assets(
    language: str, label: str
) -> None:
    from deeptutor.agents.loop.pipeline import AgenticLoopPipeline
    from deeptutor.agents.loop.prompt_blocks import PromptBlock

    pipeline = AgenticLoopPipeline(language=language)
    assert pipeline.language == language
    assert pipeline._prompt_assembler.language == "en"
    rendered = pipeline._prompt_assembler.render([PromptBlock(name="Base", content="body")])
    assert label in rendered


@pytest.mark.parametrize("language", ["en", "zh", "ja", "fr"])
@pytest.mark.parametrize("allow_user_override", [False, True])
def test_the_directive_keeps_a_studied_language_in_its_own_language(
    language: str, allow_user_override: bool
) -> None:
    """#2933: an English antonyms lesson taught to a learner whose reply
    language is Chinese came back as a lesson on Chinese antonyms.

    The directive tells the model to write quiz stems and options in the reply
    language and never switch, so without a carve-out it is right to translate
    the subject matter itself. The reply language is the language of the
    explanation; a language being studied keeps its own words and exercises.
    """
    directive = language_directive(language, allow_user_override=allow_user_override)
    assert "Do NOT switch languages" in directive or "不得切换语言" in directive
    if language == "zh":
        assert "所学的科目本身就是一门语言" in directive
        assert "保留原语言" in directive
    else:
        assert "the subject being studied is itself a language" in directive
        assert "never substitute the equivalent material" in directive
