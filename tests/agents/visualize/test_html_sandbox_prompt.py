"""The HTML generator is told that the preview sandbox cannot submit forms."""

from pathlib import Path

_ROOT = Path(__file__).resolve().parents[3]
_PROMPTS = (
    _ROOT / "deeptutor/agents/visualize/prompts/en/code_generator_agent.yaml",
    _ROOT / "deeptutor/agents/visualize/prompts/zh/code_generator_agent.yaml",
)


def test_html_generator_uses_buttons_instead_of_form_submission():
    for path in _PROMPTS:
        prompt = path.read_text(encoding="utf-8")
        assert '`<button type="button">`' in prompt
        assert '`type="submit"`' in prompt
        assert "`form.submit()`" in prompt
