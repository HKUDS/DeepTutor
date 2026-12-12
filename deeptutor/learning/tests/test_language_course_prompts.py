"""A language course names its target language in the outline (#2933, #3281).

An outline item such as 「反义词」 in an English course carries nothing that
binds it to English, so a fresh session taught Chinese antonyms. The route
generator and the tutor's outline drafting both have to name the language.
An explicit vocabulary goal goes further: each word is its own memory
objective, and the tutor teaches it in context before a fresh recall card.
"""

from __future__ import annotations

import pytest

from deeptutor.capabilities.mastery.loop import _load_playbook
from deeptutor.learning.prompts import topic_generation_prompts


@pytest.mark.parametrize(
    ("language", "marker"),
    [("en", '"English antonyms", not "Antonyms"'), ("zh", "「英语反义词」，不要只写「反义词」")],
)
def test_route_generation_names_the_target_language(language: str, marker: str) -> None:
    system_prompt, _ = topic_generation_prompts(
        language, name="English", goal="Pass the CET-4 exam", sources_json="[]"
    )
    assert marker in system_prompt


@pytest.mark.parametrize(
    ("language", "build_marker", "teach_marker"),
    [
        (
            "en",
            '("English antonyms", not "Antonyms")',
            "**A language course keeps its target language.**",
        ),
        (
            "zh",
            "（写「英语反义词」，不要只写「反义词」）",
            "**语言课程要守住它的目标语言。**",
        ),
    ],
)
def test_tutor_playbook_binds_a_language_course_to_its_target_language(
    language: str, build_marker: str, teach_marker: str
) -> None:
    playbook = _load_playbook(language)
    assert build_marker in playbook
    assert teach_marker in playbook


def test_composed_route_prompt_keeps_the_target_language_under_a_strict_directive() -> None:
    """What the model actually reads: the strict zh directive comes last, and it
    must still leave a studied language in its own language."""
    system_prompt, _ = topic_generation_prompts(
        "zh", name="英语", goal="通过四级考试", sources_json="[]"
    )
    naming_rule = system_prompt.index("「英语反义词」")
    directive = system_prompt.index("[语言要求 / Language]")
    assert naming_rule < directive
    assert "所学的科目本身就是一门语言" in system_prompt[directive:]


def test_composed_tutor_prompt_keeps_the_target_language_under_a_fixed_reply_language() -> None:
    """A conversation pinned to Chinese renders the strict directive after the
    playbook; the carve-out has to survive that render, not only the source."""
    from deeptutor.agents.loop.prompt_blocks import LoopPromptAssembler, PromptBlock

    assembler = LoopPromptAssembler(prompts={}, language="zh")
    rendered = assembler.render(
        [PromptBlock(name="mastery_tutor", content=_load_playbook("zh"))],
        allow_user_override=False,
    )
    directive = rendered.index("[语言要求 / Language]")
    assert rendered.index("**语言课程要守住它的目标语言。**") < directive
    assert "所学的科目本身就是一门语言" in rendered[directive:]
    assert "明确要求" not in rendered[directive:]


_WORD_OBJECTIVE = {
    "en": '("English: reusable", not a bare word and not a grammar point)',
    "zh": "「英语：reusable」",
}


def _vocabulary_section(language: str) -> str:
    """The playbook's vocabulary block, between its heading and the next rule."""
    playbook = _load_playbook(language)
    start = {
        "en": "**Vocabulary in context.**",
        "zh": "**在语境中记单词。**",
    }[language]
    end = {
        "en": "Keep each round focused on one objective.",
        "zh": "每一轮聚焦一个知识点。",
    }[language]
    return playbook[playbook.index(start) : playbook.index(end)]


@pytest.mark.parametrize("language", ["en", "zh"])
def test_outline_routes_make_word_specific_memory_objectives(language: str) -> None:
    """Both draft routes name the language and the word on a memory objective."""
    system_prompt, _ = topic_generation_prompts(
        language,
        name="English vocabulary",
        goal="Memorize the word reusable",
        sources_json="[]",
    )
    marker = _WORD_OBJECTIVE[language]
    assert marker in system_prompt
    assert "memory" in system_prompt
    assert "2-7" in system_prompt
    playbook = _load_playbook(language)
    bullet = next(
        line for line in playbook.splitlines() if "mastery_build" in line and marker in line
    )
    assert "memory" in bullet
    limit = "existing outline limits" if language == "en" else "大纲上限"
    assert limit in bullet
    assert "mastery_mode" in bullet


