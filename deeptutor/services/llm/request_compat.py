"""Provider-error classifiers used by retry and graceful-degradation paths."""

from __future__ import annotations

import ast
import json
import re
from typing import Any, Literal

import httpx

from .exceptions import LLMProviderTransportError, LLMTimeoutError


def _exception_chain(exc: Exception):
    """Yield an exception and its wrapped causes without looping forever."""
    pending = [exc]
    seen: set[int] = set()
    while pending:
        current = pending.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        yield current
        nested = getattr(current, "exceptions", ())
        if isinstance(nested, tuple):
            pending.extend(item for item in nested if isinstance(item, Exception))
        cause = current.__cause__ or current.__context__
        if isinstance(cause, Exception):
            pending.append(cause)


_MAX_LOGGED_ERROR_CHARS = 2000


def logged_error_text(exc: Exception) -> str:
    """``error_text`` bounded for a log line.

    The compat predicates only scan this text, but a log line is different:
    ``data/user/logs/deeptutor.jsonl`` is what a user is asked to attach to a
    bug report, and some providers echo the rejected request back — the tool
    schemas, occasionally the messages themselves. The parameter a provider
    objects to is always near the front, so cap it rather than ship an
    unbounded copy of the request into a file destined for a public issue.
    """
    text = error_text(exc)
    if len(text) <= _MAX_LOGGED_ERROR_CHARS:
        return text
    dropped = len(text) - _MAX_LOGGED_ERROR_CHARS
    return f"{text[:_MAX_LOGGED_ERROR_CHARS]}… (+{dropped} chars)"


def error_text(exc: Exception) -> str:
    """Return the best available lowercase provider error body."""
    response = getattr(exc, "response", None)
    body = (
        getattr(exc, "body", None)
        or getattr(exc, "doc", None)
        or getattr(response, "text", None)
        or getattr(exc, "message", None)
        or str(exc)
    )
    return str(body).lower()


def is_stream_options_unsupported(exc: Exception) -> bool:
    """Whether a provider rejected OpenAI's ``stream_options`` parameter.

    Generic parameter-error phrases ("unknown parameter", "extra inputs are not
    permitted") are not enough on their own: a 422 rejecting an image block
    (``extra_forbidden`` on ``image_url``) would otherwise strip
    ``stream_options`` and skip the image fallback, failing the turn anyway.
    """
    text = error_text(exc)
    if "stream_options" in text or "stream options" in text:
        return True
    return "include_usage" in text and any(
        marker in text
        for marker in (
            "unknown",
            "unrecognized",
            "unsupported",
            "unexpected",
            "extra",
            "not permitted",
        )
    )


def is_response_format_unsupported(exc: Exception) -> bool:
    """Whether a provider rejected OpenAI's ``response_format`` parameter.

    Seen from LM Studio + Gemma (``'response_format.type' must be 'json_schema'
    or 'text'``) and DashScope (``'json_object' is not supported by this
    model``). One predicate for every execution path, so the graceful
    drop-and-retry behaves the same wherever the request was made.
    """
    text = error_text(exc)
    # Value-specific markers name a response_format value directly, so they
    # stand on their own — DashScope's rejection ("'json_object' is not
    # supported by this model") never mentions ``response_format`` itself.
    if any(
        marker in text
        for marker in (
            "json_object",
            "json_schema",
            "must be 'json_schema' or 'text'",
            "specified for 'response_format.type' is not valid",
        )
    ):
        return True
    # Generic markers ("unsupported", "not valid") are gated behind an explicit
    # response_format mention so an unrelated unsupported-parameter error (e.g.
    # stream_options) does not spuriously drop response_format.
    if "response_format" not in text and "response format" not in text:
        return False
    return any(
        marker in text
        for marker in (
            "not supported",
            "unsupported",
            "not valid",
        )
    )


