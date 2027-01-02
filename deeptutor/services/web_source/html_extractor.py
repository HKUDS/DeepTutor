"""HTML-to-markdown extraction for documentation sites.

Strips navigation chrome, sidebars, and boilerplate, then converts the
main article content to clean markdown preserving structure.
"""

from __future__ import annotations

import html as _html
import logging
import re
from urllib.parse import urljoin, urlparse

logger = logging.getLogger(__name__)

# Tags to completely remove before extraction
_STRIP_TAGS = (
    "script",
    "style",
    "noscript",
    "nav",
    "header",
    "footer",
    "aside",
    "iframe",
    "svg",
    "form",
    "button",
    "input",
    "select",
)

# CSS-ish selectors (via XPath) that nominate possible article roots.  They are
# scored rather than treated as a first-match list: pages commonly contain an
# ``article`` teaser before their real ``main``, while article bodies are often
# nested inside a broader semantic container.
_CONTENT_XPATHS = [
    "//*[@itemprop='articleBody']",
    "//article",
    "//div[contains(@class, 'sl-markdown')]",
    "//div[contains(@class, 'theme-doc-markdown')]",
    "//div[contains(@class, 'markdown-body')]",
    "//div[contains(@class, 'md-content')]",
    "//*[@role='main']",
    "//main",
    "//*[@id='main-content']",
]
# Also matches layout classes (``justify-content-center``) and small boxes in the
# article (AsciiDoc puts a ``content`` div in every block), so a match only counts
# as the root when it holds most of the page's text.
_LOOSE_CONTENT_XPATH = "//div[contains(@class, 'content')]"

# Exact class/id components that normally identify navigation or page chrome.
# Splitting names on punctuation is deliberate: a raw substring check for
# ``header``/``toc`` also matches unrelated implementation names and can detach
# the article itself before content selection has a chance to see it.
_CHROME_NAME_PARTS = frozenset(
    {
        "backtotop",
        "breadcrumb",
        "breadcrumbs",
        "editsection",
        "editthispage",
        "footer",
        "lastupdated",
        "leftsidebar",
        "menu",
        "mobileheader",
        "navbar",
        "navbox",
        "navigation",
        "pagination",
        "printfooter",
        "rightsidebar",
        "search",
        "share",
        "sharing",
        "sidebar",
        "siteheader",
        "skiptocontent",
        "skiplink",
        "social",
        "socialicons",
        "sronly",
        "tableofcontents",
        "themetoggle",
        "toc",
        "toolbar",
    }
)
# Documentation generators give these elements an id made from their title, so
# ``id="search-parameters"`` names a topic and not a search box.
_ANCHOR_TAGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6", "section", "dt", "a", "span"})
_CHROME_ROLES = frozenset({"banner", "complementary", "contentinfo", "navigation", "search"})

# Classes highlighters put on the line numbers they print beside the code:
# Pygments, Rouge, Hexo, Chroma ("ln", "lnt") and the common React renderers.
_LINE_NUMBER_CLASSES = frozenset(
    {
        "gutter",
        "line-number",
        "linenos",
        "lineno",
        "linenumber",
        "ln",
        "lnt",
        "rouge-gutter",
    }
)

# Elements whose text is not joined to its neighbours inside a table cell.
_CELL_BREAK_TAGS = frozenset(
    {"br", "p", "div", "li", "ul", "ol", "dt", "dd", "pre", "blockquote", "table", "tr"}
)


# ── Navigation extraction ────────────────────────────────────────────

# XPath selectors for sidebar / navigation containers, in priority order.
# Checked before _STRIP_TAGS removes them.
_SIDEBAR_XPATHS = [
    # Docusaurus / Starlight
    "//nav[contains(@class, 'theme-doc-sidebar-menu')]",
    "//div[contains(@class, 'theme-doc-sidebar-container')]//nav",
    "//nav[contains(@class, 'sidebar')]//nav",
    # MkDocs
    "//div[contains(@class, 'md-sidebar--primary')]//nav",
    "//nav[contains(@class, 'md-nav--primary')]",
    # GitBook
    "//div[contains(@class, 'book-summary')]",
    "//nav[contains(@class, 'navigation-sidebar')]",
    # ReadTheDocs / Sphinx
    "//div[contains(@class, 'wy-nav-side')]//ul",
    "//div[contains(@class, 'sphinxsidebar')]",
    # VuePress / VitePress
    "//div[contains(@class, 'sidebar')]//nav",
    # Generic fallbacks (nav before aside — aside often matches right-side TOC)
    "//nav[contains(@class, 'sidebar')]",
    "//aside[contains(@class, 'sidebar')]",
    "//div[contains(@class, 'toc-tree')]",
]


