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

_MARKER = re.compile(r"\{\{shared:([a-z0-9_]+)\}\}")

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
    # Prompt packs, capability code and capability Markdown prompts are where
    # a copy of the rule would reach the model; the fragment files are the one
    # allowed source.
    candidates = [
        *_prompt_yaml_files(),
        *(PACKAGE / "capabilities").rglob("*.py"),
        *(PACKAGE / "capabilities").rglob("*.md"),
        *FRAGMENTS.glob("*.yaml"),
    ]
    hits = sorted(
        path.relative_to(PACKAGE).as_posix()
        for path in candidates
        if _MATH_RULE_COPY.search(path.read_text(encoding="utf-8"))
    )
    assert hits == [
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


# --- A broken marker must fail loudly, not load a different pack -----------


def _manager_with_pack(tmp_path, monkeypatch, files: dict[str, str]):
    from deeptutor.services.prompt import manager as manager_module

    for relative, text in files.items():
        path = tmp_path / "deeptutor" / "agents" / "demo" / "prompts" / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    monkeypatch.setattr(manager_module, "PACKAGE_ROOT", tmp_path)
    monkeypatch.setattr(manager_module.PromptManager, "_cache", {})
    return manager_module.PromptManager()


@pytest.mark.parametrize(
    "marker",
    [
        "{{shared:no_such_rule}}",
        "{{shared:Math_Latex}}",
        "{{shared: math_latex}}",
        "{{shared:math-latex}}",
    ],
)
def test_prompt_manager_raises_on_a_broken_shared_marker(
    tmp_path, monkeypatch, marker: str
) -> None:
    manager = _manager_with_pack(
        tmp_path,
        monkeypatch,
        {
            "zh/agent.yaml": f"system: |\n  规则 {marker}\n",
            # A healthy fallback file must not hide the broken one.
            "en/agent.yaml": "system: rule {{shared:math_latex}}\n",
        },
    )
    with pytest.raises((KeyError, ValueError), match="shared"):
        manager.load_prompts("demo", "agent", "zh")


def test_prompt_manager_still_falls_back_when_a_file_is_not_valid_yaml(
    tmp_path, monkeypatch
) -> None:
    manager = _manager_with_pack(
        tmp_path,
        monkeypatch,
        {"zh/agent.yaml": "system: [unclosed\n", "en/agent.yaml": "system: ok\n"},
    )
    assert manager.load_prompts("demo", "agent", "zh") == {"system": "ok"}


def _prompt_yaml_files() -> list[Path]:
    return sorted(p for p in PACKAGE.rglob("*.yaml") if "prompts" in p.relative_to(PACKAGE).parts)


def test_every_shared_marker_in_the_package_names_a_fragment_in_both_languages() -> None:
    en = yaml.safe_load((FRAGMENTS / "en.yaml").read_text(encoding="utf-8"))
    zh = yaml.safe_load((FRAGMENTS / "zh.yaml").read_text(encoding="utf-8"))
    used: dict[str, list[str]] = {}
    for path in _prompt_yaml_files():
        text = path.read_text(encoding="utf-8")
        relative = path.relative_to(PACKAGE).as_posix()
        for start in (m.start() for m in re.finditer(re.escape("{{shared:"), text)):
            match = _MARKER.match(text, start)
            assert match, f"malformed shared marker in {relative}: {text[start : start + 40]!r}"
            used.setdefault(match.group(1), []).append(relative)
    assert used, "expected at least one shared marker in the prompt packs"
    for name, paths in used.items():
        assert name in en and name in zh, (name, paths)


def test_loaded_prompt_packs_carry_no_leftover_markers() -> None:
    for path in _prompt_yaml_files():
        language = "zh" if "zh" in path.relative_to(PACKAGE).parts else "en"
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        texts = list(_strings(expand_shared(data, language)))
        assert not any("{{shared:" in text for text in texts), path.relative_to(PACKAGE)


# --- Fragment file hygiene and cache --------------------------------------


@pytest.mark.parametrize("language", ["en", "zh"])
def test_no_fragment_contains_braces(language: str) -> None:
    data = yaml.safe_load((FRAGMENTS / f"{language}.yaml").read_text(encoding="utf-8"))
    for name in data:
        text = shared_fragment(name, language)
        assert "{" not in text and "}" not in text, name


def test_fragment_with_braces_is_rejected_at_load(tmp_path, monkeypatch) -> None:
    from deeptutor.services.prompt import shared

    (tmp_path / "en.yaml").write_text("bad: use {name} here\n", encoding="utf-8")
    monkeypatch.setattr(shared, "_DIR", tmp_path)
    shared._fragments.cache_clear()
    try:
        with pytest.raises(ValueError, match="braces"):
            shared_fragment("bad", "en")
    finally:
        monkeypatch.undo()
        shared._fragments.cache_clear()


@pytest.mark.parametrize("clear", ["clear_cache", "reload_prompts"])
def test_prompt_manager_cache_reset_rereads_fragments(tmp_path, monkeypatch, clear: str) -> None:
    from deeptutor.services.prompt import shared

    manager = _manager_with_pack(
        tmp_path, monkeypatch, {"en/agent.yaml": "system: '{{shared:rule}}'\n"}
    )
    fragments = tmp_path / "fragments"
    fragments.mkdir()
    monkeypatch.setattr(shared, "_DIR", fragments)
    shared._fragments.cache_clear()
    try:
        (fragments / "en.yaml").write_text("rule: first\n", encoding="utf-8")
        assert manager.load_prompts("demo", "agent", "en") == {"system": "first"}
        (fragments / "en.yaml").write_text("rule: second\n", encoding="utf-8")
        if clear == "clear_cache":
            manager.clear_cache()
            reloaded = manager.load_prompts("demo", "agent", "en")
        else:
            reloaded = manager.reload_prompts("demo", "agent", "en")
        assert reloaded == {"system": "second"}
    finally:
        monkeypatch.undo()
        shared._fragments.cache_clear()