_REASONING_FIELD_MARKERS = (
    "reasoning_effort",
    "reasoning effort",
    "reasoning.effort",
    "enable_thinking",
    "reasoning_split",
    "extra_body.thinking",
    "extra_body.reasoning",
    "thinking.type",
    "'thinking'",
    '"thinking"',
    "'reasoning'",
    '"reasoning"',
    "parameter: reasoning",
    "parameter reasoning",
    "argument: reasoning",
    "argument reasoning",
    "field: reasoning",
    "field reasoning",
    "parameter: thinking",
    "parameter thinking",
    "argument: thinking",
    "argument thinking",
    "field: thinking",
    "field thinking",
    "reasoning is not supported",
    "reasoning is unsupported",
    "does not support reasoning",
    "thinking is not supported",
    "thinking is unsupported",
    "does not support thinking",
)

_REASONING_STRUCTURED_FIELD_NAMES = frozenset(
    {
        "reasoning_effort",
        "reasoning",
        "enable_thinking",
        "reasoning_split",
        "thinking",
        "thinking_budget",
        "budget_tokens",
    }
)

_REASONING_PARAM_UNKNOWN_MARKERS = (
    "unknown parameter",
    "unknown_parameter",
    "unrecognized request argument",
    "unsupported parameter",
    "unsupported_parameter",
    "extra inputs are not permitted",
    "extra_forbidden",
    "unexpected keyword",
)

# Parameter-level phrasing that contains "not a valid", which must NOT be
# mistaken for a value rejection (e.g. "reasoning_effort is not a valid
# parameter for this model").
_REASONING_PARAM_INVALID_NOUN_RE = re.compile(
    r"\b(?:is\s+)?not\s+(?:a\s+)?valid\s+(?:parameter|param|field|argument|arg|key|property|attribute)\b"
)

# Unambiguous value-level markers: these never describe an unknown parameter
# name on their own.
_REASONING_VALUE_EXPLICIT_MARKERS = (
    "unsupported parameter value",
    "unsupported_parameter_value",
    "unknown parameter value",
    "unknown_parameter_value",
    "invalid value",
    "invalid_value",
    "unsupported value",
    "unsupported_value",
    "invalid_enum_value",
    "literal_error",
    "invalid choice",
    "invalid option",
    "supported values",
    "allowed values",
    "valid values",
    "invalid reasoning_effort",
    "invalid reasoning effort",
    "unsupported reasoning_effort value",
    "unsupported reasoning effort value",
)

# Generic "not valid" value phrasing, explicitly excluding "not a valid
# parameter/field/argument/key/property/attribute".
_REASONING_VALUE_NOT_VALID_RE = re.compile(
    r"\b(?:is\s+)?not\s+(?:a\s+)?valid\b"
    r"(?!\s+(?:parameter|param|field|argument|arg|key|property|attribute)\b)"
)

_REASONING_VALUE_CONSTRAINT_RE = re.compile(
    r"(?:reasoning[_ .]effort|thinking(?:\.type)?)\s+must\s+be\b"
)

_EFFORT_VALUE_TOKEN = (
    r"(?:none|minimal|minimum|low|medium|high|xhigh|max|adaptive|enabled|disabled)"
)
_EFFORT_VALUE_WORD_RE = re.compile(
    rf"(?:['\"]{_EFFORT_VALUE_TOKEN}['\"]|\b{_EFFORT_VALUE_TOKEN}\b)"
)

# Request-body parameter names that appear in parameter-name allow-lists such
# as "Unknown parameter 'reasoning_effort'. Expected one of: messages, model,
# temperature, max_tokens."
_PARAM_ALLOWLIST_NAME_RE = re.compile(
    r"\b(?:messages|max_tokens|max_completion_tokens|temperature|top_p|stream|"
    r"stream_options|tools|tool_choice|frequency_penalty|presence_penalty|stop|n)\b"
)

# Enumeration clauses ("must be one of ...", "expected one of ...",
# "input should be ...", "only supports ...") are ambiguous out of context:
# they may enumerate valid effort *values* OR valid request *parameter names*.
_REASONING_ENUM_CLAUSE_RE = re.compile(
    r"(?:must be one of|expected one of|should be one of|input should be|"
    r"only supports|only accepts)\s*[:\-]?\s*([^\n]{0,160})"
)