# Tags whose subtrees _walk should NOT descend into.  Any element not in
# this set gets recursed into, catching custom-element components from
# Astro/Starlight, web-components, etc. that a static tag-allowlist would miss.
_WALK_SKIP_TAGS = frozenset(
    {
        "script",
        "style",
        "svg",
        "input",
        "button",
        "form",
        "meta",
        "link",
        "br",
        "hr",
        "img",
    }
)


def extract_navigation(raw_html: str, base_url: str) -> list[dict]:
    """Extract navigation links from a doc-site page sidebar.

    Returns a flat ordered list of ``{title, url, path, depth}`` dicts,
    preserving the sidebar's visual order and nesting depth.  Falls back
    to an empty list when no sidebar container is found.

    Must be called on the **raw** HTML (before :func:`extract_article_markdown`
    strips ``nav``/``aside`` elements).
    """
    from urllib.parse import urljoin, urlparse

    from lxml import html as lxml_html  # nosec B410 - HTML parser, not XML

    try:
        tree = lxml_html.fromstring(raw_html)
    except Exception:
        return []

    # Try each selector until we extract enough links from one.
    # A selector might match the wrong container (e.g. right-side TOC)
    # and yield no usable links — keep trying the next one.
    links: list[dict] = []
    seen: set[str] = set()

    def _walk(el, depth: int):
        """Recursively walk sidebar DOM, emitting links with depth info."""
        for child in el:
            tag = _tag_name(child)
            if not tag:
                continue

            # Anchor: emit a navigation entry.
            if tag == "a":
                href = (child.get("href") or "").strip()
                title = child.text_content().strip()
                if not href or not title or href.startswith("#"):
                    _walk(child, depth)
                    continue
                lower = href.lower()
                if lower.startswith(("javascript:", "mailto:", "tel:", "data:")):
                    continue
                absolute = urljoin(base_url, href.split("#")[0])
                parsed = urlparse(absolute)
                if parsed.scheme.lower() not in ("http", "https"):
                    continue
                if absolute in seen:
                    continue
                seen.add(absolute)
                links.append(
                    {
                        "title": title,
                        "url": absolute,
                        "path": parsed.path,
                        "depth": depth,
                    }
                )

            elif tag in ("ul", "ol"):
                _walk(child, depth + 1)
            elif tag not in _WALK_SKIP_TAGS:
                # Descend into any container we don't explicitly skip.
                # This catches custom-element components (Astro/Starlight,
                # web-components) that would be missed by a static tag list.
                _walk(child, depth)

    for xp in _SIDEBAR_XPATHS:
        found = tree.xpath(xp)
        if not found:
            continue
        # Walk the first matched element.
        links.clear()
        seen.clear()
        _walk(found[0], -1)
        if len(links) >= 2:
            break  # got a real sidebar

    if len(links) < 2:
        return []

    # Normalize depths so the shallowest link is at depth 0.
    min_depth = min(lnk["depth"] for lnk in links)
    if min_depth > 0:
        for lnk in links:
            lnk["depth"] -= min_depth

    return links


def extract_headings(markdown: str) -> list[dict]:
    """Extract ATX-style headings from markdown text.

    Returns a list of ``{level, text, slug}`` dicts.  Code-fence aware:
    ``#`` characters inside fenced blocks are ignored.

    Used for the current-page table of contents.
    """
    headings: list[dict] = []
    fence_length = 0

    for line in markdown.split("\n"):
        stripped = line.lstrip()
        if fence_length:
            closing = stripped.rstrip()
            if len(closing) >= fence_length and not closing.strip("`"):
                fence_length = 0
            continue
        if stripped.startswith("```"):
            fence_length = len(stripped) - len(stripped.lstrip("`"))
            continue
        m = re.match(r"^(#{1,6})\s+(.+)$", line)
        if m:
            level = len(m.group(1))
            text = m.group(2).strip()
            # Remove trailing markdown (links, formatting)
            clean = re.sub(r"\[([^]]*)\]\([^)]*\)", r"\1", text)
            clean = re.sub(r"[*`_~]", "", clean).strip()
            slug = re.sub(r"[^a-z0-9\s-]", "", clean.lower())
            slug = re.sub(r"\s+", "-", slug).strip("-")
            headings.append({"level": level, "text": clean, "slug": slug})

    return headings


