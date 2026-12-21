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


def test_single_language_pages_are_allowed() -> None:
    contract = check_content.load_contract()
    errs = check_content.check_locale_paths(
        {
            "en/docs/a.md",
            "zh-cn/docs/a.md",
            "en/docs/only-en.md",
            "zh-cn/docs/only-zh.md",
            "ja/manual/primary/only-ja.md",
        },
        contract,
    )
    assert errs == []

    unknown = check_content.check_locale_paths({"xx/docs/a.md"}, contract)
    assert any("unknown locale folder 'xx'" in err for err in unknown)


def test_locale_versions_groups_translations_in_contract_order() -> None:
    contract = check_content.load_contract()
    versions = check_content.locale_versions(
        {"ja/docs/a.md", "en/docs/a.md", "zh-cn/docs/b.md"}, contract
    )
    assert versions == {"docs/a.md": ["en", "ja"], "docs/b.md": ["zh-cn"]}


def test_page_urls_for_new_locales() -> None:
    contract = check_content.load_contract()
    assert check_content.page_rel_to_url("ja/docs/get-started/models.md", contract) == (
        "/ja/docs/get-started/models/"
    )
    assert check_content.strip_locale_prefix("/zh-tw/manual/primary/x/", contract) == (
        "/manual/primary/x/"
    )
    assert check_content.strip_locale_prefix("/zh-cn/", contract) == "/"
    assert check_content.strip_locale_prefix("/docs/", contract) == "/docs/"


def test_contributors_frontmatter() -> None:
    contract = check_content.load_contract()
    schema = check_content.load_frontmatter_schema(contract)
    page = {"title": "T", "description": "D.", "quadrant": "how-to"}

    ok = {**page, "contributors": [{"name": "Ada Lovelace", "github": "ada-l"}]}
    assert check_content.validate_frontmatter_dict(ok, schema, "p.md") == []

    invalid_cases: list[tuple[dict[str, list[dict[str, str]]], str]] = [
        ({"contributors": []}, "non-empty list"),
        ({"contributors": [{"name": "Ada"}]}, "GitHub username"),
        ({"contributors": [{"name": "Ada", "github": "@ada"}]}, "GitHub username"),
        (
            {"contributors": [{"name": "Ada", "github": "https://github.com/ada"}]},
            "GitHub username",
        ),
        ({"contributors": [{"name": "", "github": "ada"}]}, "name must be"),
        ({"contributors": [{"name": "Ada", "github": "ada", "url": "x"}]}, "unknown field"),
        (
            {"contributors": [{"name": "A", "github": "Ada"}, {"name": "B", "github": "ada"}]},
            "listed twice",
        ),
    ]
    for bad, keyword in invalid_cases:
        errs = check_content.validate_frontmatter_dict({**page, **bad}, schema, "p.md")
        assert any(keyword in err for err in errs), f"Expected {keyword!r} in {errs}"