_REASONING_VALUE_IN_UNSUPPORTED_RE = re.compile(
    rf"(?:"
    rf"(?:['\"]?(?:reasoning[_ .]effort|thinking(?:\.type)?)['\"]?\s+does\s+not\s+support)"
    rf"|(?:['\"]?reasoning[_ .]effort['\"]?\s*(?:=|:|\s+)\s*['\"]?{_EFFORT_VALUE_TOKEN}['\"]?(?:$|[^a-z0-9_]))"
    rf"|(?:(?:['\"]{_EFFORT_VALUE_TOKEN}['\"]|\b{_EFFORT_VALUE_TOKEN}\b)\s+(?:is\s+)?(?:not\s+(?:a\s+)?supported|unsupported|not\s+allowed|invalid))"
    rf"|(?:does\s+not\s+support\s+(?:the\s+)?(?:value\s+|level\s+|effort\s+)?['\"]?{_EFFORT_VALUE_TOKEN}['\"]?(?:$|[^a-z0-9_]))"
    rf"|(?:(?:invalid|unsupported)\s+(?:value|level|effort|mode))"
    rf")"
)


def _extract_structured_validation_items(exc: Exception, text: str) -> list[dict[str, Any]] | None:
    """Extract Pydantic / FastAPI style ``detail`` / ``errors`` validation item lists.

    Returns ``None`` when the error is not a structured list of per-field
    validation items (plain string errors fall through to clause matching).
    """
    candidates: list[Any] = []
    for attr in ("body", "doc"):
        raw = getattr(exc, attr, None)
        if isinstance(raw, (dict, list)):
            candidates.append(raw)
    response = getattr(exc, "response", None)
    raw_resp_text = getattr(response, "text", None)
    for raw_str in (raw_resp_text, text):
        if not isinstance(raw_str, str):
            continue
        start = raw_str.find("{")
        if start == -1:
            start = raw_str.find("[")
        if start == -1:
            continue
        end_char = "}" if raw_str[start] == "{" else "]"
        end = raw_str.rfind(end_char)
        snippet = raw_str[start : end + 1].strip() if end >= start else raw_str[start:].strip()
        for parser in (json.loads, ast.literal_eval):
            try:
                parsed = parser(snippet)
            except Exception:
                continue
            if isinstance(parsed, (dict, list)):
                candidates.append(parsed)
                break

    for obj in candidates:
        items = obj.get("detail") if isinstance(obj, dict) else obj
        if not isinstance(items, list) and isinstance(obj, dict):
            items = obj.get("errors")
        if isinstance(items, list) and items and all(isinstance(it, dict) for it in items):
            if any("loc" in it or "type" in it or "msg" in it for it in items):
                return items
    return None


def _item_targets_reasoning_field(item: dict[str, Any]) -> bool:
    loc = item.get("loc")
    if isinstance(loc, (list, tuple)):
        parts = [str(part).strip().lower() for part in loc]
        if any(part in _REASONING_STRUCTURED_FIELD_NAMES for part in parts):
            return True
        if parts:
            # Explicit loc pointing at another field (e.g. ['body', 'temperature']).
            return False
    item_text = str(item).lower()
    return any(field in item_text for field in _REASONING_FIELD_MARKERS)


def _enum_clause_is_value_constraint(text: str) -> bool:
    """Whether an enumeration clause in *text* enumerates reasoning values rather than param names."""
    for match in _REASONING_ENUM_CLAUSE_RE.finditer(text):
        tail = match.group(1)
        if _EFFORT_VALUE_WORD_RE.search(tail):
            return True
        if _PARAM_ALLOWLIST_NAME_RE.search(tail):
            continue
        # No request-body param names matched; if the whole clause has no
        # parameter-unknown marker, treat unknown enum lists (e.g. numeric
        # thinking budgets) as value constraints.
        if not any(marker in text for marker in _REASONING_PARAM_UNKNOWN_MARKERS):
            return True
    return False


