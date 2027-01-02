"""Tests for web snapshot cleanup, URL normalization, and local assets."""

from __future__ import annotations

import pytest

from deeptutor.services.web_source.html_extractor import extract_article_markdown, extract_headings
from deeptutor.services.web_source.markdown import strip_leading_snapshot_provenance
from deeptutor.services.web_source.snapshot_assets import (
    SnapshotAsset,
    localize_snapshot_images,
)


def test_strips_only_leading_source_comments() -> None:
    markdown = (
        "\n<!-- source: https://docs.example.com/page -->\n"
        "<!-- source: https://docs.example.com/canonical -->\n# Documentation\n"
    )
    assert strip_leading_snapshot_provenance(markdown) == "# Documentation\n"

    body_comment = (
        "# Documentation\n\n<!-- source: https://docs.example.com/body -->\n\n"
        "```html\n<!-- source: https://docs.example.com/code -->\n```\n"
    )
    assert strip_leading_snapshot_provenance(body_comment) == body_comment


def test_html_extractor_resolves_relative_links_and_images() -> None:
    _, markdown = extract_article_markdown(
        "<html><body><article><a href='../next'>Next</a>"
        "<img src='../images/diagram.png' alt='Diagram'></article></body></html>",
        base_url="https://docs.example.com/guide/start/",
    )

    assert "[Next](https://docs.example.com/guide/next)" in markdown
    assert "![Diagram](https://docs.example.com/guide/images/diagram.png)" in markdown


@pytest.mark.parametrize(
    "page",
    [
        # postgresql.org: the only match is a layout class outside the article.
        '<div class="row justify-content-center"><a href="/">Home</a></div>'
        '<div id="docContent"><h1>Joins</h1><p>First part.</p><p>Second part.</p></div>',
        # git-scm.com: AsciiDoc wraps the inside of every block, not the article.
        '<div id="main"><h1>Joins</h1><p>First part.</p>'
        '<div class="listingblock"><div class="content"><pre>git x</pre></div></div>'
        "<p>Second part.</p></div>",
    ],
)
def test_html_extractor_ignores_small_boxes_with_content_in_their_class(page: str) -> None:
    _title, markdown = extract_article_markdown(f"<html><body>{page}</body></html>")

    assert "# Joins\n\nFirst part." in markdown
    assert "Second part." in markdown


def test_html_extractor_still_uses_a_content_div_that_holds_the_article() -> None:
    _title, markdown = extract_article_markdown(
        '<html><body><div class="sidebar">' + "<p>Link</p>" * 50 + "</div>"
        '<div class="page-content"><h1>Joins</h1><p>First part.</p></div>'
        "<div>Report a bug</div></body></html>"
    )

    assert markdown == "# Joins\n\nFirst part."


def test_html_extractor_preserves_text_after_aria_hidden_span() -> None:
    _, markdown = extract_article_markdown(
        '<article><p>The answer is <span aria-hidden="true">★</span>42.</p></article>'
    )

    assert markdown == "The answer is 42."


def test_html_extractor_preserves_text_after_stripped_button() -> None:
    _, markdown = extract_article_markdown(
        "<article><p><strong>The answer</strong> is <button>Copy</button>42.</p></article>"
    )

    assert markdown == "**The answer** is 42."


def test_html_extractor_does_not_duplicate_text_of_other_inline_tags() -> None:
    _, markdown = extract_article_markdown(
        "<article><p>H<sub>2</sub>O is <mark>water</mark>.</p></article>"
    )

    assert markdown == "H2O is water."


def test_html_extractor_pre_does_not_duplicate_text_or_smuggle_tail() -> None:
    _, markdown = extract_article_markdown("<main><h1>Doc</h1><pre>x = 1\ny = 2</pre>After</main>")

    assert markdown == "# Doc\n\n```\nx = 1\ny = 2\n```\n\nAfter"


def test_html_extractor_pre_preserves_nested_span_order() -> None:
    _, markdown = extract_article_markdown(
        '<main><h1>Doc</h1><pre><code class="language-python">'
        '<span class="hljs-function"><span class="hljs-keyword">def</span> '
        '<span class="hljs-title">foo</span>():</span>\n    return 1'
        "</code></pre></main>"
    )

    assert markdown == "# Doc\n\n```python\ndef foo():\n    return 1\n```"


def test_html_extractor_pre_handles_html_comments_and_br() -> None:
    _, markdown = extract_article_markdown(
        "<main><h1>Doc</h1><pre>a<!-- note -->b<br/>c</pre></main>"
    )

    assert markdown == "# Doc\n\n```\nab\nc\n```"


