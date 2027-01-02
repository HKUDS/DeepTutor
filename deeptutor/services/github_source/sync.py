"""Core sync logic: pull supported non-image files from a GitHub repo into a KB's raw/ dir."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
import logging
from pathlib import Path
import re
from typing import Any, Literal
from urllib.parse import urlsplit, urlunsplit

from deeptutor.knowledge.add_documents import DEFAULT_BASE_DIR
from deeptutor.knowledge.source_progress import report_source
from deeptutor.services.github_source.client import (
    COMPARE_FILES_LIMIT,
    FileTooLargeError,
    GitHubAPIError,
    GitHubClient,
    match_glob,
)
from deeptutor.utils.file_types import FileTypeRouter

logger = logging.getLogger(__name__)

SYNC_INTERVAL_HOURS = 24
# Kept for backwards compatibility with callers/tests that reference Markdown extensions.
MARKDOWN_EXTENSIONS = (".md", ".markdown", ".mdx")

# Size and volume safety guards for non-Markdown repository syncing.
MAX_TEXT_FILE_BYTES = 2 * 1024 * 1024  # 2 MB for code/text/notebook files
MAX_DOCUMENT_FILE_BYTES = 20 * 1024 * 1024  # 20 MB for PDF/Office/EPUB documents
MAX_FILES_PER_SYNC = 500
MAX_TOTAL_SYNC_BYTES = 100 * 1024 * 1024  # 100 MB total download budget per sync
DEFAULT_DOWNLOAD_CONCURRENCY = 8  # Aligns with web_source/crawler.py DEFAULT_CONCURRENCY
MAX_INFLIGHT_PAYLOAD_BYTES = 32 * 1024 * 1024  # 32 MiB cap for in-flight + buffered payloads
_BINARY_SNIFF_BYTES = 8192

# Directories commonly containing generated artifacts, vendored code, or VCS metadata.
DEFAULT_IGNORED_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".svn",
        ".hg",
        "node_modules",
        "bower_components",
        "dist",
        "build",
        "out",
        "target",
        "vendor",
        "third_party",
        ".next",
        ".nuxt",
        ".venv",
        "venv",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".tox",
        ".cache",
        ".idea",
        ".vscode",
        ".ipynb_checkpoints",
        "__macosx",
        "coverage",
    }
)

# Noisy lockfiles, OS metadata, and sensitive env files skipped by default.
DEFAULT_IGNORED_FILENAMES: frozenset[str] = frozenset(
    {
        ".env",
        ".ds_store",
        "thumbs.db",
        "desktop.ini",
        "package-lock.json",
        "pnpm-lock.yaml",
        "yarn.lock",
        "bun.lockb",
        "poetry.lock",
        "cargo.lock",
        "composer.lock",
        "gemfile.lock",
        "podfile.lock",
        "flake.lock",
    }
)

DEFAULT_IGNORED_SUFFIXES: tuple[str, ...] = (
    ".min.js",
    ".min.css",
    ".bundle.js",
    ".map",
    ".lock",
)

# Extensions excluded from GitHub text sync even though FileTypeRouter knows them.
SYNC_EXCLUDED_EXTENSIONS: frozenset[str] = frozenset({".env"})


@dataclass
class SyncResult:
    ok: bool
    skipped: bool = False
    files_added: int = 0
    files_updated: int = 0
    files_removed: int = 0
    files_skipped: int = 0
    truncated: bool = False
    warning: str = ""
    error: str = ""
    # Paths this sync had no room for; the next one fetches them.
    pending: list[str] = field(default_factory=list)


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def redact_sync_error(exc: Exception) -> str:
    """Return a bounded sync error without credential-shaped values."""
    message = str(exc).strip() or type(exc).__name__

    def redact_url(match: re.Match[str]) -> str:
        try:
            parsed = urlsplit(match.group(0))
            host = parsed.hostname or ""
            if parsed.port is not None:
                host = f"{host}:{parsed.port}"
            return urlunsplit((parsed.scheme, host, parsed.path, "", ""))
        except ValueError:
            # Error strings are untrusted input too. A malformed bracket or port
            # must not make credential redaction mask the original sync failure.
            return "[redacted-url]"

    message = re.sub(r"https?://[^\s,;]+", redact_url, message)
    message = re.sub(r"\bsk-[A-Za-z0-9_-]{4,}\b", "[redacted]", message)
    message = re.sub(
        r"(?i)((?:api[_-]?key|authorization|token|password)\s*[:=]\s*)[^\s,;]+",
        r"\1[redacted]",
        message,
    )
    return message[:1000]


def _record_sync_failure(kb_name: str, source: dict, base_dir: str, error: str) -> None:
    try:
        from deeptutor.knowledge.manager import KnowledgeBaseManager

        KnowledgeBaseManager(base_dir=base_dir).update_github_source_state(
            kb_name=kb_name,
            source_id=source["id"],
            last_sync_status="error",
            last_sync_error=error,
        )
    except Exception:
        logger.warning("Could not persist GitHub sync failure status for '%s'", kb_name)


def _record_sync_success(
    kb_name: str,
    source: dict,
    base_dir: str,
    *,
    sha: str,
    files_synced: int | None = None,
    truncated: bool | None = None,
    warning: str | None = None,
    pending: list[str] | None = None,
) -> None:
    """Persist "GitHub was checked and the source is current".

    A same-SHA check is a successful sync that had nothing to transfer, so it
    owes the same freshness stamp as one that did: without it the hourly
    service read the source as stale forever and re-queried GitHub every
    cycle, and an error left by an earlier transient failure stayed on the
    source after a later check had confirmed it current (#1489). ``files_synced``
    is omitted on that path so the last real transfer's count survives.
    """
    from deeptutor.knowledge.manager import KnowledgeBaseManager

    fields: dict = {} if files_synced is None else {"files_synced": files_synced}
    if truncated is not None:
        fields["last_sync_truncated"] = truncated
        fields["last_sync_warning"] = warning or None
    if pending is not None:
        fields["pending_paths"] = pending
    KnowledgeBaseManager(base_dir=base_dir).update_github_source_state(
        kb_name=kb_name,
        source_id=source["id"],
        last_synced_sha=sha,
        last_synced_at=_utcnow_iso(),
        last_sync_status="success",
        last_sync_error=None,
        **fields,
    )


def _supported_sync_extension_sets() -> tuple[set[str], set[str]]:
    """Return ``(text_extensions, parser_extensions)`` accepted for GitHub sync.

    Always excludes image formats and sensitive ``.env`` files. Parser-backed
    formats track the active ``ParseService`` engine (and installed fallbacks),
    falling back to the built-in ``FileTypeRouter.PARSER_EXTENSIONS`` when an
    engine accepts arbitrary formats or cannot be queried.
    """
    image_exts = {ext.lower() for ext in FileTypeRouter.IMAGE_EXTENSIONS}
    text_exts = (
        {ext.lower() for ext in FileTypeRouter.TEXT_EXTENSIONS}
        - SYNC_EXCLUDED_EXTENSIONS
        - image_exts
    )

    parser_exts: set[str] = set()
    try:
        from deeptutor.services.parsing.service import get_parse_service

        accepted = {ext.lower() for ext in get_parse_service().accepted_extensions()}
        if accepted:
            parser_exts = accepted
    except Exception:
        parser_exts = set()

    if not parser_exts:
        parser_exts = {ext.lower() for ext in FileTypeRouter.PARSER_EXTENSIONS}

    parser_exts = parser_exts - image_exts - SYNC_EXCLUDED_EXTENSIONS - text_exts
    return text_exts, parser_exts


def get_supported_sync_extensions() -> set[str]:
    """Return all non-image extensions eligible for GitHub repository sync."""
    text_exts, parser_exts = _supported_sync_extension_sets()
    return text_exts | parser_exts


def _is_ignored_path(path: str) -> bool:
    normalized = path.replace("\\", "/").strip("/")
    if not normalized:
        return True
    parts = [part.lower() for part in normalized.split("/") if part]
    if not parts:
        return True
    # Check directory segments.
    if any(segment in DEFAULT_IGNORED_DIRS for segment in parts[:-1]):
        return True
    filename = parts[-1]
    if filename in DEFAULT_IGNORED_FILENAMES:
        return True
    if any(filename.endswith(suffix) for suffix in DEFAULT_IGNORED_SUFFIXES):
        return True
    return False


def _is_supported_sync_path(path: str, allowed_extensions: set[str] | None = None) -> bool:
    if _is_ignored_path(path):
        return False
    allowed = (
        allowed_extensions if allowed_extensions is not None else get_supported_sync_extensions()
    )
    ext = FileTypeRouter.get_extension(path, allowed)
    return bool(ext) and ext in allowed


def _is_markdown(path: str) -> bool:
    return path.lower().endswith(MARKDOWN_EXTENSIONS)


def _max_bytes_for_path(path: str, text_exts: set[str], parser_exts: set[str]) -> int:
    ext = FileTypeRouter.get_extension(path, text_exts | parser_exts)
    if ext in parser_exts:
        return MAX_DOCUMENT_FILE_BYTES
    return MAX_TEXT_FILE_BYTES


def _looks_binary(content: bytes) -> bool:
    return b"\x00" in content[:_BINARY_SNIFF_BYTES]


def _raw_rel_path(github_path: str, path_prefix: str) -> str:
    prefix = path_prefix.strip("/")
    if prefix and github_path.startswith(prefix + "/"):
        return github_path[len(prefix) + 1 :]
    return github_path


def _contained_dest(raw_dir: Path, rel: str) -> Path | None:
    """Resolve *rel* under *raw_dir*, or ``None`` if it escapes.

    ``rel`` comes from the GitHub API's tree/compare response, so it is remote
    input. Two shapes would otherwise write outside the KB: a ``..`` segment,
    and — more quietly — an absolute path, because ``Path("/kb") / "/etc/x"``
    is ``/etc/x``, silently discarding the base. git rejects both in tree
    entries today, but a downloader must not depend on the remote to enforce
    where it writes.
    """
    candidate = (raw_dir / rel).resolve()
    root = raw_dir.resolve()
    if candidate != root and root not in candidate.parents:
        logger.warning("GitHub sync: refusing path outside the KB raw dir: %s", rel)
        return None
    return candidate


def _matches_prefix(path: str, prefix: str) -> bool:
    return not prefix or path.startswith(prefix + "/") or path == prefix


def _filter_sync_changes(changes, path_prefix, glob, *, allowed_extensions: set[str] | None = None):
    prefix = path_prefix.strip("/")
    allowed = (
        allowed_extensions if allowed_extensions is not None else get_supported_sync_extensions()
    )
    result = []
    for ch in changes:
        p = ch.path
        prev = getattr(ch, "previous_path", "") or ""
        new_matches = (
            _matches_prefix(p, prefix)
            and match_glob(p, glob)
            and _is_supported_sync_path(p, allowed)
        )
        prev_matches = (
            ch.status == "renamed"
            and bool(prev)
            and _matches_prefix(prev, prefix)
            and match_glob(prev, glob)
            and _is_supported_sync_path(prev, allowed)
        )
        if new_matches or prev_matches:
            result.append(ch)
    return result


def _filter_sync_entries(
    entries,
    path_prefix,
    glob,
    *,
    text_exts: set[str] | None = None,
    parser_exts: set[str] | None = None,
):
    prefix = path_prefix.strip("/")
    if text_exts is None or parser_exts is None:
        text_exts, parser_exts = _supported_sync_extension_sets()
    allowed = text_exts | parser_exts
    result = []
    for e in entries:
        p = e.path
        if not _matches_prefix(p, prefix):
            continue
        if not (match_glob(p, glob) and _is_supported_sync_path(p, allowed)):
            continue
        size = getattr(e, "size", None)
        if isinstance(size, int):
            limit = _max_bytes_for_path(p, text_exts, parser_exts)
            if size > limit:
                logger.info(
                    "GitHub sync: skipping oversized file '%s' (%d bytes > %d bytes)",
                    p,
                    size,
                    limit,
                )
                continue
        result.append(e)
    return result


# Backwards-compatible aliases kept for existing callers/tests.
_filter_markdown_changes = _filter_sync_changes
_filter_markdown_entries = _filter_sync_entries


@dataclass
class _SyncFetchOutcome:
    result: SyncResult
    downloaded: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class _DownloadTarget:
    github_path: str
    rel_path: str
    max_bytes: int
    is_text: bool


@dataclass
class _FetchOutcome:
    kind: Literal["ok", "skip_too_large", "skip_unsafe", "error"]
    content: bytes = b""
    error: Exception | None = None


@dataclass
class _DownloadBatchOutcome:
    downloaded: list[str]
    skipped_count: int
    truncated: bool
    warning: str
    budget_overflow_paths: list[str]


class _LatestShaError(Exception):
    """Internal wrapper to preserve the latest-SHA failure prefix across session exit."""


@asynccontextmanager
async def _client_session(client: Any) -> AsyncIterator[Any]:
    if isinstance(client, GitHubClient):
        async with client:
            yield client
    else:
        yield client


async def _fetch_one_target(
    client: Any,
    repo: str,
    sha: str,
    target: _DownloadTarget,
) -> _FetchOutcome:
    try:
        content = await _download_with_limit(
            client, repo, target.github_path, sha, target.max_bytes
        )
    except FileTooLargeError as exc:
        logger.info("GitHub sync: skipping oversized file: %s", exc)
        return _FetchOutcome("skip_too_large")
    except Exception as exc:
        return _FetchOutcome("error", error=exc)
    return _FetchOutcome("ok", content=content)


async def _wait_first_completed(
    tasks: Iterable[asyncio.Task[_FetchOutcome]],
) -> list[asyncio.Task[_FetchOutcome]]:
    done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    return list(done)


async def _download_and_stage_files(
    client: Any,
    raw_dir: Path,
    repo: str,
    branch: str,
    sha: str,
    targets: list[_DownloadTarget],
    *,
    incremental: bool = False,
    concurrency: int | None = None,
) -> _DownloadBatchOutcome:
    effective_concurrency = DEFAULT_DOWNLOAD_CONCURRENCY if concurrency is None else concurrency
    if effective_concurrency < 1:
        raise ValueError("Download concurrency must be >= 1")

    report_source("download", 0, len(targets))
    if not targets:
        return _DownloadBatchOutcome(
            downloaded=[],
            skipped_count=0,
            truncated=False,
            warning="",
            budget_overflow_paths=[],
        )

    byte_budget = MAX_TOTAL_SYNC_BYTES
    payload_cap = MAX_INFLIGHT_PAYLOAD_BYTES
    next_dispatch_idx = 0
    next_commit_idx = 0
    stop_dispatch_at = len(targets)

    in_flight: dict[asyncio.Task[_FetchOutcome], tuple[int, int]] = {}
    cancelling_tasks: set[asyncio.Task[_FetchOutcome]] = set()
    completed: dict[int, tuple[_FetchOutcome, int]] = {}
    committed_bytes = 0
    reserved_bytes = 0

    downloaded: list[str] = []
    skipped_count = 0
    truncated = False
    warning = ""
    budget_overflow_paths: list[str] = []
    active_write_task: asyncio.Task[Path | None] | None = None
    saved_cancel: asyncio.CancelledError | None = None

    def _cancel_in_flight_after(cutoff_idx: int) -> None:
        nonlocal reserved_bytes
        for task, (idx, reserve) in list(in_flight.items()):
            if idx > cutoff_idx:
                in_flight.pop(task)
                reserved_bytes -= reserve
                cancelling_tasks.add(task)
                task.cancel()
        for idx in [k for k in completed if k > cutoff_idx]:
            _out, res = completed.pop(idx)
            reserved_bytes -= res

    def _cancel_all_in_flight() -> None:
        nonlocal reserved_bytes
        for task, (_idx, reserve) in list(in_flight.items()):
            in_flight.pop(task)
            reserved_bytes -= reserve
            cancelling_tasks.add(task)
            task.cancel()

    def _harvest_tasks(done_tasks: Iterable[asyncio.Task[_FetchOutcome]]) -> None:
        nonlocal reserved_bytes, stop_dispatch_at
        for task in done_tasks:
            if task in cancelling_tasks:
                cancelling_tasks.discard(task)
                if not task.cancelled():
                    _ = task.exception()
                continue
            meta = in_flight.pop(task, None)
            if meta is None:
                continue
            idx, reserve = meta
            if task.cancelled():
                reserved_bytes -= reserve
                raise asyncio.CancelledError()
            exc = task.exception()
            if exc is not None:
                reserved_bytes -= reserve
                if not isinstance(exc, Exception):
                    raise exc
                outcome = _FetchOutcome("error", error=exc)
            else:
                outcome = task.result()

            if idx >= stop_dispatch_at:
                reserved_bytes -= reserve
                continue

            if outcome.kind == "ok":
                actual_size = len(outcome.content)
                reserved_bytes += actual_size - reserve
                completed[idx] = (outcome, actual_size)
            elif outcome.kind == "error":
                reserved_bytes -= reserve
                completed[idx] = (outcome, 0)
                stop_dispatch_at = min(stop_dispatch_at, idx)
                _cancel_in_flight_after(stop_dispatch_at)
            else:
                reserved_bytes -= reserve
                completed[idx] = (outcome, 0)

    async def _write_file_shielded(rel: str, content: bytes) -> Path | None:
        nonlocal active_write_task, saved_cancel
        task = asyncio.create_task(asyncio.to_thread(_write_raw_sync, raw_dir, rel, content))
        active_write_task = task
        try:
            while not task.done():
                try:
                    await asyncio.shield(task)
                except asyncio.CancelledError as exc:
                    if saved_cancel is None:
                        saved_cancel = exc
                    _cancel_all_in_flight()
            if saved_cancel is not None:
                if not task.cancelled():
                    _ = task.exception()
                raise saved_cancel
            return task.result()
        finally:
            if active_write_task is task and task.done():
                active_write_task = None

    try:
        while next_commit_idx < len(targets):
            # 1. Commit any contiguous completed targets in strict input order.
            while next_commit_idx in completed:
                outcome, res = completed.pop(next_commit_idx)
                reserved_bytes -= res
                target = targets[next_commit_idx]

                if outcome.kind in ("skip_unsafe", "skip_too_large"):
                    skipped_count += 1
                    next_commit_idx += 1
                    continue

                if outcome.kind == "error":
                    err = outcome.error
                    if err is None:
                        raise RuntimeError("GitHub sync download failed without an exception")
                    if isinstance(err, GitHubAPIError) and err.status_code in (401, 403, 429):
                        logger.warning(
                            "GitHub sync: stopping downloads for %s@%s after HTTP %d",
                            repo,
                            branch,
                            err.status_code,
                        )
                    raise err

                content = outcome.content
                if target.is_text and _looks_binary(content):
                    if incremental:
                        logger.info(
                            "GitHub sync: skipping binary-looking changed file '%s'",
                            target.github_path,
                        )
                    else:
                        logger.info(
                            "GitHub sync: skipping binary-looking text file '%s'",
                            target.github_path,
                        )
                    skipped_count += 1
                    next_commit_idx += 1
                    continue

                if committed_bytes + len(content) > byte_budget:
                    remaining = len(targets) - next_commit_idx
                    if incremental:
                        logger.warning(
                            "GitHub sync: total download budget (%d bytes) reached during "
                            "incremental sync for %s@%s; skipping %d remaining file(s).",
                            byte_budget,
                            repo,
                            branch,
                            remaining,
                        )
                        warning = (
                            f"Incremental sync reached the {byte_budget // (1024 * 1024)} MB "
                            f"download budget. The next sync continues with the remaining "
                            f"{remaining} file(s)."
                        )
                    else:
                        logger.warning(
                            "GitHub sync: total download budget (%d bytes) reached for %s@%s; "
                            "skipping %d remaining file(s).",
                            byte_budget,
                            repo,
                            branch,
                            remaining,
                        )
                        warning = (
                            f"Sync reached the {byte_budget // (1024 * 1024)} MB download budget. "
                            f"The next sync continues with the remaining {remaining} file(s)."
                        )
                    truncated = True
                    skipped_count += remaining
                    budget_overflow_paths = [t.github_path for t in targets[next_commit_idx:]]
                    break

                committed_bytes += len(content)
                dest = await _write_file_shielded(target.rel_path, content)
                del content, outcome
                if dest is not None:
                    downloaded.append(str(dest))
                report_source("download", len(downloaded), len(targets))
                next_commit_idx += 1

            if truncated or next_commit_idx >= len(targets):
                break

            # 2. Harvest any tasks that finished while committing/writing before dispatching more.
            ready_now = [t for t in in_flight if t.done()]
            if ready_now:
                _harvest_tasks(ready_now)
                del ready_now
                if next_commit_idx in completed:
                    continue

            # 3. Dispatch new tasks within the bounded window and payload reservation cap.
            while (
                next_dispatch_idx < min(len(targets), stop_dispatch_at)
                and next_dispatch_idx - next_commit_idx < effective_concurrency
            ):
                target = targets[next_dispatch_idx]
                if _contained_dest(raw_dir, target.rel_path) is None:
                    completed[next_dispatch_idx] = (_FetchOutcome("skip_unsafe"), 0)
                    next_dispatch_idx += 1
                    if next_commit_idx in completed:
                        break
                    continue

                if len(in_flight) >= effective_concurrency:
                    break

                is_head = next_dispatch_idx == next_commit_idx
                reserve = target.max_bytes
                if not is_head:
                    if committed_bytes >= byte_budget:
                        break
                    if reserved_bytes + reserve > payload_cap:
                        break
                elif in_flight and reserved_bytes + reserve > payload_cap:
                    break

                reserved_bytes += reserve
                dl_task = asyncio.create_task(_fetch_one_target(client, repo, sha, target))
                in_flight[dl_task] = (next_dispatch_idx, reserve)
                next_dispatch_idx += 1

            if next_commit_idx in completed:
                continue

            # 4. Wait for at least one in-flight download to finish.
            if not in_flight:
                raise RuntimeError(
                    "GitHub sync scheduler invariant violated: no in-flight downloads"
                )
            finished = await _wait_first_completed(in_flight)
            _harvest_tasks(finished)
            del finished
    finally:
        completed.clear()
        _cancel_all_in_flight()
        reserved_bytes = 0
        all_dl_tasks = list(cancelling_tasks)
        cancelling_tasks.clear()
        try:
            if all_dl_tasks:
                gather_fut = asyncio.gather(*all_dl_tasks, return_exceptions=True)
                while not gather_fut.done():
                    try:
                        await asyncio.shield(gather_fut)
                    except asyncio.CancelledError as exc:
                        if saved_cancel is None:
                            saved_cancel = exc
                for task in all_dl_tasks:
                    if task.done() and not task.cancelled():
                        _ = task.exception()
        finally:
            if active_write_task is not None:
                while not active_write_task.done():
                    try:
                        await asyncio.shield(active_write_task)
                    except asyncio.CancelledError as exc:
                        if saved_cancel is None:
                            saved_cancel = exc
                if not active_write_task.cancelled():
                    _ = active_write_task.exception()
                active_write_task = None

        if saved_cancel is not None:
            raise saved_cancel

    return _DownloadBatchOutcome(
        downloaded=downloaded,
        skipped_count=skipped_count,
        truncated=truncated,
        warning=warning,
        budget_overflow_paths=budget_overflow_paths,
    )


async def _download_with_limit(client, repo: str, path: str, sha: str, max_bytes: int) -> bytes:
    if isinstance(client, GitHubClient):
        return await client.download_file(repo, path, sha, max_bytes=max_bytes)
    content = await client.download_file(repo, path, sha)
    if len(content) > max_bytes:
        raise FileTooLargeError(path, len(content), max_bytes)
    return content


async def sync_source(kb_name, source, *, base_dir=DEFAULT_BASE_DIR, client=None):
    from deeptutor.services.rag.provider_binding import resolve_bound_provider

    accepted_indexing_snapshot = None
    if resolve_bound_provider(base_dir, kb_name) == "lightrag":
        from deeptutor.services.rag.pipelines.lightrag.indexing_policy import (
            bind_target,
            resolve_write_snapshot,
        )

        kb_dir = Path(base_dir) / kb_name
        try:
            accepted_indexing_snapshot = bind_target(
                resolve_write_snapshot(kb_dir, base_dir=str(base_dir), kb_name=kb_name), kb_dir
            )
        except Exception as exc:
            error = redact_sync_error(exc)
            await asyncio.to_thread(_record_sync_failure, kb_name, source, base_dir, error)
            return SyncResult(ok=False, error=error)
    indexing_options = (
        {"accepted_indexing_snapshot": accepted_indexing_snapshot}
        if accepted_indexing_snapshot is not None
        else {}
    )
    client = client or GitHubClient()
    kb_dir = Path(base_dir) / kb_name
    raw_dir = kb_dir / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)

    repo = source["repo"]
    branch = source.get("branch") or "main"
    path_prefix = source.get("path") or ""
    glob = source.get("glob") or "*.md"
    old_sha = source.get("last_synced_sha") or ""
    pending = [str(path) for path in source.get("pending_paths") or []]

    latest_sha = ""
    unchanged = False
    outcome: _SyncFetchOutcome | None = None
    try:
        async with _client_session(client):
            try:
                latest_sha = await client.get_latest_commit_sha(repo, branch)
            except GitHubAPIError:
                raise
            except Exception as exc:
                raise _LatestShaError(
                    f"Failed to fetch latest SHA: {redact_sync_error(exc)}"
                ) from exc

            if old_sha and old_sha == latest_sha and not pending:
                unchanged = True
            elif not old_sha:
                outcome = await _full_sync_fetch(
                    client,
                    raw_dir,
                    repo,
                    branch,
                    path_prefix,
                    glob,
                    latest_sha,
                )
            else:
                outcome = await _incremental_sync_fetch(
                    client,
                    kb_name,
                    raw_dir,
                    repo,
                    branch,
                    path_prefix,
                    glob,
                    old_sha,
                    latest_sha,
                    base_dir,
                    pending=pending,
                )
    except _LatestShaError as exc:
        error = str(exc)
        await asyncio.to_thread(_record_sync_failure, kb_name, source, base_dir, error)
        return SyncResult(ok=False, error=error)
    except GitHubAPIError as exc:
        error = redact_sync_error(exc)
        await asyncio.to_thread(_record_sync_failure, kb_name, source, base_dir, error)
        return SyncResult(ok=False, error=error)
    except Exception as exc:
        error = redact_sync_error(exc)
        await asyncio.to_thread(_record_sync_failure, kb_name, source, base_dir, error)
        return SyncResult(ok=False, error=error)

    if unchanged:
        await asyncio.to_thread(_record_sync_success, kb_name, source, base_dir, sha=latest_sha)
        return SyncResult(ok=True, skipped=True)

    if outcome is None:
        raise RuntimeError("GitHub sync finished without a fetch outcome")
    result = outcome.result
    if not result.ok:
        await asyncio.to_thread(_record_sync_failure, kb_name, source, base_dir, result.error)
        return result

    if outcome.downloaded:
        try:
            await _index_files(
                kb_name,
                outcome.downloaded,
                base_dir,
                **indexing_options,
            )
        except Exception as exc:
            error = redact_sync_error(exc)
            await asyncio.to_thread(_record_sync_failure, kb_name, source, base_dir, error)
            return SyncResult(ok=False, error=error)

    await asyncio.to_thread(
        _record_sync_success,
        kb_name,
        source,
        base_dir,
        sha=latest_sha,
        files_synced=result.files_added + result.files_updated,
        truncated=result.truncated,
        warning=result.warning or None,
        pending=result.pending,
    )
    return result


def _write_raw_sync(raw_dir: Path, rel: str, content: bytes) -> Path | None:
    from deeptutor.knowledge.staging import raw_staging_lock

    with raw_staging_lock(raw_dir):
        dest = _contained_dest(raw_dir, rel)
        if dest is None:
            return None
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(content)
        return dest


async def _remove_raw_paths(
    kb_name: str, raw_dir: Path, base_dir: str | Path, rel_paths: list[str]
) -> int:
    removed_count = 0
    for rel in dict.fromkeys(rel_paths):
        target = _contained_dest(raw_dir, rel)
        if target is not None and target.exists():
            try:
                from deeptutor.knowledge.add_documents import remove_raw_document

                kb_dir = Path(base_dir) / kb_name
                await asyncio.to_thread(remove_raw_document, kb_dir, target)
                removed_count += 1
            except Exception as exc:
                logger.warning("Failed to remove %s: %s", rel, exc)
    return removed_count


async def _paths_gone_from_tree(
    client, repo: str, old_sha: str, new_sha: str, path_prefix: str, glob: str
) -> list[str]:
    """Synced paths that exist at *old_sha* but no longer at *new_sha*.

    Empty when GitHub shortened a tree listing: a file missing from a partial
    listing is not a deleted file.
    """
    listings: list[set[str]] = []
    for sha in (old_sha, new_sha):
        tree = await client.get_tree(repo, sha, path_prefix=path_prefix, glob=glob)
        if getattr(client, "last_tree_truncated", False):
            return []
        listings.append({entry.path for entry in tree})
    old_paths, new_paths = listings
    return sorted(old_paths - new_paths)


async def _full_sync_fetch(
    client,
    raw_dir,
    repo,
    branch,
    path_prefix,
    glob,
    latest_sha,
) -> _SyncFetchOutcome:
    text_exts, parser_exts = _supported_sync_extension_sets()
    # List and download the same snapshot even if the branch advances.
    tree = await client.get_tree(repo, latest_sha, path_prefix=path_prefix, glob=glob)
    warnings: list[str] = []
    truncated = bool(getattr(client, "last_tree_truncated", False))
    if truncated:
        warnings.append(
            "GitHub truncated the repository tree listing; some files may be missing. "
            "Use a narrower path prefix."
        )
    entries = _filter_sync_entries(
        tree, path_prefix, glob, text_exts=text_exts, parser_exts=parser_exts
    )
    skipped_count = max(0, len(tree) - len(entries))
    if not entries:
        detail = (
            f"{len(tree)} file(s) matched the GitHub source path and glob, "
            "but none are supported non-image files within size and ignore limits."
            if tree
            else "No files matched the GitHub source path and glob."
        )
        return _SyncFetchOutcome(
            result=SyncResult(
                ok=False,
                files_skipped=skipped_count,
                truncated=truncated,
                warning=" ".join(warnings),
                error=(
                    f"{detail} Check the path and glob settings "
                    "(e.g. '*.md' for Markdown or '*' for all supported non-image files)."
                ),
            )
        )

    left_over: list[str] = []
    if len(entries) > MAX_FILES_PER_SYNC:
        overflow = len(entries) - MAX_FILES_PER_SYNC
        logger.warning(
            "GitHub sync: capping %s@%s to %d files (%d skipped). Use a narrower path or glob.",
            repo,
            branch,
            MAX_FILES_PER_SYNC,
            overflow,
        )
        truncated = True
        warnings.append(
            f"Sync capped at {MAX_FILES_PER_SYNC} files. "
            f"The next sync continues with the remaining {overflow}."
        )
        skipped_count += overflow
        left_over = [entry.path for entry in entries[MAX_FILES_PER_SYNC:]]
        entries = entries[:MAX_FILES_PER_SYNC]

    allowed = text_exts | parser_exts
    targets = [
        _DownloadTarget(
            github_path=entry.path,
            rel_path=_raw_rel_path(entry.path, path_prefix),
            max_bytes=_max_bytes_for_path(entry.path, text_exts, parser_exts),
            is_text=FileTypeRouter.get_extension(entry.path, allowed) in text_exts,
        )
        for entry in entries
    ]
    batch = await _download_and_stage_files(
        client, raw_dir, repo, branch, latest_sha, targets, incremental=False
    )
    downloaded = batch.downloaded
    skipped_count += batch.skipped_count
    if batch.truncated:
        truncated = True
    if batch.warning:
        warnings.append(batch.warning)
    left_over = [*batch.budget_overflow_paths, *left_over]

    if not downloaded:
        return _SyncFetchOutcome(
            result=SyncResult(
                ok=False,
                files_skipped=skipped_count,
                truncated=truncated,
                warning=" ".join(warnings),
                error=(
                    "Matched files could not be synced (skipped due to size limits, binary content, "
                    "or unsafe paths). Check the path and glob settings."
                ),
            )
        )

    return _SyncFetchOutcome(
        result=SyncResult(
            ok=True,
            files_added=len(downloaded),
            files_skipped=skipped_count,
            truncated=truncated,
            warning=" ".join(warnings),
            pending=left_over,
        ),
        downloaded=downloaded,
    )


async def _full_sync(
    client,
    kb_name,
    raw_dir,
    repo,
    branch,
    path_prefix,
    glob,
    latest_sha,
    base_dir,
    *,
    accepted_indexing_snapshot=None,
):
    async with _client_session(client):
        outcome = await _full_sync_fetch(
            client,
            raw_dir,
            repo,
            branch,
            path_prefix,
            glob,
            latest_sha,
        )
    if outcome.result.ok and outcome.downloaded:
        await _index_files(
            kb_name,
            outcome.downloaded,
            base_dir,
            **(
                {"accepted_indexing_snapshot": accepted_indexing_snapshot}
                if accepted_indexing_snapshot is not None
                else {}
            ),
        )
    return outcome.result


async def _incremental_sync_fetch(
    client,
    kb_name,
    raw_dir,
    repo,
    branch,
    path_prefix,
    glob,
    old_sha,
    new_sha,
    base_dir,
    *,
    pending=(),
) -> _SyncFetchOutcome:
    text_exts, parser_exts = _supported_sync_extension_sets()
    allowed = text_exts | parser_exts
    prefix = path_prefix.strip("/")
    all_changes = await client.compare_commits(repo, old_sha, new_sha) if old_sha != new_sha else []
    changes = _filter_sync_changes(all_changes, path_prefix, glob, allowed_extensions=allowed)
    added_or_modified = []
    removed = []
    for ch in changes:
        if ch.status == "removed":
            removed.append(_raw_rel_path(ch.path, path_prefix))
            continue
        if ch.status == "renamed":
            prev = getattr(ch, "previous_path", "") or ""
            if (
                prev
                and _matches_prefix(prev, prefix)
                and match_glob(prev, glob)
                and _is_supported_sync_path(prev, allowed)
            ):
                removed.append(_raw_rel_path(prev, path_prefix))
        if (
            _matches_prefix(ch.path, prefix)
            and match_glob(ch.path, glob)
            and _is_supported_sync_path(ch.path, allowed)
        ):
            added_or_modified.append(ch.path)

    compare_truncated = old_sha != new_sha and (
        bool(getattr(client, "last_compare_truncated", False))
        or len(all_changes) >= COMPARE_FILES_LIMIT
    )
    if compare_truncated:
        logger.warning(
            "GitHub sync: compare for %s@%s (%s..%s) returned %d files (limit %d) or diverged; "
            "falling back to full tree sync.",
            repo,
            branch,
            old_sha[:7],
            new_sha[:7],
            len(all_changes),
            COMPARE_FILES_LIMIT,
        )
        # The compare list is incomplete, so look for deleted files in the two trees as well.
        gone_paths = await _paths_gone_from_tree(client, repo, old_sha, new_sha, path_prefix, glob)
        removed.extend(
            _raw_rel_path(path, path_prefix)
            for path in gone_paths
            if _is_supported_sync_path(path, allowed)
        )
        # Clean up known removed/renamed paths before full sync re-writes all current tree files.
        removed_count = await _remove_raw_paths(kb_name, raw_dir, base_dir, removed)
        full_outcome = await _full_sync_fetch(
            client,
            raw_dir,
            repo,
            branch,
            path_prefix,
            glob,
            new_sha,
        )
        full_outcome.result.files_removed += removed_count
        return full_outcome

    # Files left over from the last sync go first, unless they are gone by now.
    gone = {ch.path for ch in all_changes if ch.status == "removed"}
    gone |= {getattr(ch, "previous_path", "") for ch in all_changes if ch.status == "renamed"}
    gone -= set(added_or_modified)
    added_or_modified = list(
        dict.fromkeys(
            [
                *(
                    path
                    for path in pending
                    if path not in gone
                    and _matches_prefix(path, prefix)
                    and match_glob(path, glob)
                    and _is_supported_sync_path(path, allowed)
                ),
                *added_or_modified,
            ]
        )
    )
    left_over: list[str] = []

    # Remove old/renamed paths BEFORE writing new files so chained renames (a -> b, new a)
    # and case-only renames on case-insensitive filesystems (Readme.md -> README.md) never
    # delete freshly written files.
    removed_count = await _remove_raw_paths(kb_name, raw_dir, base_dir, removed)

    warnings: list[str] = []
    truncated = False
    skipped_count = 0
    if len(added_or_modified) > MAX_FILES_PER_SYNC:
        overflow = len(added_or_modified) - MAX_FILES_PER_SYNC
        logger.warning(
            "GitHub sync: capping incremental sync for %s@%s to %d files (%d skipped). "
            "Use a narrower path or glob.",
            repo,
            branch,
            MAX_FILES_PER_SYNC,
            overflow,
        )
        truncated = True
        warnings.append(
            f"Incremental sync capped at {MAX_FILES_PER_SYNC} files. "
            f"The next sync continues with the remaining {overflow}."
        )
        skipped_count += overflow
        left_over = added_or_modified[MAX_FILES_PER_SYNC:]
        added_or_modified = added_or_modified[:MAX_FILES_PER_SYNC]

    targets = [
        _DownloadTarget(
            github_path=gh_path,
            rel_path=_raw_rel_path(gh_path, path_prefix),
            max_bytes=_max_bytes_for_path(gh_path, text_exts, parser_exts),
            is_text=FileTypeRouter.get_extension(gh_path, allowed) in text_exts,
        )
        for gh_path in added_or_modified
    ]
    batch = await _download_and_stage_files(
        client, raw_dir, repo, branch, new_sha, targets, incremental=True
    )
    downloaded = batch.downloaded
    skipped_count += batch.skipped_count
    if batch.truncated:
        truncated = True
    if batch.warning:
        warnings.append(batch.warning)
    left_over = [*batch.budget_overflow_paths, *left_over]

    return _SyncFetchOutcome(
        result=SyncResult(
            ok=True,
            files_added=len(downloaded),
            files_removed=removed_count,
            files_skipped=skipped_count,
            truncated=truncated,
            warning=" ".join(warnings),
            pending=left_over,
        ),
        downloaded=downloaded,
    )


async def _incremental_sync(
    client,
    kb_name,
    raw_dir,
    repo,
    branch,
    path_prefix,
    glob,
    old_sha,
    new_sha,
    base_dir,
    *,
    pending=(),
    accepted_indexing_snapshot=None,
):
    async with _client_session(client):
        outcome = await _incremental_sync_fetch(
            client,
            kb_name,
            raw_dir,
            repo,
            branch,
            path_prefix,
            glob,
            old_sha,
            new_sha,
            base_dir,
            pending=pending,
        )
    if outcome.result.ok and outcome.downloaded:
        await _index_files(
            kb_name,
            outcome.downloaded,
            base_dir,
            **(
                {"accepted_indexing_snapshot": accepted_indexing_snapshot}
                if accepted_indexing_snapshot is not None
                else {}
            ),
        )
    return outcome.result


async def _index_files(kb_name, file_paths, base_dir, *, accepted_indexing_snapshot=None):
    if not file_paths:
        return 0
    from deeptutor.knowledge.add_documents import add_documents

    count = await add_documents(
        kb_name=kb_name,
        source_files=file_paths,
        base_dir=base_dir,
        allow_duplicates=False,
        **(
            {"accepted_indexing_snapshot": accepted_indexing_snapshot}
            if accepted_indexing_snapshot is not None
            else {}
        ),
    )
    return count or 0