def _classify_reasoning_text(text: str) -> Literal["param", "value"] | None:
    """Classify a single lowercase error text/clause that already targets a reasoning field."""
    has_param_unknown = any(marker in text for marker in _REASONING_PARAM_UNKNOWN_MARKERS) or bool(
        _REASONING_PARAM_INVALID_NOUN_RE.search(text)
    )

    # Unambiguous value-level markers and explicit reasoning-field value
    # constraints win even when prefixed with "Unsupported parameter: ...".
    if (
        any(marker in text for marker in _REASONING_VALUE_EXPLICIT_MARKERS)
        or _REASONING_VALUE_CONSTRAINT_RE.search(text)
        or _REASONING_VALUE_NOT_VALID_RE.search(text)
        or _enum_clause_is_value_constraint(text)
    ):
        return "value"

    if has_param_unknown:
        if _REASONING_VALUE_IN_UNSUPPORTED_RE.search(text):
            return "value"
        return "param"

    if any(marker in text for marker in ("not supported", "unsupported", "does not support")):
        if _REASONING_VALUE_IN_UNSUPPORTED_RE.search(text):
            return "value"
        return "param"

    return None


def classify_reasoning_param_error(exc: Exception) -> Literal["param", "value"] | None:
    """Classify an HTTP 400/422 reasoning-parameter rejection.

    Returns:
      - ``"param"`` when the upstream explicitly rejected the reasoning
        parameter itself (safe to cache disablement for this endpoint/model).
      - ``"value"`` when the upstream rejected a specific effort/mode value
        (safe for a one-off retry without reasoning params, must NOT disable
        other valid levels such as ``"low"`` on subsequent requests).
      - ``None`` for auth, quota, transport, or unrelated validation errors.
    """
    status = getattr(exc, "status_code", None)
    if status is None:
        response = getattr(exc, "response", None)
        status = getattr(response, "status_code", None)
    if status is not None and status not in {400, 422}:
        return None

    text = error_text(exc)
    if not any(field in text for field in _REASONING_FIELD_MARKERS):
        return None

    # Tools + reasoning_effort incompatibility is conditional on tools being
    # present, not a blanket rejection of reasoning_effort on the endpoint.
    if is_reasoning_effort_tools_incompatible(exc):
        return "value"

    # Structured 422 payloads (e.g. Pydantic/FastAPI detail lists) may report
    # multiple fields at once — scope classification strictly to the item(s)
    # targeting a reasoning field so an unrelated ``literal_error`` on e.g.
    # ``temperature`` never flips ``extra_forbidden`` on ``reasoning_effort``
    # from ``"param"`` to ``"value"``.
    structured_items = _extract_structured_validation_items(exc, text)
    if structured_items is not None:
        reasoning_items = [it for it in structured_items if _item_targets_reasoning_field(it)]
        if not reasoning_items:
            return None
        saw_param = False
        for item in reasoning_items:
            item_type = str(item.get("type") or "").strip().lower()
            item_msg = str(item.get("msg") or "").strip().lower()
            if item_type == "extra_forbidden" or "extra inputs are not permitted" in item_msg:
                saw_param = True
                continue
            if item_type in {"literal_error", "enum", "invalid_enum_value", "value_error"}:
                return "value"
            item_kind = _classify_reasoning_text(f"{item_type} {item_msg}".strip())
            if item_kind == "value":
                return "value"
            if item_kind == "param":
                saw_param = True
        return "param" if saw_param else None

    return _classify_reasoning_text(text)


def is_reasoning_param_error(exc: Exception) -> bool:
    """Whether a provider rejected a reasoning parameter or its value (HTTP 400/422)."""
    return classify_reasoning_param_error(exc) is not None


def is_reasoning_param_unsupported(exc: Exception) -> bool:
    """Whether a provider rejected the reasoning/thinking parameter itself (HTTP 400/422).

    Returns ``False`` for value-specific rejections (e.g. ``invalid value`` for
    ``reasoning_effort``) so callers can still do a one-off retry without
    caching a permanent disablement across other valid effort levels.
    """
    return classify_reasoning_param_error(exc) == "param"