def _tag_name(el) -> str:
    """Return a lower-case HTML tag, or ``""`` for comments/PI nodes.

    lxml represents comments with a callable sentinel in ``node.tag``.  Treating
    it as a string raises during conversion; callers then fell back to a regex
    text dump that flattened every heading and retained the whole page chrome.
    """
    tag = getattr(el, "tag", "")
    return tag.lower() if isinstance(tag, str) else ""


def _content_score(el) -> tuple[int, int, int]:
    """Rank a possible article root by prose, structure, then total text."""
    paragraphs = el.xpath(".//p")
    prose_chars = sum(len(re.sub(r"\s+", " ", row.text_content()).strip()) for row in paragraphs)
    heading_count = len(el.xpath(".//h1 | .//h2 | .//h3 | .//h4 | .//h5 | .//h6"))
    text_chars = len(re.sub(r"\s+", " ", el.text_content()).strip())
    # Paragraph prose is a stronger article signal than a link-heavy menu.  A
    # heading bonus keeps documentation pages useful even when their content is
    # mostly lists and code rather than conventional paragraphs.
    return (prose_chars * 4 + heading_count * 400 + text_chars, prose_chars, heading_count)


def _select_content_element(tree):
    """Choose the strongest semantic/content candidate from the document."""
    semantic = [el for xpath in _CONTENT_XPATHS for el in tree.xpath(xpath)]
    best = max([*semantic, *tree.xpath(_LOOSE_CONTENT_XPATH)], key=_content_score, default=None)
    if best is not None and best in semantic:
        return best
    body = tree.xpath("//body")
    root = body[0] if body else tree
    if best is not None and _readable_length(best) * 2 >= _readable_length(root):
        return best
    return root


def _readable_length(el) -> int:
    """Length of the text left after dropping stripped tags and page chrome."""
    total = len((el.text or "").strip())
    for child in el:
        tag = _tag_name(child)
        if tag and tag not in _STRIP_TAGS and not _looks_like_chrome(child):
            total += _readable_length(child)
        total += len((child.tail or "").strip())
    return total


def _looks_like_chrome(el) -> bool:
    """Whether an element is labelled as navigation or surrounding chrome."""
    role = str(el.get("role") or "").strip().lower()
    if role in _CHROME_ROLES:
        return True
    names = (el.get("class") or "").lower()
    # Older Sphinx releases write <div class="section" id="...">.
    if _tag_name(el) not in _ANCHOR_TAGS and "section" not in names.split():
        names = f"{names} {(el.get('id') or '').lower()}"
    parts = set(re.findall(r"[a-z0-9]+", names))
    # Keep both components (``sidebar`` in ``docs-sidebar``) and collapsed CSS
    # names (``backtotop`` in ``back-to-top``).  Exact matching at both levels
    # avoids the destructive false positives caused by raw substring checks.
    parts.update(re.sub(r"[^a-z0-9]", "", name) for name in names.split())
    return bool(parts & _CHROME_NAME_PARTS)


def _remove_element(el) -> None:
    """Detach an lxml element while preserving its following text."""
    parent = el.getparent()
    if parent is not None:
        if el.tail:
            previous = el.getprevious()
            if previous is not None:
                previous.tail = (previous.tail or "") + el.tail
            else:
                parent.text = (parent.text or "") + el.tail
        parent.remove(el)


