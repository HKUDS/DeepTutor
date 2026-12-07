"""MiniMax Code backend — drive the local ``mcode`` CLI via ``mcode exec``.

Uses ``mcode exec --output-format stream-json``: a JSONL stream of typed events
(``exec.*``, ``session.*``, ``turn.*``, ``item.*``). Agent text arrives as
``agent_message`` items (``contentDelta`` while streaming, ``content`` when
complete); reasoning as ``reasoning`` items; tool use as ``tool_call`` items
with nested ``toolCall`` payloads. The final answer is also on
``exec.completed.result.output`` when the run succeeds.

Session continuity uses ``--session <id>`` against an existing active Session.
A fresh consult omits ``--session`` and records the ``sessionId`` the CLI mints
in the stream (ids look like ``mvs_…``). Auth and config are inherited from the
user's MiniMax Code data directory — no token is handled here.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from deeptutor.services.subagent.base import OnEvent, SubagentBackend
from deeptutor.services.subagent.config import BackendConfig
from deeptutor.services.subagent.process import (
    compact_field as _compact,
)
from deeptutor.services.subagent.process import (
    not_found_detail,
    probe_version,
    stream_process_lines,
    truncate_field,
)
from deeptutor.services.subagent.types import (
    EVENT_ERROR,
    EVENT_LOG,
    EVENT_REASONING,
    EVENT_TEXT,
    EVENT_TOOL,
    EVENT_TOOL_RESULT,
    ConsultResult,
    DetectResult,
    SubagentEvent,
)

logger = logging.getLogger(__name__)

_TOOL_HEADER_CHARS = 160
_TOOL_PRIMARY_ARGS = (
    "command",
    "path",
    "file_path",
    "pattern",
    "query",
    "url",
    "prompt",
    "description",
    "code",
)


class McodeBackend(SubagentBackend):
    kind = "mcode"
    display_name = "MiniMax Code"
    cli_command = "mcode"

    async def detect(self) -> DetectResult:
        ok, text = await probe_version([self.cli_command, "--version"])
        return DetectResult(
            kind=self.kind,
            display_name=self.display_name,
            available=ok,
            version=text if ok else "",
            detail="" if ok else not_found_detail(text, "mcode CLI not found on PATH"),
        )

    def _build_command(
        self,
        question: str,
        *,
        session_id: str | None,
        config: BackendConfig,
        images: list[str] | None = None,
    ) -> list[str]:
        cmd = [
            self.cli_command,
            "exec",
            "--output-format",
            "stream-json",
            "--prompt-mode",
            "coding",
            # Headless runs cannot answer interactive asks; full auto-approves,
            # off rejects. (``ask`` requires TUI/ACP.)
            "--permission",
            "full" if config.auto_approve else "off",
        ]
        if session_id:
            cmd += ["--session", session_id]
        if config.model:
            cmd += ["--model", config.model]
        if config.effort:
            cmd += ["--effort", config.effort]
        if config.system_prompt.strip() and not session_id:
            cmd += ["--append-system-prompt", config.system_prompt.strip()]
        if config.forward_images and images:
            for path in images:
                cmd += ["--file", path]
        cmd += list(config.extra_args)
        cmd.append(question)
        return cmd

    async def consult(
        self,
        question: str,
        *,
        on_event: OnEvent,
        cwd: str | None = None,
        session_id: str | None = None,
        config: BackendConfig | None = None,
        images: list[str] | None = None,
        partner_id: str | None = None,  # noqa: ARG002 — partner-only
    ) -> ConsultResult:
        config = config or BackendConfig()
        cmd = self._build_command(
            question, session_id=session_id, config=config, images=images
        )
        result = ConsultResult(session_id=session_id or "")
        # Track streaming text per item so contentDelta doesn't double-emit the
        # completed content as a second EVENT_TEXT.
        seen_message_ids: set[str] = set()
        emitted_tool_ids: set[str] = set()

        async def emit(
            kind: str, text: str, raw: dict[str, Any], meta: dict[str, Any] | None = None
        ) -> None:
            result.event_count += 1
            await on_event(SubagentEvent(kind=kind, text=text, raw=raw, meta=meta or {}))

        try:
            async for channel, line in stream_process_lines(cmd, cwd=cwd):
                if channel == "exit":
                    if line != "0" and result.success and not result.final_text:
                        result.success = False
                        result.error = f"mcode exited with code {line}"
                        await emit(EVENT_ERROR, result.error, {"returncode": line})
                    continue
                if channel == "stderr":
                    if line.strip():
                        await emit(EVENT_LOG, line, {"stream": "stderr"})
                    continue
                event = _parse_json(line)
                if event is None:
                    if line.strip():
                        await emit(EVENT_LOG, line, {"stream": "stdout"})
                    continue
                await self._handle_event(
                    event, result, emit, seen_message_ids, emitted_tool_ids
                )
        except Exception as exc:  # pragma: no cover - defensive process boundary
            logger.warning("mcode consult failed: %s", exc, exc_info=True)
            result.success = False
            result.error = str(exc)
            await emit(EVENT_ERROR, str(exc), {})

        return result

    async def _handle_event(
        self,
        event: dict[str, Any],
        result: ConsultResult,
        emit: Any,
        seen_message_ids: set[str],
        emitted_tool_ids: set[str],
    ) -> None:
        sid = str(event.get("sessionId") or "").strip()
        if sid and not result.session_id:
            result.session_id = sid

        etype = str(event.get("type") or "")
        if etype == "exec.completed":
            payload = event.get("result") if isinstance(event.get("result"), dict) else {}
            status = str(payload.get("status") or "").lower()
            output = str(payload.get("output") or "").strip()
            if output:
                result.final_text = output
            if status and status not in {"succeeded", "success", "completed", "ok"}:
                result.success = False
                result.error = (
                    str(payload.get("error") or "").strip()
                    or f"mcode exec finished with status {status}"
                )
                await emit(EVENT_ERROR, result.error, event)
            return

        if etype in {"item.started", "item.updated", "item.completed"}:
            item = event.get("item") if isinstance(event.get("item"), dict) else {}
            item_type = str(item.get("type") or "")
            item_id = str(item.get("id") or "")

            if item_type == "agent_message":
                if etype == "item.completed":
                    text = str(item.get("content") or "").strip()
                    if text:
                        result.final_text = text
                        if item_id not in seen_message_ids:
                            seen_message_ids.add(item_id)
                            await emit(EVENT_TEXT, text, event, {"merge_id": f"text:{item_id}"})
                    return
                delta = str(item.get("contentDelta") or "")
                if delta:
                    seen_message_ids.add(item_id)
                    await emit(
                        EVENT_TEXT, delta, event, {"merge_id": f"text:{item_id}"}
                    )
                return

            if item_type == "reasoning":
                text = str(item.get("content") or item.get("contentDelta") or "").strip()
                if text:
                    await emit(EVENT_REASONING, text, event)
                return

            if item_type == "tool_call":
                call = item.get("toolCall") if isinstance(item.get("toolCall"), dict) else {}
                call_id = str(call.get("id") or item_id)
                if etype in {"item.started", "item.updated"} and call_id not in emitted_tool_ids:
                    if call.get("input") is not None or call.get("name"):
                        emitted_tool_ids.add(call_id)
                        await emit(EVENT_TOOL, _render_tool_call(call), event)
                if etype == "item.completed":
                    if call_id not in emitted_tool_ids and (call.get("name") or call.get("input")):
                        emitted_tool_ids.add(call_id)
                        await emit(EVENT_TOOL, _render_tool_call(call), event)
                    text = _tool_result_text(call)
                    await emit(EVENT_TOOL_RESULT, truncate_field(text) or "(empty result)", event)
                return

            if etype == "item.completed" and item:
                await emit(EVENT_LOG, _compact(item), event)
            return

        if etype.endswith(".failed") or etype.endswith(".error"):
            msg = str(event.get("message") or event.get("error") or etype)
            result.success = False
            result.error = msg
            await emit(EVENT_ERROR, msg, event)
            return


def _render_tool_call(call: dict[str, Any]) -> str:
    name = str(call.get("name") or "tool")
    args = call.get("input")
    if isinstance(args, dict) and args:
        for key in _TOOL_PRIMARY_ARGS:
            value = args.get(key)
            if isinstance(value, str) and value.strip():
                return f"{name}({_inline(value)})"
        return f"{name}({_inline(_compact(args))})"
    return name


def _tool_result_text(call: dict[str, Any]) -> str:
    output = call.get("output")
    if isinstance(output, dict):
        content = output.get("content")
        if isinstance(content, list):
            parts = [
                str(part.get("text") or "")
                for part in content
                if isinstance(part, dict) and part.get("text")
            ]
            if parts:
                return "\n".join(parts).strip()
        for key in ("text", "result", "stdout"):
            value = output.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    if isinstance(output, str):
        return output.strip()
    return ""


def _parse_json(line: str) -> dict[str, Any] | None:
    line = line.strip()
    if not line or line[0] not in "{[":
        return None
    try:
        parsed = json.loads(line)
    except (ValueError, TypeError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _inline(text: str) -> str:
    one_line = " ".join(text.split())
    if len(one_line) > _TOOL_HEADER_CHARS:
        return one_line[:_TOOL_HEADER_CHARS].rstrip() + " …"
    return one_line


__all__ = ["McodeBackend"]