@pytest.mark.parametrize(
    "block",
    [
        # Pygments and MkDocs, linenos="table"
        '<table class="highlighttable"><tr><td class="linenos"><div class="linenodiv">'
        '<pre><span class="normal">1</span>\n<span class="normal">2</span></pre></div></td>'
        '<td class="code"><div><pre><span></span><code>if x:\n    y()\n</code></pre></div></td>'
        "</tr></table>",
        # Pygments and Sphinx, linenos="inline"
        '<pre><span></span><span class="linenos">1</span><span class="k">if</span> x:\n'
        '<span class="linenos">2</span>    y()\n</pre>',
        # Rouge (Jekyll)
        '<code><table class="rouge-table"><tbody><tr><td class="rouge-gutter gl">'
        '<pre class="lineno">1\n2\n</pre></td><td class="rouge-code"><pre>if x:\n    y()\n</pre>'
        "</td></tr></tbody></table></code>",
        # Hexo
        '<figure class="highlight"><table><tr><td class="gutter"><pre><span class="line">1</span>'
        '<br><span class="line">2</span><br></pre></td><td class="code"><pre>'
        '<span class="line">if x:</span><br><span class="line">    y()</span><br></pre></td>'
        "</tr></table></figure>",
        # Hexo without line numbers
        '<table><tr><td class="code"><pre><span class="line">if x:</span><br>'
        '<span class="line">    y()</span><br></pre></td></tr></table>',
        # Chroma (Hugo), lineNos="table"
        '<table class="lntable"><tr><td class="lntd"><pre class="chroma"><code>'
        '<span class="lnt">1\n</span><span class="lnt">2\n</span></code></pre></td>\n'
        '<td class="lntd"><pre class="chroma"><code><span class="line"><span class="cl">if x:\n'
        '</span></span><span class="line"><span class="cl">    y()\n</span></span></code></pre>'
        "</td></tr></table>",
        # Chroma (Hugo), lineNos="inline"
        '<pre class="chroma"><code><span class="line"><span class="ln">1</span>'
        '<span class="cl">if x:\n</span></span><span class="line"><span class="ln">2</span>'
        '<span class="cl">    y()\n</span></span></code></pre>',
        # react-syntax-highlighter
        '<pre><code><span class="linenumber">1</span><span>if x:\n</span>'
        '<span class="linenumber">2</span><span>    y()</span></code></pre>',
    ],
)
def test_html_extractor_keeps_code_and_drops_its_line_numbers(block: str) -> None:
    _, markdown = extract_article_markdown(f"<main><h1>Doc</h1>{block}<p>After</p></main>")

    assert markdown == "# Doc\n\n```\nif x:\n    y()\n```\n\nAfter"


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ('<span class="line">a<br>b</span>', "a\nb"),
        ('<span class="inline-color">x</span> <span class="inline-color">y</span>', "x y"),
        ('<span class="line">a</span>\n    <span class="line">b</span>', "a\n    b"),
        ('<span class="linenos">1</span>    return x', "    return x"),
        # Only some lines are wrapped (gatsby-remark-prismjs).
        ('a\n<span class="gatsby-highlight-code-line">b</span>\nc', "a\nb\nc"),
        # Prism marks diff tokens inside a wrapped line (Docusaurus).
        (
            '<span class="token-line"><span class="token inserted-sign inserted line">'
            '<span class="token prefix">+</span><span class="token line">a</span></span><br></span>'
            '<span class="token-line"><span class="token unchanged line">b</span><br></span>',
            "+a\nb",
        ),
        # Digits and blank lines that belong to the code stay.
        (
            '<span class="line"><span class="ln">1</span>42\n</span>'
            '<span class="line"><span class="ln">2</span>\n</span>'
            '<span class="line"><span class="ln">3</span>x\n</span>',
            "42\n\nx",
        ),
        # Expressive Code has no line breaks between its line elements.
        (
            '<div class="ec-line"><div class="code">a</div></div>'
            '<div class="ec-line"><div class="code">  b</div></div>',
            "a\n  b",
        ),
    ],
)
def test_html_extractor_reads_line_wrappers_once(code: str, expected: str) -> None:
    _, markdown = extract_article_markdown(f"<main><h1>Doc</h1><pre>{code}</pre></main>")

    assert markdown == f"# Doc\n\n```\n{expected}\n```"


