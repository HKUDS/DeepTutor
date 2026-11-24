"""Shared prompt fragments: one source for rules several prompt packs repeat."""

from __future__ import annotations

from pathlib import Path
import re

import pytest
import yaml

from deeptutor.services.prompt import get_prompt_manager, shared_fragment
from deeptutor.services.prompt.shared import expand_shared

PACKAGE = Path(__file__).resolve().parents[3] / "deeptutor"
FRAGMENTS = PACKAGE / "services" / "prompt" / "fragments"

# Prompt packs that state the Markdown maths rule. They must reference the
# shared fragment rather than carry their own copy.
MATH_PACKS = [
    ("chat", "agentic_chat", "runtime_policy"),
    ("mastery", "mastery_loop", "runtime_policy"),
    ("question", "pipeline", None),
]

# Distinctive spellings of the dollar-delimiter rule.
_MATH_RULE_COPY = re.compile(r"inline \$\.\.\.\$|\$\.\.\.\$ inline|行内 \$\.\.\.\$|美元定界符")


@pytest.mark.parametrize("language", ["en", "zh"])
def test_math_fragment_states_the_full_rule(language: str) -> None:
    text = shared_fragment("math_latex", language)
    assert "$...$" in text and "$$...$$" in text
    assert "\\frac" in text
    # Both failure modes the rule exists to prevent must stay named.
    assert ("backticks" in text) if language == "en" else ("反引号" in text)
    # Expanded text can pass through str.format() later.
    assert "{" not in text and "}" not in text


@pytest.mark.parametrize("language", ["en", "zh"])
@pytest.mark.parametrize(("module", "agent", "key"), MATH_PACKS)
def test_math_rule_is_expanded_from_the_shared_fragment(
    module: str, agent: str, key: str | None, language: str
) -> None:
    prompts = get_prompt_manager().load_prompts(module, agent, language)
    texts = list(_strings(prompts[key] if key else prompts))
    assert not any("{{shared:" in text for text in texts)
    assert any(shared_fragment("math_latex", language) in text for text in texts)


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def test_math_rule_has_a_single_source_in_the_package() -> None:
    hits = []
    for path in PACKAGE.rglob("*"):
        if path.suffix not in {".py", ".yaml", ".yml"} or "tests" in path.parts:
            continue
        if _MATH_RULE_COPY.search(path.read_text(encoding="utf-8", errors="ignore")):
            hits.append(path.relative_to(PACKAGE).as_posix())
    assert sorted(hits) == [
        "services/prompt/fragments/en.yaml",
        "services/prompt/fragments/zh.yaml",
    ]


def test_fragments_exist_in_both_languages() -> None:
    en = yaml.safe_load((FRAGMENTS / "en.yaml").read_text(encoding="utf-8"))
    zh = yaml.safe_load((FRAGMENTS / "zh.yaml").read_text(encoding="utf-8"))
    assert set(en) == set(zh)


def test_expand_shared_walks_nested_values_and_rejects_unknown_names() -> None:
    expanded = expand_shared({"a": ["x {{shared:math_latex}}"], "b": 3}, "en")
    assert expanded["a"][0] == "x " + shared_fragment("math_latex", "en")
    assert expanded["b"] == 3
    with pytest.raises(KeyError):
        expand_shared("{{shared:no_such_rule}}", "en")


def test_unsupported_language_falls_back_to_english() -> None:
    assert shared_fragment("math_latex", "fr") == shared_fragment("math_latex", "en")
    assert shared_fragment("math_latex", "zh-CN") == shared_fragment("math_latex", "zh")
