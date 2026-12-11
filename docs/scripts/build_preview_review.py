"""Add review data to a checked Astro preview without changing the source pages."""

from dataclasses import dataclass, field
from difflib import SequenceMatcher
from hashlib import sha256
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import quote, unquote, urlsplit

HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
BLOCKS = HEADINGS | {"p", "li", "pre", "tr", "img", "hr", "dt", "dd"}
VOID = {
    "area",
    "base",
    "br",
    "col",
    "embed",
    "hr",
    "img",
    "input",
    "link",
    "meta",
    "param",
    "source",
    "track",
    "wbr",
}
SKIP = {"script", "style", "template", "button", "svg"}
CONTENT_PREFIX = "docs/src/content/docs/"


@dataclass
class Element:
    tag: str
    attrs: dict = field(default_factory=dict)
    end_of_open: int = 0
    children: list = field(default_factory=list)

    def walk(self):
        yield self
        for child in self.children:
            if isinstance(child, Element):
                yield from child.walk()

    def content(self, *, skip_lists=False):
        if (
            self.tag in SKIP
            or self.attrs.get("aria-hidden") == "true"
            or (skip_lists and self.tag in {"ol", "ul"})
        ):
            return "", [], ""
        parts, links, structure = [], [], []
        for child in self.children:
            if isinstance(child, str):
                parts.append(child)
            else:
                text, urls, markup = child.content(skip_lists=skip_lists)
                parts.append(text)
                links.extend(urls)
                structure.append(markup)
        if self.tag in {"a", "img"}:
            target = self.attrs.get("href" if self.tag == "a" else "src")
            if target:
                links.insert(0, target)
        if self.tag == "img":
            parts.append(self.attrs.get("alt") or "")
        if "ec-line" in (self.attrs.get("class") or "").split():
            parts.append("\n")
        elif self.tag in {"td", "th", "br"}:
            parts.append(" ")
        semantic = (
            self.tag if self.tag in BLOCKS | {"a", "em", "strong", "code", "td", "th", "br"} else ""
        )
        attrs = [
            self.attrs.get(key)
            for key in ("colspan", "rowspan", "start", "type")
            if self.attrs.get(key) is not None
        ]
        fingerprint = "".join(structure)
        if semantic:
            fingerprint = f"<{semantic}:{attrs}>{fingerprint}</{semantic}>"
        return "".join(parts), links, fingerprint


class Document(HTMLParser):
    def __init__(self, source):
        super().__init__()
        self.lines = [0, *(match.end() for match in re.finditer("\n", source))]
        self.root = Element("")
        self.stack = [self.root]
        self.feed(source)
        self.close()

    def add(self, tag, attrs):
        line, column = self.getpos()
        opening = self.get_starttag_text()
        end = self.lines[line - 1] + column + len(opening) - (2 if opening.endswith("/>") else 1)
        node = Element(tag, dict(attrs), end)
        self.stack[-1].children.append(node)
        return node

    def handle_starttag(self, tag, attrs):
        node = self.add(tag, attrs)
        if tag not in VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.add(tag, attrs)

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                break

    def handle_data(self, data):
        self.stack[-1].children.append(data)