def extract_article_markdown(raw_html: str, base_url: str = "") -> tuple[str, str]:
    """Extract ``(title, markdown)`` from a doc-site HTML page.

    Falls back to full-body text if no article container is found, but
    always strips navigation, scripts, and other boilerplate first.
    """
    from lxml import html as lxml_html  # nosec B410 - HTML parser, not XML

    title = ""
    try:
        tree = lxml_html.fromstring(raw_html)
    except Exception:
        # Malformed HTML — fall back to regex title extraction
        m = re.search(r"<title[^>]*>(.*?)</title>", raw_html, re.I | re.S)
        if m:
            title = re.sub(r"\s+", " ", m.group(1)).strip()
        # Crude strip of tags
        text = re.sub(r"<[^>]+>", " ", raw_html)
        text = _html.unescape(text)
        text = re.sub(r"\s+", " ", text).strip()
        return title, text

    # Title from <title> tag or first <h1>
    title_els = tree.xpath("//title/text()")
    if title_els:
        title = re.sub(r"\s+", " ", title_els[0]).strip()
        # Strip site suffix like " | DeepTutor"
        title = re.sub(r"\s*[|｜]\s*[^|]+$", "", title).strip()

    # Select before pruning.  Cleanup selectors are necessarily heuristic, and
    # mutating the whole document first can detach the only useful root because
    # a framework happened to use a chrome-like word in an ancestor class.
    content_el = _select_content_element(tree)

    # Remove boilerplate elements within the selected article only.  Site-wide
    # navigation is normally outside this root; these rules handle embedded
    # tables of contents, sharing toolbars, and footer/navigation widgets.
    for tag in _STRIP_TAGS:
        for el in content_el.xpath(f".//{tag}"):
            _remove_element(el)

    # Remove aria-hidden elements (decorative, screen-reader text)
    for el in content_el.xpath(".//*[@aria-hidden='true']"):
        _remove_element(el)

    for el in content_el.xpath(".//*"):
        if _looks_like_chrome(el):
            _remove_element(el)

    # Convert to markdown
    md = _element_to_markdown(content_el, base_url=base_url)
    md = _clean_markdown(md)

    if not title:
        h1 = content_el.xpath(".//h1/text()")
        if h1:
            title = h1[0].strip()

    if title and not md.lstrip().startswith("#"):
        md = f"# {title}\n\n{md}"

    return title, md


def _is_line_numbers(el) -> bool:
    """Whether a highlighter marked an element as line numbers.

    Only digits count, so a class name reused for real code never drops it.
    """
    classes = (el.get("class") or "").split()
    return not _LINE_NUMBER_CLASSES.isdisjoint(classes) and bool(
        re.fullmatch(r"[\s\d]*", el.text_content())
    )


def _pre_to_text(el) -> str:
    """Extract text from a <pre> element, preserving code line structure.

    Modern doc-site code blocks (Expressive Code, Shiki, Prism) wrap each
    line in a ``<div class="ec-line">``, ``<span class="line">``, or similar
    container with *no* inter-line whitespace.  ``text_content()`` would
    mash everything onto one line.  This helper detects those wrappers and
    inserts real newlines.  Line numbers are not part of the code.
    """
    for node in el.xpath(".//*[@class]"):
        if _is_line_numbers(node):
            _remove_element(node)

    # Walk descendants in document order, converting <br> to newlines
    # without duplicating el.text or including el.tail outside the <pre>.
    parts: list[str] = []

    rows: list[tuple[int, int]] = []
    line_classes = {"line", "token-line", "code-line", "ec-line", "gatsby-highlight-code-line"}

    def _walk_pre(node, in_row: bool = False) -> None:
        if node.text:
            parts.append(node.text)
        for child in node:
            tag = _tag_name(child)
            if tag == "br":
                parts.append("\n")
            elif tag and tag not in _STRIP_TAGS:
                is_row = (
                    not in_row
                    and tag in {"div", "span"}
                    and not line_classes.isdisjoint((child.get("class") or "").split())
                )
                start = len(parts)
                _walk_pre(child, in_row or is_row)
                if is_row:
                    rows.append((start, len(parts)))
            if child.tail:
                parts.append(child.tail)

    _walk_pre(el)
    if not rows:
        return "".join(parts)
    # Keep real breaks and indentation. Only infer missing separators if
    # the wrappers cover every non-whitespace token in the block.
    output: list[str] = []
    cursor = 0
    for index, (start, end) in enumerate(rows):
        gap = "".join(parts[cursor:start])
        if gap.strip():
            return "".join(parts)
        if index and "\n" not in gap and not output[-1].endswith("\n"):
            output.append("\n")
        output.extend((gap, "".join(parts[start:end])))
        cursor = end
    tail = "".join(parts[cursor:])
    if tail.strip():
        return "".join(parts)
    return "".join(output) + tail


