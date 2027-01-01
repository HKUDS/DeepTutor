"""The account's own HTML pages, saved from create mode.

Each page is one self-contained file at ``html_pages/<name>/index.html`` with a
small ``page.json`` beside it. The web client only ever shows a page inside a
sandboxed frame without network access, so a page that needs another file would
silently break there; ``check_page`` refuses it while it can still be fixed.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import shutil
from typing import Any

_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_DOCTYPE_RE = re.compile(r"\s*<!doctype html>", re.IGNORECASE)
_CSS_RESOURCE_RE = re.compile(r"@import\s|url\(\s*['\"]?(?!data:|#)[a-z0-9./]", re.IGNORECASE)
_RESOURCE_ATTRS = ("src", "href", "poster", "srcset", "action", "xlink:href")
_UNSUPPORTED_TAGS = {"base", "iframe", "object", "embed", "form"}


class PageNotFoundError(Exception):
    pass


class _Reader(HTMLParser):
    """Collects the title and refuses what cannot work inside the sandbox."""

    def __init__(self) -> None:
        super().__init__()
        self.title = ""
        self.has_root = False
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        self.has_root = self.has_root or tag == "html"
        self._in_title = tag == "title" and not self.title
        if tag in _UNSUPPORTED_TAGS or (
            tag == "meta" and (values.get("http-equiv") or "").lower() == "refresh"
        ):
            raise ValueError(f"<{tag}> does not work in an offline page. Remove it.")
        for attr in _RESOURCE_ATTRS:
            value = (values.get(attr) or "").strip()
            if value and not value.startswith(("#", "data:")):
                raise ValueError(f"<{tag} {attr}> must be inlined. The page runs without network.")

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data


def check_page(html: str) -> str:
    """The page's title; raises ``ValueError`` when the page cannot stand alone."""
    reader = _Reader()
    reader.feed(html)
    reader.close()
    if not _DOCTYPE_RE.match(html) or not reader.has_root:
        raise ValueError("content must be a complete HTML document starting with <!doctype html>.")
    if _CSS_RESOURCE_RE.search(html):
        raise ValueError("CSS @import and url() must not load other files. Inline them.")
    title = " ".join(reader.title.split())
    if not title:
        raise ValueError("content needs a <title>, which is shown as the page's name.")
    return title


@dataclass(slots=True)
class HtmlPage:
    name: str
    title: str
    description: str
    updated_at: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class HtmlPageService:
    """Pages belong to the account, like its personas, not to one workspace."""

    def __init__(self, root: Path | None = None) -> None:
        if root is None:
            from deeptutor.services.path_service import get_path_service
            from deeptutor.services.workspace.context import WorkspacePathService

            paths = get_path_service()
            if isinstance(paths, WorkspacePathService):
                paths = paths.account
            root = paths.get_workspace_dir() / "html_pages"
        self._root = root

    def _folder(self, name: str) -> Path:
        if not _NAME_RE.fullmatch(name):
            raise PageNotFoundError(name)
        return self._root / name

    def _read(self, folder: Path) -> HtmlPage | None:
        try:
            data = json.loads((folder / "page.json").read_text(encoding="utf-8"))
            return HtmlPage(
                name=folder.name,
                title=str(data["title"]),
                description=str(data["description"]),
                updated_at=str(data["updated_at"]),
            )
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def list_pages(self) -> list[HtmlPage]:
        if not self._root.is_dir():
            return []
        pages = [page for folder in self._root.iterdir() if (page := self._read(folder))]
        return sorted(pages, key=lambda page: page.updated_at, reverse=True)

    def exists(self, name: str) -> bool:
        return self._folder(name).is_dir()

    def get(self, name: str) -> tuple[HtmlPage, str]:
        folder = self._folder(name)
        page = self._read(folder)
        if page is None:
            raise PageNotFoundError(name)
        try:
            return page, (folder / "index.html").read_text(encoding="utf-8")
        except OSError:
            raise PageNotFoundError(name) from None

    def save(self, name: str, *, description: str, html: str) -> HtmlPage:
        page = HtmlPage(name, check_page(html), description, datetime.now(UTC).isoformat())
        folder = self._folder(name)
        folder.mkdir(parents=True, exist_ok=True)
        files = {
            "index.html": html,
            "page.json": json.dumps(page.to_dict(), ensure_ascii=False, indent=2),
        }
        for filename, text in files.items():
            staged = folder / f".{filename}.tmp"
            staged.write_text(text, encoding="utf-8")
            staged.replace(folder / filename)
        return page

    def delete(self, name: str) -> None:
        if not self.exists(name):
            raise PageNotFoundError(name)
        shutil.rmtree(self._folder(name))


__all__ = ["HtmlPage", "HtmlPageService", "PageNotFoundError", "check_page"]