@pytest.mark.parametrize(
    ("language", "ordered_links"),
    [
        (
            "en",
            (
                "memory cue",
                "short dialogue",
                "fresh situation",
                "different scene",
            ),
        ),
        (
            "zh",
            (
                "记忆线索",
                "邀请学习者回应的对话",
                "新的情境",
                "不同的场景",
            ),
        ),
    ],
)
def test_vocabulary_section_links_cues_dialogue_recall_and_review(
    language: str, ordered_links: tuple[str, ...]
) -> None:
    section = _vocabulary_section(language)
    positions = [section.index(phrase) for phrase in ordered_links]
    assert positions == sorted(positions)
    assert "`mastery_quiz`" in section


@pytest.mark.parametrize("language", ["en", "zh"])
def test_vocabulary_section_walks_a_teach_first_reusable_lesson(language: str) -> None:
    """Teach the cue, then quiz the same objective in a new situation."""
    section = _vocabulary_section(language)
    for phrase in (
        "reusable",
        "use it again",
        "re-",
        "This bottle is reusable.",
        "Can we reuse this bottle?",
        "`mastery_quiz`",
    ):
        assert phrase in section
    if language == "en":
        assert "teach-first" in section
        assert "after the cues for a teach-first learner" in section
        assert "only that objective's spaced-repetition queue" in section
        assert section.index("use it again") < section.index("fresh situation")
    else:
        assert "先教再测" in section
        assert "先教的学习者在讲完线索之后出" in section
        assert "只改这个知识点的间隔复习队列" in section
        assert section.index("use it again") < section.index("新的情境")


@pytest.mark.parametrize("language", ["en", "zh"])
def test_vocabulary_section_keeps_probe_roots_and_other_objectives(language: str) -> None:
    section = _vocabulary_section(language)
    if language == "en":
        assert "probe-first" in section
        assert "before revealing any cue" in section
        assert "skips the root" in section
        assert "Grammar and objectives that are not words or expressions" in section
        assert "usual paths" in section
    else:
        assert "先探查的学习者要在揭开任何线索之前" in section
        assert "在揭开任何线索之前出" in section
        assert "跳过词根" in section
        assert "语法以及不是单词或表达的目标仍走它们原来的路径" in section


@pytest.mark.parametrize("language", ["en", "zh"])
def test_vocabulary_section_separates_a_miss_from_a_clarification(language: str) -> None:
    section = _vocabulary_section(language)
    if language == "en":
        assert "without revoking mastery already earned" in section
        assert "leaves the card pending and records no attempt" in section
        assert "out of the prompt until grading" in section
        assert "explicitly requested" in section
    else:
        assert "不撤销已经获得的掌握" in section
        assert "题目保持未答，并且不记作一次尝试" in section
        assert "在批改之前不要把答案和译文放进题面" in section
        assert "明确要求翻译" in section


def test_composed_chinese_tutor_prompt_keeps_english_vocabulary_examples() -> None:
    """A Chinese reply still shows the English word, sentence and dialogue.

    The strict directive sits last. It must keep the subject-language carve-out
    and must not swallow the playbook's exception for an explicit translation.
    """
    from deeptutor.agents.loop.prompt_blocks import LoopPromptAssembler, PromptBlock

    assembler = LoopPromptAssembler(prompts={}, language="zh")
    rendered = assembler.render(
        [
            PromptBlock(name="mastery_tutor", content=_load_playbook("zh")),
            PromptBlock(
                name="vocabulary_goal",
                content="学习英语词汇：记住 reusable，并能在对话里用它。",
            ),
        ],
        allow_user_override=False,
    )
    directive = rendered.index("[语言要求 / Language]")
    body = rendered[:directive]
    assert body.index("**语言课程要守住它的目标语言。**") < body.index("**在语境中记单词。**")
    assert "学习英语词汇：记住 reusable" in body
    assert "好记的联想" in body
    assert "Can we reuse this bottle?" in body
    assert "This bottle is reusable." in body
    assert "use it again" in body
    assert "明确求译" in body
    assert "所学的科目本身就是一门语言" in rendered[directive:]
    assert "明确要求" not in rendered[directive:]
