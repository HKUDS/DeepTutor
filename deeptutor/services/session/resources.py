"""Read-only projection of persisted, generated chat resources."""

from __future__ import annotations

import base64
from dataclasses import dataclass, replace
from datetime import datetime, timezone
import hashlib
import json
import re
from typing import Any, Iterable, Literal
from urllib.parse import parse_qsl, unquote, urlsplit

from deeptutor.services.workspace.context import current_workspace_id

ResourceKind = Literal["all", "visualization", "video", "document", "audio", "other"]
KINDS = ("all", "visualization", "video", "document", "audio", "other")
_LABELS = {
    "visualization": "visualization 可视化",
    "video": "video 视频",
    "document": "document 文档",
    "audio": "audio 音频",
    "other": "other 其他",
}
_INLINE_LIMIT = 1024 * 1024
_DOCUMENT_SUFFIXES = {
    "csv",
    "doc",
    "docx",
    "htm",
    "html",
    "md",
    "pdf",
    "ppt",
    "pptx",
    "rtf",
    "txt",
    "xls",
    "xlsx",
}
_IMAGE_SUFFIXES = {
    "avif",
    "bmp",
    "gif",
    "heic",
    "ico",
    "jpeg",
    "jpg",
    "png",
    "svg",
    "tif",
    "tiff",
    "webp",
}
_VIDEO_SUFFIXES = {"m4v", "mov", "mp4", "webm"}
_AUDIO_SUFFIXES = {"aac", "flac", "m4a", "mp3", "ogg", "opus", "wav"}
MEDIA_TYPES = {
    "mp4": "video/mp4",
    "m4v": "video/mp4",
    "mov": "video/quicktime",
    "webm": "video/webm",
    "mp3": "audio/mpeg",
    "m4a": "audio/mp4",
    "wav": "audio/wav",
    "aac": "audio/aac",
    "ogg": "audio/ogg",
    "opus": "audio/ogg",
    "flac": "audio/flac",
}
_ID_PATTERN = re.compile(r"r1\.([A-Za-z0-9_-]{1,400})\.[0-9a-f]{32}")


def json_value(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except (ValueError, RecursionError):
            return None
    return value


def _object(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _date(*values: Any) -> str | None:
    for value in values:
        if value is None or isinstance(value, bool):
            continue
        try:
            if isinstance(value, str):
                try:
                    value = float(value)
                except ValueError:
                    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
                    parsed = parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
                    return (
                        parsed.astimezone(timezone.utc)
                        .isoformat(timespec="microseconds" if parsed.microsecond else "seconds")
                        .replace("+00:00", "Z")
                    )
            parsed = datetime.fromtimestamp(value, timezone.utc)
            return parsed.isoformat(
                timespec="microseconds" if parsed.microsecond else "seconds"
            ).replace("+00:00", "Z")
        except (TypeError, ValueError, OverflowError, OSError):
            continue
    return None


def _identifier(session_id: str, group: str, key: str) -> str:
    # The session hint bounds lookups; it is not an authorization credential.
    hint = base64.urlsafe_b64encode(session_id.encode()).decode().rstrip("=")
    raw = json.dumps([session_id, group, key]).encode()
    return f"r1.{hint}.{hashlib.sha256(raw).hexdigest()[:32]}"


def resource_session(resource_id: str) -> str | None:
    match = _ID_PATTERN.fullmatch(resource_id)
    if not match:
        return None
    token = match[1]
    try:
        session_id = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)).decode()
    except (ValueError, UnicodeError):
        return None
    # Keep the decoded session hint within the supported identifier alphabet.
    return session_id if re.fullmatch(r"[A-Za-z0-9_.:-]{1,256}", session_id) else None