def is_forced_tool_choice_unsupported(exc: Exception) -> bool:
    """Whether a provider rejected *naming* the tool it must call.

    Distinct from :func:`is_tool_schema_unsupported`: the provider is happy to
    receive tools, it just will not be told which one to use. DeepSeek V4 with
    thinking enabled answers ``"Thinking mode does not support this
    tool_choice"`` — so Ask Questions, whose whole first round is a forced
    ``ask_user``, failed the turn outright. Downgrading to ``"required"``
    keeps "you must call a tool" and lets the loop's own fallback wrap the
    model's question into a local card if it still writes prose.

    A malformed choice is deliberately not matched: a shape the endpoint
    cannot deserialize is a bug on our side to fix, not a capability to
    degrade around.
    """
    text = error_text(exc)
    if "tool_choice" not in text and "tool choice" not in text:
        return False
    if "missing field" in text or "failed to deserialize" in text:
        return False
    return any(
        marker in text
        for marker in (
            "does not support",
            "not supported",
            "unsupported",
            "not allowed",
            "cannot be used",
        )
    )


def is_tool_schema_unsupported(exc: Exception) -> bool:
    """Whether a provider rejected native tool/function-calling schemas.

    Deliberately avoids matching the bare substring ``\"tool\"``. Any 400 that
    merely mentions tools — or echoes the outbound request body — used to trip
    the chat loop's silent strip-and-retry path and leave the model answering
    in prose with no tools (#708). Keep markers tied to schema/parameter
    rejections; ``logged_error_text`` already captures unknowns for follow-up.
    """
    text = error_text(exc)
    rejected_schema = any(
        marker in text
        for marker in (
            "function_declaration",
            "function declaration",
            "function_declarations",
            "tool_choice",
            "parameters.properties",
            "unsupported parameter: tools",
            "unknown parameter: tools",
            "unknown parameter 'tools'",
            'unknown parameter "tools"',
            "unexpected keyword argument 'tools'",
            "tools is not supported",
            "tools are not supported",
            "does not support tools",
            "does not support function calling",
            "function calling is not supported",
            "tool use is not supported",
            "tool calling is not supported",
        )
    )
    if rejected_schema:
        return True
    not_found = "404_not_found" in text or "404 not_found" in text
    return not_found and any(
        marker in text
        for marker in (
            "tool schema",
            "function schema",
            "function declaration",
            "function_declaration",
            "function calling",
            "tool calling",
            "tool_choice",
        )
    )


def reasoning_effort_tools_retry_mode(exc: Exception) -> Literal["omit", "none"] | None:
    """Choose the provider's compatible effort mode without removing native tools."""
    status = getattr(exc, "status_code", None)
    if status is None:
        status = getattr(getattr(exc, "response", None), "status_code", None)
    if status is not None and status not in {400, 422}:
        return None
    text = error_text(exc)
    if re.search(
        r"""function tools conflict with the default ['"]?reasoning_effort""", text
    ) and re.search(r"""set ['"]?reasoning_effort['"]? to ['"]none['"]""", text):
        return "none"
    if "reasoning_effort" in text and any(
        marker in text
        for marker in (
            "function tools with reasoning_effort are not supported",
            "tools with reasoning_effort are not supported",
            "tools with reasoning_effort is not supported",
            "reasoning_effort with tools is not supported",
            "reasoning_effort with function tools is not supported",
            "reasoning_effort cannot be used with tools",
            "reasoning_effort is not supported with tools",
        )
    ):
        return "omit"
    return None


def is_reasoning_effort_tools_incompatible(exc: Exception) -> bool:
    """Whether the provider requires changing reasoning effort to keep native tools."""
    return reasoning_effort_tools_retry_mode(exc) is not None


def without_reasoning_effort(
    kwargs: dict[str, Any], *, client: Any = None
) -> dict[str, Any] | None:
    """Suppress effort for a tool retry, including native per-turn defaults."""
    native_default = getattr(client, "_has_reasoning_default", False) is True
    has_top = "reasoning_effort" in kwargs
    extra = kwargs.get("extra_body")
    has_extra = isinstance(extra, dict) and "reasoning_effort" in extra
    if not (has_top or has_extra or native_default):
        return None
    if native_default and kwargs.get("reasoning_effort") == "" and not has_extra:
        return None
    retry_kwargs = dict(kwargs)
    if native_default:
        # Native adapters interpret omission as "inherit". Only they accept
        # the explicit Auto sentinel; raw OpenAI clients must omit the key.
        retry_kwargs["reasoning_effort"] = ""
    else:
        retry_kwargs.pop("reasoning_effort", None)
    if has_extra:
        trimmed_extra = {key: value for key, value in extra.items() if key != "reasoning_effort"}
        if trimmed_extra:
            retry_kwargs["extra_body"] = trimmed_extra
        else:
            retry_kwargs.pop("extra_body", None)
    return retry_kwargs


