"""Regression cases for metadata derived from rendered review sites."""

import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from build_preview_review import generate, snapshot, source_route  # noqa: E402


def page(text, href="/setup/", heading="configuration"):
    return (
        "<header><p>Build timestamp</p></header>"
        '<main><h1 id="_top">Setup</h1><div class="sl-markdown-content">'
        f'<h2 id="{heading}">Configuration</h2><p>{text} <a href="{href}">Guide</a>.</p>'
        "<ul><li>First<ul><li>Nested</li></ul></li></ul>"
        "<table><tr><td>One</td><td>Two</td></tr></table>"
        "</div></main>"
    )


def write_page(site, route, html):
    file = site / route / "index.html"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(html, encoding="utf-8")
    return file


def test_snapshot_marks_real_blocks_and_tracks_link_only_changes():
    _, blocks, annotated = snapshot(page("选择模型"))
    _, changed, _ = snapshot(page("选择模型", "/new-setup/"))
    assert [block["text"] for block in blocks] == [
        "Setup",
        "Configuration",
        "选择模型 Guide.",
        "First",
        "Nested",
        "One Two",
    ]
    assert '<h2 id="configuration" data-review-block="review-2">' in annotated
    assert "<header><p>Build timestamp</p></header>" in annotated
    assert blocks[2]["section"] == "configuration"
    assert blocks[2]["signature"] != changed[2]["signature"]
    assert changed[2]["links"] == ["/new-setup/"]


def test_review_locales_moves_removals_and_unchanged_pages(tmp_path):
    base, dist = tmp_path / "base", tmp_path / "dist"
    for site in (base, dist):
        write_page(site, "", page("Homepage"))
    write_page(base, "zh-cn/setup", page("旧版"))
    write_page(base, "old", page("Remove"))
    added = write_page(dist, "zh-cn/new", page("新版", heading="new-configuration"))
    write_page(dist, "new", page("New page"))

    version = {"pr": 8, "head": "abc", "base": "def", "merge": "ghi"}
    source = "docs/src/content/docs/zh-cn/new.md"
    generate(dist, base, version, {"/zh-cn/new/": source}, {"/zh-cn/new/": "/zh-cn/setup/"}, True)

    metadata = json.loads((dist / "_preview/diff.json").read_text())
    changes = {item["route"]: item for item in metadata["pages"]}
    assert set(changes) == {"/new/", "/old/", "/zh-cn/new/"}
    assert changes["/old/"]["status"] == "deleted"
    assert changes["/new/"]["status"] == "added"
    assert changes["/zh-cn/new/"] == {
        "route": "/zh-cn/new/",
        "title": "Setup",
        "status": "moved",
        "sections": [{"id": "new-configuration", "title": "Configuration"}],
        "oldRoute": "/zh-cn/setup/",
        "source": source,
    }
    content = json.loads(added.with_name("__review.json").read_text())
    assert "旧版" in content["base"][2]["text"]
    assert "新版" in content["current"][2]["text"]
    assert metadata["shared"] and "/" in metadata["routes"]
    assert json.loads((dist / "_preview/version.json").read_text()) == version


def test_unavailable_baseline_still_metadata_and_previous_comparison(tmp_path):
    write_page(tmp_path, "", page("Homepage"))
    generate(tmp_path, None, {}, {}, {}, False)
    metadata = json.loads((tmp_path / "_preview/diff.json").read_text())
    assert not metadata["available"]
    assert metadata["pages"] == []
    assert metadata["routes"]["/"]["hash"]
    assert (tmp_path / "__review.json").is_file()
    assert source_route("docs/src/content/docs/zh-cn/setup/index.md") == "/zh-cn/setup/"


def test_multiline_code_nested_lists_and_updated_screenshot(tmp_path):
    markup = (
        '<main><pre><code><div class="ec-line">first</div><div class="ec-line">second</div></code></pre>'
        "<ul><li>Outer<ul><li>One</li></ul><ol><li>Two</li></ol></li></ul>"
        '<img src="/setup.png" alt="Settings" /></main>'
    )
    _, blocks, annotated = snapshot(markup)
    assert [block["text"] for block in blocks] == [
        "first\nsecond",
        "Outer",
        "One",
        "Two",
        "Settings",
    ]
    assert 'data-review-block="review-5"/>' in annotated

    base, dist = tmp_path / "base", tmp_path / "dist"
    for site in (base, dist):
        write_page(site, "", markup)
        (site / "setup.png").write_bytes(site.name.encode())
    generate(dist, base, {}, {}, {}, False)
    metadata = json.loads((dist / "_preview/diff.json").read_text())
    assert [(page["route"], page["status"]) for page in metadata["pages"]] == [("/", "modified")]
