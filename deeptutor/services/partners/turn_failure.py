"""What a partner says when a turn ends without an answer.

Provider errors arrive as whatever the SDK raised: nested JSON, account
identifiers, sometimes part of a key. None of that belongs in a chat bubble, an
IM message or the saved history, so the partner boundary keeps only *what kind*
of failure it was and writes its own sentence. The raw error stays in the
server log, where the orchestrator already records it.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import re
from typing import Any

from deeptutor.core.stream import StreamEvent

#: Metadata key marking a failed reply on stream events and saved messages.
TURN_FAILURE_KEY = "turn_failure"

# Written by releases that stored the raw provider error as the reply.
_LEGACY_PREFIX = "Sorry, the turn failed: "

#: Sending the same question again can only help for these.
_RETRYABLE_KINDS = frozenset({"rate_limited", "unavailable", "unknown"})

_STATUS_KINDS = {
    401: "auth",
    403: "forbidden",
    404: "model_missing",
    408: "unavailable",
    429: "rate_limited",
}

_STATUS_RE = re.compile(r"(?:\bHTTP|\bstatus(?:[ _]code)?|\berror code)\W{0,4}([45]\d\d)\b", re.I)

# A loop notice that quotes the error it recovered from, body and all.
_QUOTED_ERROR_RE = re.compile(_STATUS_RE.pattern + r"|\{\s*['\"]", re.I)
_STEP_FAILED = {
    "en": "A step failed; answering with what has been gathered.",
    "zh": "某一步执行失败，将基于已收集的材料作答。",
}

# For errors that carry no status, including the loop's own localized notices.
_TEXT_KINDS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "auth",
        re.compile(r"rejected the credentials|authentication|invalid api key|凭据|鉴权|认证", re.I),
    ),
    ("rate_limited", re.compile(r"rate.?limit|out of quota|限流|额度|配额", re.I)),
    (
        "model_missing",
        re.compile(r"model does not exist|no such model|model not found|模型不存在", re.I),
    ),
    (
        "unavailable",
        re.compile(
            r"server-side error|could not reach|unable to reach|interrupted|timed? ?out|"
            r"connection|服务端返回错误|无法连接|中断|超时",
            re.I,
        ),
    ),
)

_MESSAGES = {
    "en": {
        "auth": "I couldn't answer: the model service rejected its sign-in. "
        "Check the API key for this model, or choose another model.",
        "forbidden": "I couldn't answer: the model service refused this request. "
        "Sending it again won't help. Choose another model, or check the account's access.",
        "rate_limited": "I couldn't answer: the model service is rate limited or out of quota. "
        "Try again later, or choose another model.",
        "model_missing": "I couldn't answer: the selected model isn't available to this account. "
        "Choose another model.",
        "rejected": "I couldn't answer: the model service couldn't accept this request. "
        "Change the question or choose another model.",
        "unavailable": "I couldn't answer: the model service didn't respond properly. "
        "Try sending your question again.",
        "config": "I couldn't answer: no usable model is set up.",
        "unknown": "I couldn't finish this answer because something went wrong. "
        "Try sending your question again.",
    },
    "zh": {
        "auth": "没能回答：模型服务的身份验证失败。请检查这个模型的 API Key，或换一个模型。",
        "forbidden": "没能回答：模型服务拒绝了这次请求，原样重发不会有用。"
        "请换一个模型，或检查账号的访问权限。",
        "rate_limited": "没能回答：模型服务限流或额度不足。请稍后再试，或换一个模型。",
        "model_missing": "没能回答：当前账号无法使用所选模型。请换一个模型。",
        "rejected": "没能回答：模型服务无法接受这次请求。请修改问题，或换一个模型。",
        "unavailable": "没能回答：模型服务没有正常响应。请重新发送你的问题。",
        "config": "没能回答：还没有可用的模型。",
        "unknown": "出了点问题，这次回答没有完成。请重新发送你的问题。",
    },
}


@dataclass(frozen=True, slots=True)
class TurnFailure:
    """A failed turn, described only by facts that are safe to show and store."""

    kind: str
    retryable: bool
    #: DeepTutor's own words, when they say more than the kind does.
    detail: str = ""

    def message(self, language: str = "en") -> str:
        copy = _MESSAGES["zh" if language.startswith("zh") else "en"]
        text = copy.get(self.kind, copy["unknown"])
        return f"{text} {self.detail}" if self.detail else text

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "retryable": self.retryable}


def _of_kind(kind: str) -> TurnFailure:
    return TurnFailure(kind, kind in _RETRYABLE_KINDS)


def _status_kind(status: int) -> str:
    if status in _STATUS_KINDS:
        return _STATUS_KINDS[status]
    return "unavailable" if status >= 500 else "rejected"


def classify_error(text: str, metadata: dict[str, Any] | None = None) -> TurnFailure:
    """Sort a raw error into a kind. The text itself never leaves this function."""
    metadata = metadata or {}
    facts = metadata.get("provider_failure")
    status = facts.get("http_status") if isinstance(facts, dict) else None
    if not isinstance(status, int):
        found = _STATUS_RE.search(text)
        status = int(found.group(1)) if found else None
    if status is not None:
        failure = _of_kind(_status_kind(status))
    elif metadata.get("error_code") == "provider_request_rejected":
        failure = _of_kind("rejected")
    else:
        failure = _of_kind(
            next((kind for kind, pattern in _TEXT_KINDS if pattern.search(text)), "unknown")
        )
    # The engine may know a resend is pointless; it never makes a refusal retryable.
    if metadata.get("retryable") is False:
        failure = replace(failure, retryable=False)
    return failure


def classify_exception(exc: Exception) -> TurnFailure:
    from deeptutor.services.llm.exceptions import LLMConfigError

    if isinstance(exc, LLMConfigError):
        return TurnFailure("config", False, detail=str(exc))
    status = getattr(exc, "status_code", None)
    facts = {"provider_failure": {"http_status": status}} if isinstance(status, int) else None
    return classify_error(f"{type(exc).__name__}: {exc}", facts)


def safe_error_event(event: StreamEvent, failure: TurnFailure, language: str) -> StreamEvent:
    """*event* with the raw provider error replaced, for viewers and storage."""
    metadata = {
        key: value for key, value in (event.metadata or {}).items() if key != "provider_failure"
    }
    return replace(
        event,
        content=failure.message(language),
        metadata={**metadata, "retryable": failure.retryable},
    )


def safe_notice_event(event: StreamEvent, language: str) -> StreamEvent:
    """*event*, minus a provider error quoted inside a loop warning."""
    if (event.metadata or {}).get("trace_kind") != "warning" or not _QUOTED_ERROR_RE.search(
        event.content or ""
    ):
        return event
    return replace(event, content=_STEP_FAILED["zh" if language.startswith("zh") else "en"])


def present_saved_failure(record: dict[str, Any]) -> None:
    """Show a reply saved with its raw provider error as a safe, marked failure.

    Only the loaded copy changes; the conversation file is left as it was.
    """
    content = record.get("content")
    if (
        record.get("role") != "assistant"
        or not isinstance(content, str)
        or not content.startswith(_LEGACY_PREFIX)
    ):
        return
    failure = classify_error(content[len(_LEGACY_PREFIX) :])
    record["content"] = failure.message()
    record["metadata"] = {**(record.get("metadata") or {}), TURN_FAILURE_KEY: failure.to_dict()}
    if isinstance(record.get("events"), list):
        record["events"] = [_present_saved_event(item, failure) for item in record["events"]]


def _present_saved_event(item: Any, failure: TurnFailure) -> Any:
    if not isinstance(item, dict):
        return item
    metadata = item.get("metadata") or {}
    if item.get("type") == "error":
        safe = {key: value for key, value in metadata.items() if key != "provider_failure"}
        return {**item, "content": failure.message(), "metadata": safe}
    if metadata.get("trace_kind") == "warning" and _QUOTED_ERROR_RE.search(
        str(item.get("content") or "")
    ):
        return {**item, "content": _STEP_FAILED["en"]}
    return item


def saved_failure(record: dict[str, Any]) -> dict[str, Any] | None:
    failure = (record.get("metadata") or {}).get(TURN_FAILURE_KEY)
    return failure if isinstance(failure, dict) else None


__all__ = [
    "TURN_FAILURE_KEY",
    "TurnFailure",
    "classify_error",
    "classify_exception",
    "present_saved_failure",
    "safe_error_event",
    "safe_notice_event",
    "saved_failure",
]
