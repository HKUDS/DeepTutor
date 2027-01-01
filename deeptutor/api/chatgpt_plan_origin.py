"""Authenticate plan requests from the Desktop shell."""

import hmac
import os
from pathlib import Path
import re

from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send

_HEADER = b"x-deeptutor-desktop-session"
_SCOPE_KEY = "deeptutor.desktop_plan_authenticated"
_ready_file: Path | None = None
_session_token: bytes | None = None
_readiness_key: bytes | None = None


def configure_desktop_request_auth() -> bool:
    global _session_token, _readiness_key, _ready_file
    filename = os.environ.pop("DEEPTUTOR_CHATGPT_PLAN_READY_FILE", "")
    _ready_file = Path(filename) if filename else None
    token = os.environ.pop("DEEPTUTOR_CHATGPT_PLAN_SESSION", "")
    key = os.environ.pop("DEEPTUTOR_DESKTOP_READY_KEY", "")
    _readiness_key = key.encode("ascii") if re.fullmatch(r"[a-f0-9]{64}", key) else None
    _session_token = (
        token.encode("ascii")
        if _readiness_key and re.fullmatch(r"[A-Za-z0-9_-]{43}", token)
        else None
    )
    return _session_token is not None


def desktop_ready_proof(challenge: str) -> str | None:
    if not _session_token or not _readiness_key or not re.fullmatch(r"[a-f0-9]{64}", challenge):
        return None
    return hmac.new(_readiness_key, challenge.encode("ascii"), "sha256").hexdigest()


def is_desktop_frontend(scope: Scope) -> bool:
    return scope.get(_SCOPE_KEY) is True and (_ready_file is None or _ready_file.is_file())


class DesktopOriginMiddleware:
    def __init__(self, app: ASGIApp, origin: str) -> None:
        self.app = app
        self.origin = origin

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in {"http", "websocket"}:
            headers = Headers(scope=scope)
            origin = headers.get("origin")
            unsafe = scope["type"] == "websocket" or scope.get("method") not in {
                "GET",
                "HEAD",
                "OPTIONS",
            }
            pairs = scope["headers"]
            tokens = [value for name, value in pairs if name == _HEADER]
            scope = {
                **scope,
                _SCOPE_KEY: bool(
                    _session_token
                    and len(tokens) == 1
                    and (origin == self.origin or (origin is None and not unsafe))
                    and hmac.compare_digest(tokens[0], _session_token)
                ),
                "headers": [(name, value) for name, value in pairs if name != _HEADER],
            }
        # Only explicit reading actions may extend Plan usage beyond chat.
        # Other HTTP endpoints, including automatic hints, stay unauthorized.
        if (
            scope["type"] == "http"
            and scope.get("method") == "POST"
            and is_desktop_frontend(scope)
            and re.fullmatch(
                r"/api/reading/materials/[^/]+/extensions/"
                r"(?:translation/actions/translate_(?:en|zh)|vocabulary/actions/explain|"
                r"quiz/actions/start|guided_learning/actions/guide)",
                scope.get("path", ""),
            )
        ):
            from deeptutor.services.chatgpt_plan import active_account_id
            from deeptutor.services.chatgpt_plan_context import request_scope

            with request_scope(True, account_id=active_account_id()):
                await self.app(scope, receive, send)
            return
        await self.app(scope, receive, send)