@pytest.mark.parametrize("inner", ["```", "````"])
def test_html_extractor_keeps_markdown_examples_out_of_the_outline(inner: str) -> None:
    example = f"{inner}python\n# Example comment\n{inner}"
    _, markdown = extract_article_markdown(
        f'<main><h1>Doc</h1><pre data-language="md">{example}</pre><h2>Next</h2></main>'
    )

    assert [heading["text"] for heading in extract_headings(markdown)] == ["Doc", "Next"]
    outer = inner + "`"
    assert f"{outer}md\n{example}\n{outer}" in markdown


def test_html_extractor_keeps_data_tables_that_contain_code() -> None:
    _, markdown = extract_article_markdown(
        "<main><h1>Doc</h1><table><tr><th>Name</th><th>Example</th></tr>"
        "<tr><td>7</td><td><pre>x</pre></td></tr></table></main>"
    )

    assert markdown == "# Doc\n\n| Name | Example |\n| --- | --- |\n| 7 | x |"


@pytest.mark.parametrize(
    "block",
    [
        '<h2 id="search-parameters">Topic</h2><p>Body text.</p>',
        '<section id="navigation"><h2>Topic</h2><p>Body text.</p></section>',
        # Sphinx before version 5 with docutils before 0.17
        '<div class="section" id="the-module-search-path"><h2>Topic</h2><p>Body text.</p></div>',
        '<h2><a id="menu"></a><span id="share">Topic</span></h2><p>Body text.</p>',
        '<dl><dt id="re.search">Topic</dt><dd>Body text.</dd></dl>',
    ],
    ids=["heading", "section", "sphinx-div", "anchor", "definition"],
)
def test_html_extractor_keeps_content_whose_id_names_its_topic(block: str) -> None:
    _, markdown = extract_article_markdown(
        f"<html><body><main><h1>Doc</h1><p>Intro.</p>{block}</main></body></html>"
    )
    assert "Topic" in markdown
    assert "Body text." in markdown


@pytest.mark.parametrize(
    "block",
    [
        '<div id="toc">Chrome</div>',
        '<div id="search-box">Chrome</div>',
        '<ul id="menu"><li>Chrome</li></ul>',
        '<section class="share-buttons">Chrome</section>',
        '<a class="skip-link" id="skip" href="#main">Chrome</a>',
    ],
)
def test_html_extractor_still_removes_labelled_chrome(block: str) -> None:
    _, markdown = extract_article_markdown(
        f"<html><body><main><h1>Doc</h1><p>Intro.</p>{block}<p>End.</p></main></body></html>"
    )
    assert "Chrome" not in markdown
    assert "Intro." in markdown and "End." in markdown


def test_table_cells_with_several_lines_stay_in_one_markdown_row() -> None:
    _, markdown = extract_article_markdown(
        """<main><h1>Doc</h1><table>
        <tr><th>Option</th><th>Meaning</th></tr>
        <tr><td><p>--a</p></td><td>
            <p>First, wrapped
               in the source.</p>
            <p>Second.</p>
        </td></tr>
        <tr><td>b<br>c</td><td><ul><li>one</li><li>two</li></ul></td></tr>
        </table></main>"""
    )

    assert markdown == (
        "# Doc\n\n"
        "| Option | Meaning |\n"
        "| --- | --- |\n"
        "| --a | First, wrapped in the source. Second. |\n"
        "| b c | one two |"
    )


def test_table_header_with_a_pipe_gets_one_separator_per_column() -> None:
    _, markdown = extract_article_markdown(
        "<main><h1>Doc</h1><table><tr><th>a|b</th><th>c</th></tr>"
        "<tr><td>1</td><td><b>2</b> or 3</td></tr></table></main>"
    )

    assert markdown == "# Doc\n\n| a\\|b | c |\n| --- | --- |\n| 1 | 2 or 3 |"


@pytest.mark.asyncio
async def test_localizes_safe_images_and_never_leaves_failed_hotlinks() -> None:
    png = b"\x89PNG\r\n\x1a\n" + b"safe"

    async def fetcher(url: str):
        if url.endswith("ok.png"):
            return SnapshotAsset(png, "image/png", "png")
        return None

    markdown, assets = await localize_snapshot_images(
        "![Diagram](https://cdn.example.com/ok.png)\n![Tracker](https://cdn.example.com/bad.svg)",
        "0123456789abcdef",
        fetcher=fetcher,
    )

    assert "https://cdn.example.com" not in markdown
    assert "/api/reading/materials/0123456789abcdef/assets/" in markdown
    assert "Image unavailable: Tracker" in markdown
    assert list(assets.values()) == [png]
