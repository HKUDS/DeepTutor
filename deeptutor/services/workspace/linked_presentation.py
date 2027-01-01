"""Present workspace files an answer links when the model skipped that step.

``exec`` and the media tools save files under ``outputs/`` and, in a workspace,
tell the model to call ``workspace_present`` before linking them. A link written
without that call points at a file the chat cannot open (#3217). At the end of
a completed turn, files this turn produced and the answer actually names are
published through the same snapshot path ``workspace_present`` uses.
"""

from __future__ import annotations

from collections.abc import Mapping
import logging
from pathlib import PurePosixPath
import re
from typing import Any
from urllib.parse import quote, unquote

logger = logging.getLogger(__name__)

_MAX_PRESENT = 20
_FENCE = re.compile(r"```.*?```", re.DOTALL)
_MARKDOWN_TARGET = re.compile(r"\[[^\]\n]*\]\(([^)\s]+)\)")
_REFERENCE_TARGET = re.compile(r"(?m)^\s{0,3}\[[^\]\n]+\]:[ \t]*(\S+)")
_HTML_HREF = re.compile(r"""(?i)\bhref\s*=\s*["']([^"']+)["']""")


def remember_unpresented_outputs(
    pending: set[str],
    sources: list[dict[str, Any]],
    metadata_by_id: Mapping[str, Mapping[str, Any]],
) -> None:
    """Track ``outputs/`` files this turn saved but has not presented yet."""

    presented = _presented_paths(sources)
    for meta in metadata_by_id.values():
        if not isinstance(meta, Mapping):
            continue
        for item in meta.get("workspace_items") or []:
            rel = _output_relative(item.get("relative_path") if isinstance(item, Mapping) else "")
            if rel:
                presented.add(rel)
        for artifact in meta.get("artifacts") or []:
            if not isinstance(artifact, Mapping):
                continue
            rel = _output_relative(artifact.get("relative_path"))
            if not rel:
                continue
            if rel in presented:
                pending.discard(rel)
            else:
                pending.add(rel)
    pending.difference_update(presented)


def publish_linked_outputs(context: Any, state: Any, final_text: str) -> None:
    """Publish this turn's unpresented files that the final answer names."""

    pending: set[str] = state.unpresented_outputs
    if not pending or not final_text:
        return
    chosen = _paths_to_present(final_text, pending)
    if not chosen:
        return
    workspace = getattr(getattr(context, "runtime", None), "workspace", None)
    workspace_id = str(getattr(workspace, "workspace_id", "") or "")
    if not workspace_id:
        return
    from deeptutor.services.workspace import WorkspaceError, get_content_workspace_service

    service = get_content_workspace_service()
    try:
        binding = service.binding_by_id(workspace_id)
    except WorkspaceError:
        logger.debug("Skipping linked presentation; workspace %s is unavailable", workspace_id)
        return
    ready: list[str] = []
    for relative in chosen:
        try:
            source = service.resolve(binding, relative)
        except WorkspaceError:
            continue
        if source.is_file():
            ready.append(relative)
    if not ready:
        return
    try:
        items = service.publish(binding, [{"path": relative} for relative in ready])
    except WorkspaceError:
        logger.debug("Could not present files linked in the answer", exc_info=True)
        return
    for item in items:
        state.sources.append({"type": "workspace_item", **item.to_dict()})
        pending.discard(item.relative_path)
    if items:
        logger.info(
            "Presented %s workspace file(s) the answer linked without workspace_present",
            len(items),
        )


def _presented_paths(sources: list[dict[str, Any]]) -> set[str]:
    presented: set[str] = set()
    for source in sources:
        if not isinstance(source, dict) or source.get("type") != "workspace_item":
            continue
        rel = _output_relative(source.get("relative_path"))
        if rel:
            presented.add(rel)
    return presented


# A longer filename can contain a shorter one: ``report.docx`` is a prefix of
# ``report.docx.bak``, and ``报告.docx`` is a prefix of ``报告.docx副本``.
# Letters and digits count in any script. A period continues the name only
# when another path character follows it; a sentence period does not.
_PATH_PUNCTUATION = "._-+%~/"


def _continues_path(character: str) -> bool:
    return character.isalnum() or character in _PATH_PUNCTUATION


def _mention_stops(text: str, end: int) -> bool:
    """Whether *end* is the boundary after a mentioned filename."""
    if end >= len(text):
        return True
    if text[end] != ".":
        return not _continues_path(text[end])
    probe = end
    while probe < len(text) and text[probe] == ".":
        probe += 1
    return probe >= len(text) or not _continues_path(text[probe])


def _mentions_path(text: str, path: str) -> bool:
    if not path:
        return False
    start = 0
    while True:
        index = text.find(path, start)
        if index < 0:
            return False
        if _mention_stops(text, index + len(path)):
            return True
        start = index + 1


def _paths_to_present(text: str, pending: set[str]) -> list[str]:
    visible = _FENCE.sub("", text)
    chosen: list[str] = []
    seen: set[str] = set()
    for path in _linked_output_paths(visible):
        if path in pending and path not in seen:
            chosen.append(path)
            seen.add(path)
    for path in sorted(pending):
        if path in seen:
            continue
        encoded = quote(path, safe="/")
        mentioned = _mentions_path(visible, path)
        if not mentioned and encoded != path:
            mentioned = _mentions_path(visible, encoded)
        if mentioned:
            chosen.append(path)
            seen.add(path)
    return chosen[:_MAX_PRESENT]


def _linked_output_paths(text: str) -> list[str]:
    raw_targets = [
        *_MARKDOWN_TARGET.findall(text),
        *_REFERENCE_TARGET.findall(text),
        *_HTML_HREF.findall(text),
    ]
    paths: list[str] = []
    seen: set[str] = set()
    for raw in raw_targets:
        path = _from_link_target(raw)
        if path and path not in seen:
            seen.add(path)
            paths.append(path)
    return paths


def _from_link_target(raw: str) -> str:
    value = unquote(str(raw or "").strip().strip("<>"))
    value = value.split("?", 1)[0].split("#", 1)[0].replace("\\", "/")
    if not value or "://" in value or "\x00" in value:
        return ""
    relative = value.lstrip("/")
    marker = "outputs/"
    index = relative.find(marker)
    if index < 0 or (index > 0 and relative[index - 1] != "/"):
        return ""
    return _output_relative(relative[index:])


def _output_relative(value: object) -> str:
    raw = str(value or "").strip().replace("\\", "/")
    if not raw or "\x00" in raw:
        return ""
    candidate = PurePosixPath(raw)
    if candidate.is_absolute():
        return ""
    parts = tuple(part for part in candidate.parts if part not in {"", "."})
    if not parts or any(part == ".." for part in parts) or parts[0] != "outputs":
        return ""
    return PurePosixPath(*parts).as_posix()


__all__ = ["publish_linked_outputs", "remember_unpresented_outputs"]
