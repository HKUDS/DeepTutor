"""Keep a local subscription backend private, including chat and WebSockets."""

import os
import re

from starlette.requests import HTTPConnection
from starlette.responses import Response
from starlette.types import ASGIApp, Receive, Scope, Send

from deeptutor.multi_user.session_handoff import is_loopback_host


def _local_host(value: str) -> bool:
    match = re.fullmatch(r"(?:localhost|127[.]0[.]0[.]1|\[::1\])(?::([0-9]{1,5}))?", value, re.I)
    return bool(match and (match[1] is None or 0 < int(match[1]) <= 65535))


def local_request(request: HTTPConnection) -> bool:
    hosts = request.headers.getlist("host")
    frontend = request.headers.getlist("x-deeptutor-frontend-host")
    origins = request.headers.getlist("origin")
    if len(hosts) != 1 or len(frontend) > 1 or len(origins) > 1:
        return False
    if origins:
        scheme, _, host = origins[0].partition("://")
        if scheme not in ("http", "https") or not _local_host(host):
            return False
        # Other apps on localhost are different browser origins. Next's proxy
        # forwards the browser-facing Host, while direct requests omit it.
        if frontend and frontend[0] != host:
            return False
        if host != hosts[0] and host.rpartition(":")[2] != os.getenv("FRONTEND_PORT", "3782"):
            return False
    return bool(
        request.client
        and is_loopback_host(request.client.host)
        and all(_local_host(host) for host in hosts + frontend)
    )


class LocalBackendOnly:
    """An external tab must not consume an already active local model.

    Single-user deployments otherwise accept remote origins, and a provider
    can be reached through many routes and background tasks after discovery.
    """

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in {"http", "websocket"} and not local_request(HTTPConnection(scope)):
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
            else:
                await Response(status_code=403)(scope, receive, send)
            return
        await self.app(scope, receive, send)