def _element_to_markdown(el, base_url: str = "") -> str:
    """Recursively convert an lxml element to markdown text.

    Correctly preserves inter-element whitespace by including both
    ``el.text`` (text before the first child) and each ``child.tail``
    (text after a child element).  This fixes the missing-space bug where
    inline markup like ``word<strong>bold</strong>word`` collapsed into
    ``word**bold**word``.
    """
    parts: list[str] = []

    # Text before the first child element (el.text).
    if el.text:
        parts.append(el.text)

    for child in el:
        tag = _tag_name(child)
        if not tag:
            # Comments and processing instructions are metadata, not readable
            # prose. Their tail can contain real text and must still survive.
            if child.tail:
                parts.append(child.tail)
            continue
        if tag in _STRIP_TAGS:
            # Still need to preserve the tail of a stripped element.
            if child.tail:
                parts.append(child.tail)
            continue

        if tag == "table":
            code_md = _code_table_to_markdown(child, base_url)
            if code_md is not None:
                parts.append(f"\n\n{code_md}\n\n")
                if child.tail:
                    parts.append(child.tail)
                continue

        text = _element_to_markdown(child, base_url=base_url)

        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            level = int(tag[1])
            heading_text = child.text_content().strip()
            heading_text = re.sub(r"\s*Section titled.*$", "", heading_text).strip()
            parts.append(f"\n\n{'#' * level} {heading_text}\n\n")
        elif tag == "p":
            parts.append(f"\n\n{text}\n\n")
        elif tag == "pre":
            code = _pre_to_text(child).strip("\r\n")
            # Detect language from data-language attr, class, or child classes
            lang = child.get("data-language", "") or ""
            if not lang:
                classes = child.get("class", "") or " ".join(
                    c.get("class", "") or "" for c in child.iterchildren()
                )
                for m in re.finditer(r"(?:language-|lang-)(\w+)", classes):
                    lang = m.group(1)
                    break
            # Markdown tutorials can contain fenced examples inside <pre>.
            longest = max((len(run) for run in re.findall(r"`+", code)), default=0)
            fence = "`" * max(3, longest + 1)
            parts.append(f"\n\n{fence}{lang}\n{code}\n{fence}\n\n")
        elif tag == "code" and child.xpath(".//pre"):
            # Rouge with line numbers: <code><table>...<pre>.
            parts.append(text)
        elif tag == "code":
            # Inline code (not inside pre).
            code_text = child.text_content().strip()
            if code_text:
                parts.append(f"`{code_text}`")
            else:
                parts.append(text)
        elif tag in ("ul", "ol"):
            items = _list_to_markdown(child, ordered=(tag == "ol"), base_url=base_url)
            parts.append(f"\n\n{items}\n\n")
        elif tag == "blockquote":
            quoted = "\n".join(f"> {line}" for line in text.strip().split("\n"))
            parts.append(f"\n\n{quoted}\n\n")
        elif tag == "hr":
            parts.append("\n\n---\n\n")
        elif tag == "br":
            parts.append("\n")
        elif tag == "table":
            table_md = _table_to_markdown(child)
            if table_md:
                parts.append(f"\n\n{table_md}\n\n")
        elif tag == "a":
            href = child.get("href", "")
            link_text = child.text_content().strip()
            if href and link_text and not href.startswith("#"):
                href = _normalise_captured_url(href, base_url)
                parts.append(f"[{link_text}]({href})")
            elif link_text:
                parts.append(link_text)
        elif tag in ("strong", "b"):
            t = child.text_content().strip()
            if t:
                parts.append(f"**{t}**")
        elif tag in ("em", "i"):
            t = child.text_content().strip()
            if t:
                parts.append(f"*{t}*")
        elif tag == "img":
            alt = child.get("alt", "")
            src = child.get("src", "")
            if src:
                src = _normalise_captured_url(src, base_url)
                parts.append(f"![{alt}]({src})")
        else:
            # ``text`` already includes ``child.text``.
            parts.append(text)

        # Crucial: preserve the tail text (whitespace + text after this child).
        if child.tail:
            parts.append(child.tail)

    return "".join(parts)


def _normalise_captured_url(value: str, base_url: str) -> str:
    candidate = str(value or "").strip()
    if not candidate or candidate.startswith("#") or not base_url:
        return candidate
    parsed = urlparse(candidate)
    if parsed.scheme and parsed.scheme.lower() not in {"http", "https"}:
        return candidate
    return urljoin(base_url, candidate)


def _list_to_markdown(el, ordered: bool = False, base_url: str = "") -> str:
    """Convert a <ul> or <ol> element to markdown."""
    lines: list[str] = []
    idx = 0
    for child in el:
        if _tag_name(child) == "li":
            idx += 1
            prefix = f"{idx}. " if ordered else "- "
            text = _element_to_markdown(child, base_url=base_url).strip()
            # Handle nested lists
            text = text.replace("\n", "\n  ")
            lines.append(f"{prefix}{text}")
    return "\n".join(lines)