def apply_reasoning_effort_tools_retry(
    kwargs: dict[str, Any], mode: Literal["omit", "none"], *, client: Any = None
) -> dict[str, Any] | None:
    """Return changed request kwargs, or None when they already use the requested mode."""
    if mode == "omit":
        return without_reasoning_effort(kwargs, client=client)
    extra = kwargs.get("extra_body")
    effort = (
        extra.get("reasoning_effort", kwargs.get("reasoning_effort"))
        if isinstance(extra, dict)
        else kwargs.get("reasoning_effort")
    )
    if effort == "none":
        return None
    trimmed = without_reasoning_effort(kwargs)
    retry = trimmed if trimmed is not None else dict(kwargs)
    retry["reasoning_effort"] = "none"
    return retry


_IMAGE_INPUT_REJECT_RE = re.compile(
    r"(?:images?|vision|multimodal)\b[^\n.]{0,40}"
    r"(?:not supported|unsupported|not allowed|only supports text|invalid)"
)


def is_image_input_unsupported(exc: Exception) -> bool:
    """Whether a provider or model rejected multimodal message content.

    Only HTTP 400/422 request rejections qualify (when a status code is
    present): a 503 naming a vision model in its model id or a ``'stop'``
    parameter type error must not strip the user's images and blind-answer.
    """
    status = getattr(exc, "status_code", None)
    if status is None:
        status = getattr(getattr(exc, "response", None), "status_code", None)
    if isinstance(status, int) and status not in (400, 422):
        return False
    text = error_text(exc)
    # GLM's dotted-path validation only indicates unsupported image content
    # when the message content type explicitly permits text and nothing else.
    text_only_content = re.search(
        r"messages(?:\[\d+\])?\.content(?:\[\d+\])?\.type"
        r"[^\n]*取值范围\s*[:：]?\s*\[\s*['\"]text['\"]\s*\]",
        text,
    )
    return (
        bool(text_only_content)
        or bool(_IMAGE_INPUT_REJECT_RE.search(text))
        or any(
            marker in text
            for marker in (
                "does not support image",
                "do not support image",
                "does not support vision",
                "do not support vision",
                "image_url",
                "content must be a string",
                "content expected a string",
                "expected a string content",
                "invalid type for 'messages",
            )
        )
    )


def is_transient_transport_error(exc: Exception) -> bool:
    """Return whether retrying can recover a provider transport failure.

    Authentication, rate-limit, HTTP-status and response-shape errors are
    intentionally excluded. OpenAI-compatible clients wrap httpx/httpcore
    failures, so the complete exception chain is inspected.
    """
    if getattr(exc, "retryable", None) is False:
        return False
    for current in _exception_chain(exc):
        if isinstance(
            current,
            (
                httpx.TransportError,
                LLMProviderTransportError,
                LLMTimeoutError,
                TimeoutError,
                ConnectionError,
            ),
        ):
            return True
        error_type = type(current)
        module = error_type.__module__
        name = error_type.__name__
        if module.startswith("openai") and name in {
            "APIConnectionError",
            "APITimeoutError",
        }:
            return True
        if module.startswith("httpcore") and name in {
            "ConnectError",
            "ConnectTimeout",
            "ReadError",
            "ReadTimeout",
            "RemoteProtocolError",
            "WriteError",
            "WriteTimeout",
        }:
            return True
    return False


__all__ = [
    "apply_reasoning_effort_tools_retry",
    "classify_reasoning_param_error",
    "error_text",
    "is_image_input_unsupported",
    "is_reasoning_effort_tools_incompatible",
    "is_reasoning_param_error",
    "is_reasoning_param_unsupported",
    "is_response_format_unsupported",
    "is_stream_options_unsupported",
    "is_transient_transport_error",
    "is_forced_tool_choice_unsupported",
    "is_tool_schema_unsupported",
    "reasoning_effort_tools_retry_mode",
    "without_reasoning_effort",
]
