"""Minimal async GitHub REST API client used by the KB source-sync engine.

Self-contained, depends only on ``httpx`` (already a project dependency).
No ``gh`` or ``git`` CLI required.  A ``GITHUB_TOKEN`` environment variable
is optional but recommended — it lifts the unauthenticated rate limit from
60 to 5 000 requests/hour and enables private-repo access.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from fnmatch import fnmatchcase
import logging
import os
import re
from typing import Any
from urllib.parse import quote

import httpx

logger = logging.getLogger(__name__)

GITHUB_API_BASE = "https://api.github.com"
DEFAULT_TIMEOUT_S = 30.0
MAX_FILE_BYTES = 2 * 1024 * 1024  # Default per-file download cap (2 MB)
COMPARE_FILES_LIMIT = 300  # GitHub REST compare API caps `files` at 300 entries
_MAX_ERROR_BODY_BYTES = 4096  # Cap error response body buffered on non-2xx streams


@dataclass(frozen=True)
class TreeEntry:
    """One entry from a GitHub tree listing."""

    path: str
    sha: str
    type: str  # "blob" | "tree"
    size: int | None = None


@dataclass(frozen=True)
class FileChange:
    """One file changed between two commits."""

    path: str
    status: str  # "added" | "removed" | "modified" | "renamed" | ...
    sha: str
    previous_path: str = ""


@dataclass
class GitHubAPIError(Exception):
    """Raised when the GitHub API returns a non-2xx response."""

    status_code: int
    message: str

    def __str__(self) -> str:
        return f"GitHub API {self.status_code}: {self.message}"


@dataclass
class FileTooLargeError(Exception):
    """Raised when a remote file exceeds the configured download size limit."""

    path: str
    size: int
    max_bytes: int

    def __str__(self) -> str:
        return f"File '{self.path}' exceeds size limit ({self.size} > {self.max_bytes} bytes)"


def _token() -> str | None:
    return os.environ.get("GITHUB_TOKEN") or None


def _headers() -> dict[str, str]:
    h: dict[str, str] = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "DeepTutor/1.0 (+https://hkuds.dev/deeptutor)",
    }
    token = _token()
    if token:
        h["Authorization"] = f"Bearer {token}"
    return h


def _quote_path(value: str) -> str:
    """Percent-encode a repo, ref or tree path for use inside a request URL.

    The tree/compare APIs return raw, unencoded names (e.g. ``pages.zh/common/%.md``),
    and branch names may hold the same characters, so interpolating them as-is
    yields malformed URLs: a bare ``%`` is rejected by GitHub with 400, ``#``
    and ``?`` truncate the path.  ``safe="/"`` keeps the segment separators.
    """
    return quote(value, safe="/")


_REPO_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*/(?!\.{1,2}\Z)[A-Za-z0-9._-]+")


def normalize_repo(repo: str) -> str:
    """Reduce ``owner/name`` or a github.com URL to ``owner/name``.

    The add form checks the same rule in ``web/lib/source-input.ts``.
    """
    name = repo.strip().rstrip("/").removesuffix(".git")
    if "github.com/" in name:
        name = name.split("github.com/", 1)[-1]
    name = name.strip("/")
    if not _REPO_RE.fullmatch(name):
        raise ValueError("GitHub repository must be owner/name or a github.com repository URL")
    return name


def parse_glob_patterns(glob: str) -> tuple[str, ...]:
    """Split a comma-separated glob string into normalized patterns."""
    patterns = tuple(part.strip() for part in (glob or "").split(",") if part.strip())
    return patterns or ("*.md",)


def match_glob(path: str, glob: str) -> bool:
    """Match ``path`` (or its basename) against one or more comma-separated globs."""
    lower_path = path.lower()
    lower_name = lower_path.rsplit("/", 1)[-1]
    for pattern in parse_glob_patterns(glob):
        lower_pattern = pattern.lower()
        if fnmatchcase(lower_path, lower_pattern) or fnmatchcase(lower_name, lower_pattern):
            return True
    return False


_match_glob = match_glob


class GitHubClient:
    """Thin async wrapper around the handful of REST endpoints we need.

    Supports ``async with GitHubClient(...) as client:`` to reuse a single
    underlying ``httpx.AsyncClient`` across requests in a sync session.
    An open session is intended for a single sync flow and should not be
    entered or exited concurrently across unrelated tasks.
    """

    def __init__(
        self,
        *,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        client_factory: Any = None,
    ) -> None:
        self._timeout_s = timeout_s
        self._client_factory = client_factory
        self._shared_cm: Any = None
        self._shared_client: Any = None
        self._session_depth: int = 0
        self.last_tree_truncated = False
        self.last_compare_truncated = False

    def _make_client_cm(self) -> Any:
        if self._client_factory is not None:
            return self._client_factory()
        return httpx.AsyncClient(timeout=self._timeout_s)

    async def __aenter__(self) -> GitHubClient:
        if self._session_depth == 0:
            cm = self._make_client_cm()
            entered = await cm.__aenter__()
            self._shared_cm = cm
            self._shared_client = entered
        self._session_depth += 1
        return self

    async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> bool:
        if self._session_depth <= 0:
            return False
        self._session_depth -= 1
        if self._session_depth == 0:
            cm = self._shared_cm
            self._shared_cm = None
            self._shared_client = None
            if cm is not None:
                await cm.__aexit__(exc_type, exc_val, exc_tb)
        return False

    @asynccontextmanager
    async def _acquire_http_client(self) -> AsyncIterator[Any]:
        if self._shared_client is not None:
            yield self._shared_client
            return
        async with self._make_client_cm() as client:
            yield client

    @staticmethod
    async def _read_error_snippet(resp: Any, *, max_bytes: int = _MAX_ERROR_BODY_BYTES) -> str:
        chunks: list[bytes] = []
        total = 0
        async for chunk in resp.aiter_bytes():
            if not chunk:
                continue
            remaining = max_bytes - total
            if remaining <= 0:
                break
            chunks.append(chunk[:remaining])
            total += min(len(chunk), remaining)
            if total >= max_bytes:
                break
        return b"".join(chunks).decode("utf-8", errors="replace")[:500]

    async def _request_json(self, method: str, url: str, **kw: Any) -> Any:
        async with self._acquire_http_client() as client:
            resp = await client.request(method, url, headers=_headers(), **kw)
        if resp.status_code >= 400:
            try:
                body = resp.json()
                msg = body.get("message", resp.text[:500])
            except Exception:
                msg = resp.text[:500]
            raise GitHubAPIError(resp.status_code, str(msg))
        return resp.json()

    async def _request_bytes(
        self, url: str, *, path: str = "", max_bytes: int | None = None, **kw: Any
    ) -> bytes:
        async with self._acquire_http_client() as client:
            async with client.stream("GET", url, headers=_headers(), **kw) as resp:
                if resp.status_code >= 400:
                    raise GitHubAPIError(
                        resp.status_code,
                        await self._read_error_snippet(resp),
                    )
                if max_bytes is not None:
                    content_length = resp.headers.get("content-length")
                    if content_length is not None:
                        try:
                            declared_size = int(content_length)
                        except ValueError:
                            declared_size = None
                        if declared_size is not None and declared_size > max_bytes:
                            raise FileTooLargeError(path or url, declared_size, max_bytes)

                chunks: list[bytes] = []
                total = 0
                async for chunk in resp.aiter_bytes():
                    total += len(chunk)
                    if max_bytes is not None and total > max_bytes:
                        raise FileTooLargeError(path or url, total, max_bytes)
                    chunks.append(chunk)
                return b"".join(chunks)

    async def get_default_branch(self, repo: str) -> str:
        data = await self._request_json("GET", f"{GITHUB_API_BASE}/repos/{_quote_path(repo)}")
        return data.get("default_branch", "main")

    async def get_latest_commit_sha(self, repo: str, branch: str) -> str:
        data = await self._request_json(
            "GET",
            f"{GITHUB_API_BASE}/repos/{_quote_path(repo)}/commits/{_quote_path(branch)}",
        )
        return data["sha"]

    async def get_tree(
        self,
        repo: str,
        branch: str,
        *,
        path_prefix: str = "",
        glob: str = "*.md",
    ) -> list[TreeEntry]:
        data = await self._request_json(
            "GET",
            f"{GITHUB_API_BASE}/repos/{_quote_path(repo)}/git/trees/{_quote_path(branch)}",
            params={"recursive": "1"},
        )
        self.last_tree_truncated = bool(data.get("truncated"))
        if self.last_tree_truncated:
            logger.warning(
                "GitHub tree response for %s@%s was truncated; consider setting a narrower path prefix.",
                repo,
                branch,
            )
        entries: list[TreeEntry] = []
        prefix = path_prefix.strip("/")
        for item in data.get("tree", []):
            if item.get("type") != "blob":
                continue
            p = item.get("path", "")
            if prefix and not p.startswith(prefix + "/") and p != prefix:
                continue
            if not match_glob(p, glob):
                continue
            raw_size = item.get("size")
            size = int(raw_size) if isinstance(raw_size, int) else None
            entries.append(TreeEntry(path=p, sha=item.get("sha", ""), type="blob", size=size))
        return entries

    async def compare_commits(self, repo: str, base: str, head: str) -> list[FileChange]:
        data = await self._request_json(
            "GET",
            f"{GITHUB_API_BASE}/repos/{_quote_path(repo)}/compare/"
            f"{_quote_path(base)}...{_quote_path(head)}",
        )
        files = data.get("files", [])
        current_paths = {item.get("filename", "") for item in files}
        changes: list[FileChange] = []
        for item in files:
            # A rename is one entry; report the old path as removed too, unless
            # another file now lives there.
            previous = item.get("previous_filename", "")
            if item.get("status") == "renamed" and previous and previous not in current_paths:
                changes.append(FileChange(path=previous, status="removed", sha=""))
            changes.append(
                FileChange(
                    path=item.get("filename", ""),
                    status=item.get("status", "modified"),
                    sha=item.get("sha", ""),
                    previous_path=item.get("previous_filename", "") or "",
                )
            )
        compare_status = data.get("status")
        self.last_compare_truncated = len(changes) >= COMPARE_FILES_LIMIT or compare_status in {
            "diverged",
            "behind",
        }
        return changes

    async def download_file(
        self,
        repo: str,
        path: str,
        ref: str,
        *,
        max_bytes: int | None = MAX_FILE_BYTES,
    ) -> bytes:
        encoded_path = quote(path.lstrip("/"), safe="/")
        url = f"https://raw.githubusercontent.com/{_quote_path(repo)}/{_quote_path(ref)}/{encoded_path}"
        return await self._request_bytes(url, path=path, max_bytes=max_bytes)
