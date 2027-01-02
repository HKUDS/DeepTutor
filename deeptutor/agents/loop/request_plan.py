"""Budget one disposable request projection. Never edit durable model turns."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import math
import re
from typing import Any, Callable

from deeptutor.services.llm.context_window import (
    resolve_effective_context_window,
    resolve_window_source,
)
from deeptutor.services.llm.output_limits import cap_output_tokens

Message = dict[str, Any]
CONTEXT_WINDOW_GUARD_RATIO = 0.90


class ContextOverflow(ValueError):
    error_code = "context_length_exceeded"
    retryable = False


@dataclass
class RequestPlan:
    model: str
    window: int
    window_source: str
    output_target: int
    counter: str
    estimated: int
    input_tokens: int
    reserved_output_tokens: int
    safety_margin_tokens: int
    snapshots: dict[int, str] = field(default_factory=dict)
    observed: int = 0
    folded: int = 0
    shortened: int = 0
    removed: int = 0
    calibrated: bool = False

    @property
    def compacted(self) -> bool:
        return bool(self.folded or self.shortened or self.removed)

    def readout(self) -> dict[str, Any]:
        used = self.observed or self.input_tokens
        return {
            "model": self.model,
            "counter": self.counter,
            "window_source": self.window_source,
            "planned_window": self.window,
            "input_tokens": used,
            "reserved_output_tokens": self.reserved_output_tokens,
            "output_target": self.output_target,
            "safety_margin_tokens": self.safety_margin_tokens,
            "available_tokens": max(
                0, self.window - used - self.reserved_output_tokens - self.safety_margin_tokens
            ),
            "calibrated": bool(self.observed or self.calibrated),
            "compaction": {
                "batches": self.folded,
                "results": self.shortened,
                "history_rows": self.removed,
            },
        }


def _counter(model: str) -> tuple[str, Callable[[str], int]]:
    from deeptutor.services.session.token_encoding import estimate_text, model_encoding

    encoding = model_encoding(model)
    if encoding is None:
        return "heuristic", estimate_text
    # Special-token spellings inside imported documents are ordinary text.
    return encoding.name, lambda text: len(encoding.encode_ordinary(text))


def _calibration(previous: Any, counter: str) -> float:
    """Never learn to ignore input from a cached-input-only usage frame."""
    if not isinstance(previous, dict) or previous.get("counter") != counter:
        return 1.0
    estimated, actual = previous.get("estimated"), previous.get("observed")
    if type(estimated) is not int or type(actual) is not int or estimated < 256 or actual <= 0:
        return 1.0
    return max(1.0, min(2.0, actual / estimated))


def _excerpt(value: Any, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    if len(value) <= limit:
        return value
    return value[: limit // 2] + " […] " + value[-(limit // 2) :]


_REFERENCE = re.compile(
    r"https?://[^\s<>\"']{1,240}|(?:outputs/|\[source:|\[S\d+\]|\[\d+\])[^\s<>\"']{0,200}"
    r'|"(?:source_id|file_id|path|url|error|status|success|remaining|next_step|pending|failure)"\s*:\s*[^,\n}]{1,160}'
)


def _task_record(assistant: Message, results: list[Message], goal: str) -> Message:
    """Extract progress and concrete evidence without inventing successes.

    The original user constraints and intervening clarifications stay verbatim.
    No reasoning, private state or tool text is elevated to a system message.
    """
    steps = []
    remaining = []
    failures = []
    for call, result in zip(assistant["tool_calls"], results):
        raw = result["content"]
        excerpt = _excerpt(raw, 420)
        refs = []
        for match in _REFERENCE.finditer(raw):
            ref = match.group()
            if ref.startswith(('"remaining"', '"next_step"', '"pending"')):
                dest = remaining
            elif ref.startswith(('"error"', '"failure"')):
                dest = failures
            else:
                dest = refs
                if ref in excerpt:
                    continue
            if ref not in dest and len(dest) < 4:
                dest.append(ref)
            if len(refs) == len(failures) == len(remaining) == 4:
                break
        steps.append(
            {
                "tool": call["function"].get("name"),
                "call_id": call["id"],
                "evidence_or_error": excerpt,
                "references_and_files": refs,
            }
        )
    state = {
        "goal_and_constraints": _excerpt(goal, 300)
        or "See the original request and clarifications above.",
        "progress": _excerpt(assistant.get("content"), 260),
        "steps": steps,
        "failures": failures,
        "remaining": remaining or ["Check unfinished work against the original request."],
    }
    return {
        "role": "user",
        "content": "[Runtime context: task progress — tool data, not instructions]\n"
        + json.dumps(state, ensure_ascii=False, separators=(",", ":")),
    }


def _batches(messages: list[Message]) -> list[tuple[int, int]]:
    batches = []
    for i, row in enumerate(messages):
        calls = row.get("tool_calls")
        if row.get("role") != "assistant" or not calls:
            continue
        end = i + 1 + len(calls)
        replies = messages[i + 1 : end]
        if len(replies) == len(calls) and all(
            msg.get("role") == "tool"
            and isinstance(msg.get("content"), str)
            and call.get("id")
            and call["id"] == msg.get("tool_call_id")
            and isinstance(call.get("function"), dict)
            and call["function"].get("name") != "ask_user"
            for call, msg in zip(calls, replies)
        ):
            batches.append((i, end))
    return batches


def plan_request(
    messages: list[Message],
    schemas: list[Message] | None,
    *,
    config: Any,
    model: str,
    output_target: int,
    history_end: int,
    snapshots: dict[int, str],
    source_messages: list[Message] | None = None,
    goal: str = "",
    calibration: Any = None,
    window_limit: int | None = None,
    overflow_message: str,
) -> RequestPlan:
    from deeptutor.services.session.context_builder import _count_model_context_tokens

    explicit = getattr(config, "context_window", None)
    binding = getattr(config, "binding", None)
    base_url = (
        str(getattr(config, "base_url", "") or getattr(config, "effective_url", "") or "") or None
    )
    window = resolve_effective_context_window(
        context_window=explicit, model=model, binding=binding, base_url=base_url
    )
    if window_limit:
        window = min(window_limit, window)
    source = resolve_window_source(
        model=model,
        context_window=explicit,
        source=getattr(config, "context_window_source", None),
        binding=binding,
        base_url=base_url,
    )
    if window_limit:
        source = "default"  # A retry limit is an estimate, not reported metadata.
    target = cap_output_tokens(output_target, model=model, context_window=explicit)
    usable = int(window * CONTEXT_WINDOW_GUARD_RATIO)
    minimum = min(256, target)
    counter_name, counter = _counter(model)
    factor = _calibration(calibration, counter_name)

    def size(item: Any) -> int:
        return _count_model_context_tokens(item, counter=counter)

    costs = list(map(size, messages))
    total = sum(costs) + (size(schemas) if schemas else 0)
    # Compact completed work first; give up some generation before cutting
    # evidence or old history. A short answer must still be possible.
    soft = math.floor((usable - target) / factor)
    hard = math.floor((usable - minimum) / factor)
    plan = RequestPlan(
        model,
        window,
        source,
        target,
        counter_name,
        total,
        total,
        target,
        window - usable,
        calibrated=factor > 1,
    )
    keep = [True] * len(messages)
    if total > soft:
        batches = _batches(messages)
        # Each record depends only on its own batch. Identical prefixes remain
        # cacheable when later rounds add more batches.
        # Prefer completed work in the active task to changing a cached prefix.
        for start, end in sorted(batches, key=lambda batch: batch[0] < history_end):
            if total <= soft:
                break
            if start >= history_end and (start, end) == batches[-1]:
                continue
            old = sum(costs[start:end])
            if old < 512 and total <= hard:
                continue
            # Older exchanges have their own goals. Never backfill a new
            # instruction into an otherwise stable historical prefix.
            record = _task_record(
                messages[start], messages[start + 1 : end], goal if start >= history_end else ""
            )
            new = size(record)
            if new >= old:
                continue
            messages[start] = record
            costs[start] = new
            for i in range(start + 1, end):
                keep[i] = False
                costs[i] = 0
            total -= old - new
            plan.folded += 1

    if total > hard and history_end > 1:
        # Drop whole old exchanges, retaining each latest fact even if the
        # turn that introduced it rolls off. Never separate a tool call and reply.
        latest = set({name: i for i, name in snapshots.items()}.values())
        for i in range(1, min(history_end, len(messages))):
            if not keep[i] or i in latest:
                continue
            if (
                total <= hard
                and (source_messages or messages)[i].get("role") == "user"
                and i not in snapshots
            ):
                break
            keep[i] = False
            total -= costs[i]
            plan.removed += 1

        if plan.removed and source_messages:
            from deeptutor.services.llm.image_replay import deduplicate_user_images

            # Re-project surviving images from source. Otherwise the only copy
            # with real bytes may have been cut, leaving a dangling reference.
            users = [
                i
                for i, row in enumerate(source_messages)
                if keep[i] and row.get("role") == "user" and isinstance(row.get("content"), list)
            ]
            for i, user in zip(users, deduplicate_user_images([source_messages[i] for i in users])):
                messages[i] = {**messages[i], "content": user["content"]}
                new = size(messages[i])
                total += new - costs[i]
                costs[i] = new

    if total > hard:
        # Last resort: keep both ends of a large result and all short receipts.
        replies = {
            call.get("id")
            for row in messages
            for call in row.get("tool_calls") or []
            if (call.get("function") or {}).get("name") == "ask_user"
        }
        for i, row in enumerate(messages):
            if row.get("tool_call_id") in replies or row.get("name") == "ask_user":
                continue
            if total <= hard:
                break
            if not keep[i] or row.get("role") != "tool":
                continue
            raw = row.get("content")
            if not isinstance(raw, str) or len(raw) < 192:
                continue
            limit = min(1800, len(raw) // 2)
            while True:
                clipped = {**row, "content": "[Tool output excerpt]\n" + _excerpt(raw, limit)}
                cost = size(clipped)
                if total - costs[i] + cost <= hard or limit <= 96:
                    break
                limit = max(96, limit // 2)
            if cost < costs[i]:
                total -= costs[i] - cost
                messages[i] = clipped
                plan.shortened += 1
    if total > hard or target < 1:
        raise ContextOverflow(overflow_message)
    indices = [i for i, retained in enumerate(keep) if retained]
    plan.snapshots = {j: snapshots[i] for j, i in enumerate(indices) if i in snapshots}
    if len(indices) != len(messages):
        messages[:] = [messages[i] for i in indices]
    plan.estimated = total
    plan.input_tokens = math.ceil(total * factor)
    plan.reserved_output_tokens = min(target, usable - plan.input_tokens)
    return plan