@dataclass(frozen=True)
class Resource:
    resource_id: str
    kind: ResourceKind
    subtype: str
    title: str
    session_id: str
    session_title: str
    message_id: str | None
    turn_id: str | None
    created_at: str | None
    preview_type: str
    content: str | None = None
    reason: str = "unsupported"
    file_path: str | None = None
    source_seq: int | None = None

    def summary(self) -> dict[str, Any]:
        return {
            "resource_id": self.resource_id,
            "kind": self.kind,
            "subtype": self.subtype,
            "title": self.title,
            "session_id": self.session_id,
            "session_title": self.session_title,
            "message_id": self.message_id,
            "turn_id": self.turn_id,
            "created_at": self.created_at,
            "preview_descriptor": {"type": self.preview_type},
            "availability": (
                "unconfirmed"
                if self.preview_type in {"audio", "video", "file_text", "source"}
                else "available"
                if self.preview_type != "unavailable"
                else "unavailable"
            ),
        }

    def preview(self) -> dict[str, str]:
        if self.content is not None:
            return {"type": self.preview_type, "content": self.content}
        return {"type": "unavailable", "reason": self.reason}


def _bounded_structured_preview(value: Any) -> str | None:
    if not isinstance(value, (dict, list)):
        return None
    parts = []
    remaining = _INLINE_LIMIT
    try:
        for part in json.JSONEncoder(ensure_ascii=False, allow_nan=False).iterencode(value):
            if len(part) > remaining:
                return None
            remaining -= len(part.encode("utf-8"))
            if remaining < 0:
                return None
            parts.append(part)
    except (ValueError, TypeError, RecursionError):
        return None
    return "".join(parts)


def _resource(
    row: dict[str, Any],
    key: str,
    kind: ResourceKind,
    subtype: str,
    title: str,
    preview_type: str,
    content: Any,
    *,
    include_content: bool,
    file_path: str | None = None,
) -> Resource:
    session_id = str(row["session_id"])
    message_id = str(row["message_id"]) if row.get("message_id") is not None else None
    turn_id = str(row["turn_id"]) if row.get("turn_id") else None
    group = f"turn:{turn_id}" if turn_id else f"message:{message_id}"
    supported = preview_type != "unavailable"
    valid = file_path is not None
    if isinstance(content, str) and 0 < len(content) <= _INLINE_LIMIT:
        try:
            valid = len(content.encode("utf-8")) <= _INLINE_LIMIT
        except UnicodeEncodeError:
            valid = False
    valid = valid and supported
    return Resource(
        resource_id=_identifier(session_id, group, key),
        kind=kind,
        subtype=subtype,
        title=title,
        session_id=session_id,
        session_title=str(row.get("session_title") or ""),
        message_id=message_id,
        turn_id=turn_id,
        created_at=_date(
            row.get("timestamp"), row.get("message_timestamp"), row.get("turn_timestamp")
        ),
        preview_type=preview_type if valid else "unavailable",
        content=content if valid and include_content else None,
        reason="invalid" if supported else "unsupported",
        file_path=file_path if include_content else None,
    )


