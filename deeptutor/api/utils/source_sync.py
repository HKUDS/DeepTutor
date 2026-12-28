"""Run one accepted batch in its owner's storage scope."""

from __future__ import annotations

import asyncio
from contextlib import nullcontext
from dataclasses import asdict
from urllib.parse import urlsplit

from deeptutor.api.utils.task_id_manager import TaskIDManager
from deeptutor.api.utils.task_log_stream import get_task_stream_manager
from deeptutor.knowledge.progress_tracker import ProgressStage, ProgressTracker
from deeptutor.knowledge.source_progress import SourceProgress, active_source
from deeptutor.multi_user.context import reset_current_user, set_current_user
from deeptutor.services.github_source.sync import redact_sync_error
from deeptutor.services.workspace.context import workspace_context
from deeptutor.services.workspace.knowledge import library_request


async def _sync_one(kind, source, tracker, ownership):
    from deeptutor.knowledge.zotero_source.sync import sync_source as zotero_sync
    from deeptutor.services.github_source.sync import sync_source as github_sync
    from deeptutor.services.web_source.sync import sync_source as web_sync

    args = dict(kb_name=tracker.kb_name, source=source, base_dir=str(tracker.base_dir))
    if kind == "github":
        result = await github_sync(**args)
    elif kind == "zotero":
        result = await zotero_sync(**args)
    else:
        result = await web_sync(
            **args,
            ownership=ownership,
            max_depth=source.get("max_depth"),
            max_pages=source.get("max_pages"),
        )
    row = asdict(result)
    if result.error:
        row["error"] = redact_sync_error(RuntimeError(result.error))
    if kind == "web":
        row["page_count"] = (
            result.pages_added + result.pages_updated + result.pages_unchanged
            if result.ok
            else source.get("page_count", 0)
        )
    return row


async def _run_batch(kind, sources, tracker, ownership, results):
    for position, source in enumerate(sources):
        # Use the host, never URL credentials or query parameters in shared logs.
        if kind == "github":
            name = source.get("repo")
        elif kind == "zotero":
            ltype = source.get("library_type") or "user"
            lid = source.get("library_id") or ""
            cname = source.get("collection_name") or source.get("collection_key") or ""
            name = f"zotero:{ltype}/{lid}" + (f"/{cname}" if cname else "")
        else:
            name = urlsplit(source["url"]).hostname
        label = f"{position + 1}/{len(sources)} · {name}"
        observer = SourceProgress(tracker, position, len(sources), label)
        token = active_source.set(observer)
        try:
            observer.report("start")
            try:
                row = await _sync_one(kind, source, tracker, ownership)
            except Exception as exc:
                row = {"ok": False, "error": redact_sync_error(exc)}
            results.append(
                {
                    "source_id": source["id"],
                    "source": name,
                    "indexed_count": observer.indexed_count,
                    **row,
                }
            )
            observer.report("finish")
            if not row["ok"]:
                get_task_stream_manager().emit_log(tracker.task_id, f"{label}: {row['error']}")
            elif row.get("warning"):
                get_task_stream_manager().emit_log(tracker.task_id, f"{label}: {row['warning']}")
        finally:
            active_source.reset(token)


async def run_source_sync_task(
    *, kind, sources, tracker: ProgressTracker, ownership, owner, storage_workspace_id
):
    task_id = tracker.task_id
    stream = get_task_stream_manager()
    tasks = TaskIDManager.get_instance()
    results: list[dict] = []
    user_token = set_current_user(owner)
    library_token = library_request.set(False)
    scope = (
        workspace_context(storage_workspace_id)
        if storage_workspace_id is not None
        else nullcontext()
    )
    try:
        with scope:
            try:
                await _run_batch(kind, sources, tracker, ownership, results)
            except (Exception, asyncio.CancelledError) as exc:
                message = (
                    "Source sync cancelled."
                    if isinstance(exc, asyncio.CancelledError)
                    else redact_sync_error(exc)
                )
                tracker.update(ProgressStage.ERROR, message, error=message, results=results)
                tasks.update_task_status(task_id, "error", error=message)
                stream.emit_failed(task_id, message)
                if isinstance(exc, asyncio.CancelledError):
                    raise
                return
            failed = sum(not result["ok"] for result in results)
            succeeded = len(results) - failed
            key = "Source sync finished · {{succeeded}} succeeded, {{failed}} failed"
            params: dict[str, object] = {"succeeded": succeeded, "failed": failed}
            message = f"Source sync finished · {succeeded} succeeded, {failed} failed"
            error = results[0]["error"] if not succeeded else None
            tracker.update(
                ProgressStage.ERROR if not succeeded else ProgressStage.COMPLETED,
                message_key=key,
                message_params=params,
                current=len(results),
                total=len(results),
                results=results,
                indexed_count=sum(result["indexed_count"] for result in results),
                index_action="sync",
                error=error,
            )
            if not succeeded:
                tasks.update_task_status(task_id, "error", error=error)
                stream.emit_failed(task_id, error or message)
            else:
                tasks.update_task_status(task_id, "completed", results=results)
                stream.emit_complete(task_id, message)
    finally:
        ownership.close()
        library_request.reset(library_token)
        reset_current_user(user_token)