def digest(data):
    return sha256(json.dumps(data, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def snapshot(source):
    root = Document(source).root
    title_element = next((node for node in root.walk() if node.tag == "h1"), None)
    title = " ".join(title_element.content()[0].split()) if title_element else ""
    content = next(
        (
            node
            for node in root.walk()
            if "sl-markdown-content" in (node.attrs.get("class") or "").split()
        ),
        None,
    )
    if content is None:
        content = next((node for node in root.walk() if node.tag == "main"), None)
    if content is None:
        return None

    blocks, insertions = [], []
    section, heading = "", title
    # Starlight renders the title outside its Markdown container.
    if title_element is not None and not any(node is title_element for node in content.walk()):
        sequence = [title_element, content]
    else:
        sequence = [content]

    def collect(node):
        nonlocal section, heading
        if (
            node.tag in SKIP | {"nav", "footer"}
            or node.attrs.get("aria-hidden") == "true"
            or (node.tag == "header" and "nav" in (node.attrs.get("class") or "").split())
        ):
            return
        if node.tag in BLOCKS:
            raw, links, structure = node.content(skip_lists=node.tag == "li")
            text = raw.strip() if node.tag == "pre" else " ".join(raw.split())
            if node.tag in HEADINGS:
                section = node.attrs.get("id") or ""
                heading = text
            if text or links or node.tag == "hr":
                identifier = f"review-{len(blocks) + 1}"
                blocks.append(
                    {
                        "id": identifier,
                        "section": section,
                        "title": heading,
                        "kind": node.tag,
                        "text": text,
                        "links": links,
                        "signature": digest([node.tag, text, links, structure]),
                    }
                )
                insertions.append((node.end_of_open, identifier))
            if node.tag != "li":
                return
            # A list item owns its prose. Nested list items get their own targets.
            collect_nested_lists(node)
            return
        for child in node.children:
            if isinstance(child, Element):
                collect(child)

    def collect_nested_lists(node):
        for child in node.children:
            if isinstance(child, Element):
                if child.tag in {"ol", "ul"}:
                    collect(child)
                elif child.tag not in SKIP:
                    collect_nested_lists(child)

    for node in sequence:
        collect(node)
    for offset, identifier in sorted(insertions, reverse=True):
        source = source[:offset] + f' data-review-block="{identifier}"' + source[offset:]
    return title, blocks, source


def scan(directory, *, mark=False):
    pages = {}
    assets = {}
    for file in sorted(directory.rglob("index.html")):
        route = "/" + "/".join(quote(segment) for segment in file.relative_to(directory).parts[:-1])
        if route != "/":
            route += "/"
        result = snapshot(file.read_text(encoding="utf-8"))
        if result is None:
            continue
        title, blocks, html = result
        for block in blocks:
            hashes = []
            for link in block["links"]:
                try:
                    url = urlsplit(link)
                except ValueError:
                    continue
                path = Path(unquote(url.path).lstrip("/"))
                if (
                    url.scheme
                    or url.netloc
                    or not url.path.startswith("/")
                    or ".." in path.parts
                    or path.suffix.lower()
                    not in {".svg", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".avif"}
                ):
                    continue
                if path not in assets:
                    target = directory / path
                    assets[path] = (
                        sha256(target.read_bytes()).hexdigest() if target.is_file() else None
                    )
                hashes.append(assets[path])
            if hashes:
                block["signature"] = digest([block["signature"], hashes])
        pages[route] = (title, blocks, file)
        if mark:
            file.write_text(html, encoding="utf-8")
    return pages


def source_route(path):
    if not path.startswith(CONTENT_PREFIX) or Path(path).suffix not in {".md", ".mdx"}:
        return None
    parts = Path(path[len(CONTENT_PREFIX) :]).with_suffix("").parts
    if parts[-1] == "index":
        parts = parts[:-1]
    return "/" + "".join(quote(part) + "/" for part in parts)


def git_changes(base, merge):
    fields = (
        subprocess.check_output(
            ["git", "diff", "--name-status", "-z", "-M", base, merge],
        )
        .decode()
        .split("\0")[:-1]
    )
    names, moved, shared = {}, {}, False
    fields = iter(fields)
    for status in fields:
        old_path = next(fields)
        path = next(fields) if status.startswith(("R", "C")) else old_path
        route, old_route = source_route(path), source_route(old_path)
        if route:
            names[route] = path
        elif path.startswith(("docs/", "assets/")):
            shared = True
        if status.startswith("R") and route and old_route and route != old_route:
            moved[route] = old_route
    return names, moved, shared


def signatures(blocks):
    return [block["signature"] for block in blocks]


def changed_sections(before, after):
    sections = {}
    for op, old_start, _, start, end in SequenceMatcher(
        a=signatures(before),
        b=signatures(after),
        autojunk=False,
    ).get_opcodes():
        if op == "equal":
            continue
        matches = after[start:end]
        if not matches and after:
            old_section = before[old_start]["section"]
            matches = [block for block in after if old_section and block["section"] == old_section]
            matches = matches[:1] or after[max(0, start - 1) : max(0, start - 1) + 1]
        for block in matches:
            if block["section"]:
                sections[block["section"]] = block["title"]
    return [{"id": identifier, "title": title} for identifier, title in sections.items()]


def write_json(path, data):
    path.write_text(
        json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8"
    )


def generate(dist, baseline, version, names, moves, shared):
    before = scan(baseline) if baseline else {}
    current = scan(dist, mark=True)
    moves = {
        new: old
        for new, old in moves.items()
        if new in current and old in before and (old not in current or new not in before)
    }
    changes, routes = [], {}
    for route, (title, blocks, file) in current.items():
        old_route = moves.get(route, route)
        _, prior, _ = before.get(old_route, ("", [], None))
        write_json(file.with_name("__review.json"), {"base": prior, "current": blocks})
        routes[route] = {"title": title, "hash": digest(signatures(blocks))}
        if baseline and (
            route in moves or route not in before or signatures(prior) != signatures(blocks)
        ):
            status = "moved" if route in moves else "added" if route not in before else "modified"
            row = {
                "route": route,
                "title": title,
                "status": status,
                "sections": changed_sections(prior, blocks),
            }
            if status == "moved":
                row["oldRoute"] = old_route
            changes.append(row)
    for route in sorted(before.keys() - current.keys() - set(moves.values())):
        changes.append(
            {"route": route, "title": before[route][0], "status": "deleted", "sections": []}
        )
    for row in changes:
        if row["route"] in names:
            row["source"] = names[row["route"]]
    meta = dist / "_preview"
    meta.mkdir(exist_ok=True)
    write_json(meta / "version.json", version)
    write_json(
        meta / "diff.json",
        {"available": baseline is not None, "pages": changes, "routes": routes, "shared": shared},
    )
    with (dist / "_headers").open("a", encoding="utf-8") as headers:
        for pattern in ("/_preview/*", "/__review.json", "/*/__review.json"):
            headers.write(
                f"\n{pattern}\n  Access-Control-Allow-Origin: *\n  Cache-Control: no-store\n"
            )


if __name__ == "__main__":
    site = Path(sys.argv[1])
    baseline_path = Path(sys.argv[2]) if len(sys.argv) > 2 else None
    merge = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    base = subprocess.check_output(["git", "rev-parse", "HEAD^1"], text=True).strip()
    version = {
        "pr": int(os.environ["PR_NUMBER"]),
        "head": os.environ["PR_HEAD"],
        "base": base,
        "merge": merge,
    }
    generate(site, baseline_path, version, *git_changes(base, merge))