def _artifact_resource(
    row: dict[str, Any],
    artifact: dict[str, Any],
    *,
    include_content: bool,
    official_kind: ResourceKind | None = None,
) -> Resource | None:
    url = artifact.get("url")
    if not isinstance(url, str) or not url.startswith(
        ("/files/outputs/", "/files/workspace-items/")
    ):
        return None
    try:
        parsed = urlsplit(url)
        path = unquote(parsed.path, errors="strict")
        query = parse_qsl(parsed.query, keep_blank_values=True, strict_parsing=True)
    except (ValueError, UnicodeError):
        return None
    if (
        parsed.fragment
        or (query and query != [("dt_workspace", current_workspace_id())])
        or "\\" in path
        or any(ord(c) < 32 for c in path)
        or any(part in {"", ".", ".."} for part in path.split("/")[1:])
    ):
        return None
    filename = str(artifact.get("filename") or path.rsplit("/", 1)[-1])
    filename = filename.replace("\\", "/").rsplit("/", 1)[-1]
    ext = filename.rpartition(".")[2].lower()
    mime = str(artifact.get("mime_type") or artifact.get("content_type") or "").lower()
    if mime.startswith("image/") or ext in _IMAGE_SUFFIXES:
        return None
    kind: ResourceKind
    if official_kind is not None:
        kind = official_kind
    elif mime.startswith("video/") or ext in _VIDEO_SUFFIXES:
        kind = "video"
    elif mime.startswith("audio/") or ext in _AUDIO_SUFFIXES:
        kind = "audio"
    elif ext in _DOCUMENT_SUFFIXES:
        kind = "document"
    else:
        kind = "other"
    preview_type = "unavailable"
    if kind in {"audio", "video"} and MEDIA_TYPES.get(ext, "").startswith(f"{kind}/"):
        preview_type = kind
    elif kind in {"document", "other"} and ext in {"csv", "htm", "html", "md", "txt"}:
        preview_type = "file_text"
    # Only exact turn directory layouts can authorize legacy output bytes.
    if path.startswith("/files/outputs/"):
        logical = path.removeprefix("/files/outputs/").split("/")
        turn_id = row.get("turn_id")
        belongs_to_turn = bool(turn_id) and (
            len(logical) >= 5
            and logical[:2] == ["workspace", "chat"]
            and logical[3] == turn_id
            or len(logical) >= 7
            and logical[:3] == ["workspace", "outputs", "chat"]
            and logical[3:5] == [row.get("session_id"), turn_id]
        )
        if not belongs_to_turn:
            if official_kind is not None:
                return None
            preview_type = "unavailable"
    title = artifact.get("title") or artifact.get("label") or filename
    return _resource(
        row,
        f"file:{path}",
        kind,
        ext or "file",
        str(title)[:200],
        preview_type,
        None,
        include_content=include_content,
        file_path=path,
    )


def first_video_lesson_page(metadata: Any) -> dict[str, Any] | None:
    """Match chat's first HTML link in artifacts, including unsupported competing links."""
    artifacts = _object(metadata).get("artifacts")
    for artifact in artifacts if isinstance(artifacts, list) else ():
        if not isinstance(artifact, dict) or artifact.get("type") != "html":
            continue
        url = artifact.get("url")
        # Strip a subset of JS whitespace: an ambiguous earlier link can only suppress a CTA.
        if isinstance(url, str) and url.strip(" \t\r\n\v\f"):
            return artifact
    return None


