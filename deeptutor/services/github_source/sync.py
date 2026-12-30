"""Core sync logic: pull supported non-image files from a GitHub repo into a KB's raw/ dir."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
import logging
from pathlib import Path
import re
from typing import Any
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


class _LatestShaError(Exception):
    """Internal wrapper to preserve the latest-SHA failure prefix across session exit."""


@asynccontextmanager
async def _client_session(client: Any) -> AsyncIterator[Any]:
    if isinstance(client, GitHubClient):
        async with client:
            yield client
    else:
        yield client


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

    assert outcome is not None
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
    tree = await client.get_tree(repo, branch, path_prefix=path_prefix, glob=glob)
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

    downloaded = []
    total_bytes = 0
    report_source("download", 0, len(entries))
    for idx, entry in enumerate(entries):
        rel = _raw_rel_path(entry.path, path_prefix)
        if _contained_dest(raw_dir, rel) is None:
            skipped_count += 1
            continue
        max_bytes = _max_bytes_for_path(entry.path, text_exts, parser_exts)
        try:
            content = await _download_with_limit(client, repo, entry.path, latest_sha, max_bytes)
        except FileTooLargeError as exc:
            logger.info("GitHub sync: skipping oversized file: %s", exc)
            skipped_count += 1
            continue

        ext = FileTypeRouter.get_extension(entry.path, text_exts | parser_exts)
        if ext in text_exts and _looks_binary(content):
            logger.info("GitHub sync: skipping binary-looking text file '%s'", entry.path)
            skipped_count += 1
            continue

        if total_bytes + len(content) > MAX_TOTAL_SYNC_BYTES:
            remaining = len(entries) - idx
            logger.warning(
                "GitHub sync: total download budget (%d bytes) reached for %s@%s; skipping %d remaining file(s).",
                MAX_TOTAL_SYNC_BYTES,
                repo,
                branch,
                remaining,
            )
            truncated = True
            warnings.append(
                f"Sync reached the {MAX_TOTAL_SYNC_BYTES // (1024 * 1024)} MB download budget. "
                f"The next sync continues with the remaining {remaining} file(s)."
            )
            skipped_count += remaining
            left_over = [*(rest.path for rest in entries[idx:]), *left_over]
            break

        total_bytes += len(content)
        dest = await asyncio.to_thread(_write_raw_sync, raw_dir, rel, content)
        if dest is not None:
            downloaded.append(str(dest))
        report_source("download", len(downloaded), len(entries))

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

    downloaded = []
    total_bytes = 0
    report_source("download", 0, len(added_or_modified))
    for idx, gh_path in enumerate(added_or_modified):
        rel = _raw_rel_path(gh_path, path_prefix)
        dest = _contained_dest(raw_dir, rel)
        if dest is None:
            skipped_count += 1
            continue
        max_bytes = _max_bytes_for_path(gh_path, text_exts, parser_exts)
        try:
            content = await _download_with_limit(client, repo, gh_path, new_sha, max_bytes)
        except FileTooLargeError as exc:
            logger.info("GitHub sync: skipping oversized changed file: %s", exc)
            skipped_count += 1
            continue

        ext = FileTypeRouter.get_extension(gh_path, allowed)
        if ext in text_exts and _looks_binary(content):
            logger.info("GitHub sync: skipping binary-looking changed file '%s'", gh_path)
            skipped_count += 1
            continue

        if total_bytes + len(content) > MAX_TOTAL_SYNC_BYTES:
            remaining = len(added_or_modified) - idx
            logger.warning(
                "GitHub sync: total download budget (%d bytes) reached during incremental sync "
                "for %s@%s; skipping %d remaining file(s).",
                MAX_TOTAL_SYNC_BYTES,
                repo,
                branch,
                remaining,
            )
            truncated = True
            warnings.append(
                f"Incremental sync reached the {MAX_TOTAL_SYNC_BYTES // (1024 * 1024)} MB "
                f"download budget. The next sync continues with the remaining {remaining} file(s)."
            )
            skipped_count += remaining
            left_over = [*added_or_modified[idx:], *left_over]
            break

        total_bytes += len(content)
        dest = await asyncio.to_thread(_write_raw_sync, raw_dir, rel, content)
        if dest is not None:
            downloaded.append(str(dest))
        report_source("download", len(downloaded), len(added_or_modified))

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