def _code_table_to_markdown(el, base_url: str) -> str | None:
    """Convert a <table> that only lays out one code block, else ``None``.

    Pygments, Rouge, Hexo and Chroma print line numbers by putting a gutter
    cell next to the cell with the code.  As a markdown table, the code would
    lose its line structure and its fence.  One header cell is a file name.
    """
    if not el.xpath(".//pre") or len(el.xpath(".//th")) > 1:
        return None
    gutters = []
    content = []
    for cell in el.xpath("./tr/td | ./*/tr/td"):
        text = cell.text_content().split()
        if all(word.isdigit() for word in text) and any(
            _is_line_numbers(node) for node in cell.xpath("self::* | .//*")
        ):
            gutters.append(cell)
        elif text:
            content.append(cell)
    if len(content) != 1:
        return None
    blocks = content[0].xpath(".//pre")
    if not blocks or blocks[0].text_content().split() != content[0].text_content().split():
        return None
    for gutter in gutters:
        _remove_element(gutter)
    return _element_to_markdown(el, base_url=base_url)


def _cell_text(node) -> str:
    """Text of a table cell, with a space where a line or block ends."""
    text = (node.text or "") if _tag_name(node) else ""
    text += "".join(_cell_text(child) + (child.tail or "") for child in node)
    return f" {text} " if _tag_name(node) in _CELL_BREAK_TAGS else text


def _table_to_markdown(el) -> str:
    """Best-effort conversion of a <table> to markdown table."""
    rows = []
    header_cols = 0
    for tr in el.xpath(".//tr"):
        cells = []
        for cell in tr.xpath(".//td | .//th"):
            # A Markdown table row cannot span lines.
            cells.append(" ".join(_cell_text(cell).split()).replace("|", "\\|"))
        if cells:
            header_cols = header_cols or len(cells)
            rows.append("| " + " | ".join(cells) + " |")
    if not rows:
        return ""
    # Add header separator after first row
    separator = "| " + " | ".join(["---"] * header_cols) + " |"
    rows.insert(1, separator)
    return "\n".join(rows)


def _clean_markdown(md: str) -> str:
    """Normalize whitespace, collapse excessive blank lines."""
    # Decode HTML entities that survived
    md = _html.unescape(md)
    # Remove line-end indentation before collapsing blank lines. Pretty-printed
    # HTML leaves spaces on otherwise empty lines, which would hide them from a
    # newline-only regex and produce a very sparse reading view.
    lines = [line.rstrip() for line in md.split("\n")]
    md = "\n".join(lines)
    md = re.sub(r"\n{3,}", "\n\n", md)
    return md.strip()


def extract_page_language_and_alternates(
    raw_html: str,
    base_url: str = "",
) -> tuple[str, dict[str, str]]:
    """Extract page language attribute and alternate hreflang URLs.

    Returns:
        tuple of (language_code, {normalized_hreflang: absolute_url})
    """
    from urllib.parse import urldefrag, urljoin

    from lxml import html as lxml_html  # nosec B410 - HTML parser, not XML

    from deeptutor.services.web_source.bilingual import normalize_language

    language = ""
    alternates: dict[str, str] = {}

    if not raw_html:
        return language, alternates

    try:
        tree = lxml_html.fromstring(raw_html)
    except Exception:
        return language, alternates

    # 1. Page language from <html lang="..."> or <html xml:lang="...">
    html_lang = tree.get("lang") or tree.get("xml:lang") or ""
    if html_lang:
        language = normalize_language(html_lang)

    # 2. Fall back to <meta http-equiv="content-language" content="..."> or <meta name="language" content="...">
    if not language:
        meta_nodes = tree.xpath("//meta[@http-equiv or @name]")
        for meta in meta_nodes:
            equiv = (meta.get("http-equiv") or meta.get("name") or "").strip().lower()
            if equiv in ("content-language", "language"):
                content = (meta.get("content") or "").strip()
                if content:
                    language = normalize_language(content)
                    break

    # 3. Alternate links: <link rel="alternate" hreflang="..." href="...">
    link_nodes = tree.xpath("//link[contains(@rel, 'alternate') and @hreflang and @href]")
    for link in link_nodes:
        hreflang = (link.get("hreflang") or "").strip()
        href = (link.get("href") or "").strip()
        if not hreflang or not href or hreflang.lower() in ("x-default", "default"):
            continue
        norm_lang = normalize_language(hreflang)
        if not norm_lang:
            continue
        href, _ = urldefrag(href)
        if base_url:
            resolved = urljoin(base_url, href)
        else:
            resolved = href
        alternates[norm_lang] = resolved

    return language, alternates