def collect_resources(
    rows: Iterable[dict[str, Any]], *, include_content: bool = False
) -> dict[str, Resource]:
    resources: dict[str, Resource] = {}
    for row in rows:
        metadata = _object(json_value(row.get("metadata")))
        source = row.get("source")
        attachments = json_value(row.get("attachments"))
        for entry in attachments if isinstance(attachments, list) else ():
            attachment = _object(entry)
            if (
                attachment.get("generated") is True
                and (
                    resource := _artifact_resource(row, attachment, include_content=include_content)
                )
                is not None
            ):
                resources.setdefault(resource.resource_id, resource)
        if source in {"math_animator", "video_lesson", "audio_overview"} or (
            source == "visualize" and metadata.get("render_type") == "manim_video"
        ):
            official_kind: ResourceKind = "audio" if source == "audio_overview" else "video"
            lesson_page = (
                first_video_lesson_page(metadata)
                if source == "video_lesson" and row.get("type") == "result"
                else None
            )
            for key in ("artifacts", "workspace_items"):
                artifacts = metadata.get(key)
                for entry in artifacts if isinstance(artifacts, list) else ():
                    artifact = _object(entry)
                    filename = artifact.get("filename")
                    if not isinstance(filename, str):
                        continue
                    ext = filename.rpartition(".")[2].lower()
                    if not (
                        official_kind == "audio"
                        and ext in _AUDIO_SUFFIXES
                        or official_kind == "video"
                        and (ext in _VIDEO_SUFFIXES or source == "video_lesson" and ext == "html")
                    ):
                        continue
                    resource = _artifact_resource(
                        row,
                        artifact,
                        include_content=include_content,
                        official_kind=official_kind,
                    )
                    if resource is None:
                        continue
                    turn_id = resource.turn_id
                    seq = row.get("seq")
                    if (
                        key == "artifacts"
                        and artifact is lesson_page
                        and resource.message_id
                        and turn_id
                        and isinstance(seq, int)
                        and artifact.get("filename") == "lesson.html"
                        and artifact.get("content_type") == "text/html"
                        and artifact["url"]
                        == f"/files/outputs/workspace/chat/video_lesson/{turn_id}/artifacts/lesson.html"
                    ):
                        resource = replace(resource, preview_type="source", source_seq=seq)
                    previous = resources.get(resource.resource_id)
                    if (
                        previous is None
                        or previous.preview_type != "source"
                        or resource.preview_type == "source"
                    ):
                        resources[resource.resource_id] = resource
            continue
        if row.get("type") == "tool_result":
            if metadata.get("tool") != "geogebra_analysis":
                continue
            commands = _object(metadata.get("tool_metadata")).get("final_ggb_commands")
            if (
                not isinstance(commands, list)
                or not commands
                or not all(isinstance(command, str) and command.strip() for command in commands)
            ):
                continue
            key = metadata.get("call_id") or row.get("seq")
            if key is not None:
                resource = _resource(
                    row,
                    f"geogebra:{key}",
                    "visualization",
                    "geogebra",
                    "GeoGebra",
                    "text",
                    "\n".join(commands),
                    include_content=include_content,
                )
                resources.setdefault(resource.resource_id, resource)
            continue
        report = _object(metadata.get("metadata"))
        if source == "deep_research" and report.get("mode") == "agentic_research":
            resource = _resource(
                row,
                "deep_research:report",
                "document",
                "markdown",
                str(report.get("topic") or "Research report")[:200],
                "text",
                metadata.get("response"),
                include_content=include_content,
            )
            resources.setdefault(resource.resource_id, resource)
            continue
        render_type = metadata.get("render_type")
        if source != "visualize" or not isinstance(render_type, str):
            continue
        if render_type not in {"svg", "html", "chartjs", "mermaid", "mindmap", "geogebra"}:
            continue
        payload = _object(metadata.get("payload"))
        preview_type = render_type if render_type in {"svg", "html", "mermaid"} else "text"
        presentation = _object(metadata.get("presentation"))
        title = next(
            (
                candidate.strip()
                for candidate in (
                    presentation.get("title"),
                    metadata.get("title"),
                    payload.get("title"),
                )
                if isinstance(candidate, str) and candidate.strip()
            ),
            render_type.upper(),
        )
        content = payload.get("data")
        if render_type in {"chartjs", "geogebra"} and not isinstance(content, str):
            content = _bounded_structured_preview(content)
        resource = _resource(
            row,
            f"visualize:{render_type}",
            "visualization",
            render_type,
            title[:200],
            preview_type,
            content,
            include_content=include_content,
        )
        resources.setdefault(resource.resource_id, resource)
    return resources


def resource_page(
    rows: Iterable[dict[str, Any]], *, kind: ResourceKind, q: str, limit: int, offset: int
) -> dict[str, Any]:
    query = q.strip().casefold()
    counts = dict.fromkeys(KINDS, 0)
    matches = []
    for resource in collect_resources(rows).values():
        if query and not any(
            query in value.casefold()
            for value in (
                resource.title,
                resource.session_title,
                resource.subtype,
                _LABELS[resource.kind],
            )
        ):
            continue
        counts[resource.kind] += 1
        counts["all"] += 1
        if kind == "all" or resource.kind == kind:
            matches.append(resource)
    matches.sort(key=lambda resource: resource.resource_id)
    matches.sort(key=lambda resource: (resource.created_at or "").removesuffix("Z"), reverse=True)
    return {
        "items": [resource.summary() for resource in matches[offset : offset + limit]],
        "counts": counts,
        "total": len(matches),
        "limit": limit,
        "offset": offset,
    }
