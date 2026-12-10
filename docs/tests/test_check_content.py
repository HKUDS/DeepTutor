"""Unit tests for the public content contract validator (`docs/scripts/check_content.py`)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "check_content.py"
_SPEC = importlib.util.spec_from_file_location("check_content", MODULE_PATH)
assert _SPEC and _SPEC.loader
check_content = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(check_content)


def test_page_rel_to_url_mapping() -> None:
    contract = check_content.load_contract()
    assert (
        check_content.page_rel_to_url("en/docs/get-started/models.md", contract)
        == "/docs/get-started/models/"
    )
    assert (
        check_content.page_rel_to_url("zh-cn/docs/get-started/models.md", contract)
        == "/zh-cn/docs/get-started/models/"
    )
    assert (
        check_content.page_rel_to_url("en/docs/get-started/index.md", contract)
        == "/docs/get-started/"
    )
    assert (
        check_content.page_rel_to_url("en/manual/primary/word-problems.md", contract)
        == "/manual/primary/word-problems/"
    )
    assert (
        check_content.page_rel_to_url("zh-cn/manual/primary/word-problems.md", contract)
        == "/zh-cn/manual/primary/word-problems/"
    )


def test_frontmatter_rejects_unknown_and_missing_fields() -> None:
    contract = check_content.load_contract()
    schema = check_content.load_frontmatter_schema(contract)

    valid = {
        "title": "Sample page",
        "description": "Concise description.",
        "quadrant": "how-to",
        "sidebar": {"order": 2},
    }
    assert check_content.validate_frontmatter_dict(valid, schema, "sample.md") == []

    unknown_errs = check_content.validate_frontmatter_dict(
        {**valid, "template": "splash"}, schema, "sample.md"
    )
    assert any("unknown frontmatter" in err for err in unknown_errs)

    missing_errs = check_content.validate_frontmatter_dict(
        {"title": "Only title"}, schema, "sample.md"
    )
    assert any("description" in err for err in missing_errs)
    assert any("quadrant" in err for err in missing_errs)


def test_body_security_blocks_xss_mdx_and_jsx() -> None:
    contract = check_content.load_contract()

    safe_body = (
        "Normal prose with `<script>ignored-in-code</script>`.\n\n"
        "```html\n<script>alert(1)</script>\n```\n\n"
        '<a id="anchor"></a>\n'
        '<img src="/provider-icons/openai.svg" alt="OpenAI" width="16" height="16" />\n'
    )
    assert check_content.check_body_security(safe_body, contract, "safe.md") == []

    for bad_body, keyword in [
        ("<script>alert(1)</script>", "disallowed HTML tag"),
        ('<iframe src="https://evil.test"></iframe>', "disallowed HTML tag"),
        ('<img src="/x.png" onerror="alert(1)" />', "event handler"),
        ("[click](javascript:alert(1))", "dangerous URI"),
        ("import Foo from './Foo.astro';\n\nHello", "import or export"),
        ("<CardGrid>hi</CardGrid>", "JSX component tag"),
    ]:
        errs = check_content.check_body_security(bad_body, contract, "bad.md")
        assert any(keyword in err for err in errs), f"Expected {keyword!r} in {errs}"


def test_locale_parity_detects_missing_twin() -> None:
    contract = check_content.load_contract()
    errs = check_content.check_locale_paths(
        {
            "en/docs/a.md",
            "zh-cn/docs/a.md",
            "en/docs/only-en.md",
            "zh-cn/docs/only-zh.md",
        },
        contract,
    )
    assert any("only English: docs/only-en.md" in err for err in errs)
    assert any("only Chinese: docs/only-zh.md" in err for err in errs)
