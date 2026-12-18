"""Short-lived Codex app-server connections. Only the CLI handles credentials."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import hashlib
import json
from pathlib import Path
import re
import tempfile
from typing import Any

from deeptutor.core.reasoning_efforts import VALID_REASONING_EFFORTS
from deeptutor.services.codex_auth.constants import CODEX_MAX_MODELS

from .process import launch_cli

# The app-server echoes the entire input (including base64 images) in
# userMessage events. Allow the default 25 MiB upload plus history and text.
_MAX_TURN_BYTES = 48 * 1024 * 1024
_RPC_OVERHEAD = 4 * 1024 * 1024

_DISABLED = (
    "shell_tool",
    "unified_exec",
    "shell_snapshot",
    "computer_use",
    "browser_use",
    # No environment does not by itself remove native image and goal tools.
    "view_image",
    "image_generation",
    "goals",
    "sleep_tool",
    "tool_suggest",
    "request_permissions_tool",
    "send_message_to_user_async",
    "default_mode_request_user_input",
    "skill_mcp_dependency_install",
    "apps",
    "plugins",
    "remote_plugin",
    "hooks",
    "memories",
    "multi_agent",
    "multi_agent_v2",
    "code_mode",
    "code_mode_host",
)
_OVERRIDES = (
    "notify=[]",
    "web_search=disabled",
    "project_doc_max_bytes=0",
    *(f"features.{name}=false" for name in _DISABLED),
)
_ARGS = ("app-server", *(arg for setting in _OVERRIDES for arg in ("-c", setting)))


class CodexError(Exception):
    """Safe to display. Never pass through server text or subprocess output."""

    def __init__(self, status: str = "unavailable"):
        self.status = status
        super().__init__(
            {
                "custom": "Select the official ChatGPT login in Codex CLI and reconnect.",
                "login_required": "Sign in again with codex login, then refresh local services.",
                "quota_exhausted": "Codex usage limit reached. Wait for a reset or select another model.",
                "workspace_unavailable": "Codex could not verify the ChatGPT workspace. Check your connection and retry.",
                "changed": "Codex account, profile or model changed. Refresh and reconnect in Settings.",
                "unsupported": "This Codex configuration cannot isolate local tools. Update the CLI or choose another provider.",
                "input": "Unsupported Codex input. Use text or inline images and check the model settings.",
                "input_size": "Codex input is too large. Send fewer or smaller images or shorten the conversation.",
                "context": "Codex context is full. Shorten the conversation or start a new chat.",
            }.get(status, "Codex CLI did not complete the request. Check the CLI and reconnect.")
        )

    @classmethod
    def from_rpc(cls, error: object) -> CodexError:
        # Prefer the protocol's classification. Diagnostic text and request
        # IDs can contain unrelated numbers that must not trigger failover.
        if isinstance(error, dict):
            info = error.get("codexErrorInfo")
            if isinstance(info, str) and info != "other":
                if info in {"usageLimitExceeded", "rateLimitExceeded", "usageLimit"}:
                    return cls("quota_exhausted")
                if info == "unauthorized":
                    return cls("login_required")
                if info == "contextWindowExceeded":
                    return cls("context")
                return cls()
            if isinstance(info, dict):
                for details in info.values():
                    if isinstance(details, dict) and details.get("httpStatusCode") is not None:
                        return cls.from_http_status(details["httpStatusCode"])
            if error.get("code") in (401, 429):
                return cls.from_http_status(error["code"])
            error = error.get("message")

        # Older app-servers and JSON-RPC errors may only supply a message.
        text = error.lower() if isinstance(error, str) else ""
        if re.search(r"context[ _]?window", text):
            return cls("context")
        if re.search(r"usage[ _]?limit|rate[ _]?limit|\bquota\b|\b429\b", text):
            return cls("quota_exhausted")
        if re.search(r"unauthorized|\b401\b|expired|not logged in|not authenticated", text):
            return cls("login_required")
        return cls()

    @classmethod
    def from_http_status(cls, status: object) -> CodexError:
        if status == 429:
            return cls("quota_exhausted")
        if status == 401:
            return cls("login_required")
        return cls()


async def _read_frame(reader: asyncio.StreamReader, limit: int) -> bytes | bytearray:
    """Read one bounded JSON line without increasing every pipe's buffer."""
    frame = bytearray()
    while True:
        try:
            tail = await reader.readuntil(b"\n")
        except asyncio.LimitOverrunError as error:
            # readuntil leaves all bytes in place. Only consume the prefix
            # known to contain no delimiter, never the following RPC.
            if len(frame) + error.consumed > limit:
                raise CodexError() from None
            frame.extend(await reader.readexactly(error.consumed))
        except asyncio.IncompleteReadError:
            raise CodexError() from None
        else:
            if len(frame) + len(tail) > limit:
                raise CodexError()
            if not frame:
                return tail
            frame.extend(tail)
            return frame


class CodexSession:
    def __init__(self, process: asyncio.subprocess.Process, cwd: str):
        self.process = process
        self.cwd = cwd
        self.sequence = 0
        self.verified = False
        self._frame_limit = _RPC_OVERHEAD
        self.info: dict[str, Any] = {}
        self.mcp: dict[str, dict[str, bool]] = {}

    async def send(self, method: str, params: dict, *, request: bool = True) -> None:
        payload: dict[str, Any] = {"method": method, "params": params}
        if request:
            self.sequence += 1
            payload["id"] = self.sequence
        writer = self.process.stdin
        assert writer
        line = (json.dumps(payload, ensure_ascii=False) + "\n").encode()
        if method == "turn/start":
            if len(line) > _MAX_TURN_BYTES:
                raise CodexError("input_size")
            self._frame_limit = len(line) + _RPC_OVERHEAD
        writer.write(line)
        await writer.drain()

    async def read(self) -> dict:
        reader = self.process.stdout
        assert reader
        message = json.loads(await _read_frame(reader, self._frame_limit))
        if not isinstance(message, dict):
            raise CodexError()
        if self.verified and message.get("method") == "account/updated":
            # This one notification completes initial routing for the same
            # authenticated owner. Treat all other updates as a login change.
            params = message.get("params") or {}
            if params.get("reason") != "workspaceRoutingReady" or params.get("authMode") not in (
                None,
                "chatgpt",
            ):
                raise CodexError("changed")
        return message

    async def call(self, method: str, **params: Any) -> dict:
        await self.send(method, params)
        while True:
            message = await self.read()
            if "method" in message:
                if "id" in message:  # never approve a server-initiated request
                    raise CodexError("unsupported")
                continue
            if message.get("id") != self.sequence:
                raise CodexError()
            error = message.get("error")
            if (
                method == "account/read"
                and isinstance(error, dict)
                and error.get("code") == -32603
                and str(error.get("message")).lower() == "workspace routing discovery failed"
            ):
                raise CodexError("workspace_unavailable")
            if error is not None or not isinstance(message.get("result"), dict):
                raise CodexError.from_rpc(error)
            return message["result"]

    async def _account(self) -> tuple[dict, str | None, str]:
        result = await self.call("account/read", refreshToken=False)
        account = result["account"]
        if account is None:
            raise CodexError(
                "custom" if result.get("requiresOpenaiAuth") is False else "login_required"
            )
        if account["type"] != "chatgpt":
            raise CodexError("custom")
        workspace = (result.get("workspaceRouting") or {}).get("chatgptAccountId")
        if not isinstance(workspace, str) or not workspace.strip():
            raise CodexError("workspace_unavailable")
        user = result.get("userId")
        return account, user if isinstance(user, str) and user.strip() else None, workspace

    async def identity(self) -> tuple[str, str, str]:
        cfg = (await self.call("config/read", includeLayers=False))["config"]
        if (
            cfg.get("model_provider") not in (None, "openai")
            or "openai" in (cfg.get("model_providers") or {})
            or cfg.get("openai_base_url")
            or cfg.get("chatgpt_base_url")
            not in (None, "https://chatgpt.com/backend-api", "https://chatgpt.com/backend-api/")
            or cfg.get("model_catalog_json")
        ):
            raise CodexError("custom")
        # CLI overrides merge nested maps. An empty mcp_servers table alone
        # does not disable configured servers. Turn each one off by name.
        self.mcp = {name: {"enabled": False} for name in cfg.get("mcp_servers") or {}}
        if (
            cfg.get("notify")
            or cfg.get("web_search") != "disabled"
            or any((cfg.get("features") or {}).get(k) is not False for k in _DISABLED)
        ):
            raise CodexError("unsupported")
        try:
            account, user, workspace = await self._account()
        except CodexError as error:
            if error.status != "workspace_unavailable":
                raise
            # A transient workspace lookup can fail even with a valid login.
            # Retry this read once within the same deadline. Never retry turns.
            await asyncio.sleep(0.5)
            account, user, workspace = await self._account()
        email = account.get("email") or ""
        if not (user or email.strip()) or not self.info.get("codexHome"):
            raise CodexError("unsupported")
        self.verified = True
        # Workspace names and email addresses can change without a change
        # of identity. Only fall back to email when the CLI omits the user ID.
        identity = [self.info["codexHome"], user, None if user else email, workspace]
        fingerprint = hashlib.sha256(json.dumps(identity).encode()).hexdigest()[:24]
        plan = account.get("planType") or ""
        masked = email[:1] + "***@" + email.split("@")[-1][:1] + "***" if "@" in email else ""
        return fingerprint, masked, plan if re.fullmatch("[a-zA-Z0-9_-]{1,32}", plan) else ""

    async def models(self, fingerprint: str) -> list[dict]:
        models: list[dict] = []
        cursor = None
        for _ in range(6):
            page = await self.call("model/list", cursor=cursor, limit=100, includeHidden=False)
            for row in page["data"]:
                slug = row["model"]
                if row.get("hidden") or not re.fullmatch(r"[a-zA-Z0-9._-]{1,100}", slug):
                    continue
                levels = [
                    e["reasoningEffort"]
                    for e in row.get("supportedReasoningEfforts", [])
                    if e["reasoningEffort"] in VALID_REASONING_EFFORTS
                ]
                model = {
                    "id": f"codex-cli/{fingerprint}/{slug}",
                    "name": slug,
                    "supported_reasoning_efforts": levels,
                    "vision": "image" in row.get("inputModalities", []),
                }
                models.insert(0 if row.get("isDefault") else len(models), model)
                if len(models) > CODEX_MAX_MODELS:
                    raise CodexError()
            cursor = page.get("nextCursor")
            if not cursor:
                return models
        raise CodexError()

    async def start_thread(self, model: str, system: str) -> str:
        result = await self.call(
            "thread/start",
            ephemeral=True,
            cwd=self.cwd,
            model=model,
            modelProvider="openai",
            sandbox="read-only",
            approvalPolicy="never",
            environments=[],
            selectedCapabilityRoots=[],
            baseInstructions=system,
            developerInstructions="Never run commands or use native tools.",
            config={"mcp_servers": self.mcp, "web_search": "disabled"},
        )
        # Some CLI versions retain the user's own global instructions even
        # with project_doc_max_bytes=0. Never accept workspace instructions.
        home = Path(self.info["codexHome"])
        allowed = {home / "AGENTS.md", home / "AGENTS.override.md"}
        thread = result["thread"]
        if (
            thread.get("environments") != []
            or thread.get("ephemeral") is not True
            or result["sandbox"]["type"] != "readOnly"
            or result["sandbox"].get("networkAccess")
            or result["approvalPolicy"] != "never"
            or result["modelProvider"] != "openai"
            or any(Path(source) not in allowed for source in result.get("instructionSources", []))
            or result["model"] != model
        ):
            raise CodexError("unsupported")
        return thread["id"]


@asynccontextmanager
async def connect(executable: str) -> AsyncIterator[CodexSession]:
    with tempfile.TemporaryDirectory(prefix="dt-codex-") as cwd:
        async with launch_cli(executable, *_ARGS, cwd=cwd) as process:
            session = CodexSession(process, cwd)
            async with asyncio.timeout(10):
                session.info = await session.call(
                    "initialize",
                    clientInfo={"name": "deeptutor", "version": "1.0.0"},
                    capabilities={"experimentalApi": True},
                )
                await session.send("initialized", {}, request=False)
            yield session


async def probe(executable: str) -> dict:
    """Read CLI metadata only. Never start a turn, refresh or change a login."""
    data: dict[str, Any] = {}
    try:
        async with connect(executable) as session:
            version = re.search(r"/(\d+\.\d+\.\d+)\b", session.info.get("userAgent", ""))
            if version:
                data["version"] = version[1]
            fingerprint, masked, plan = await session.identity()
            data.update(account=masked, plan=plan)
            models = await session.models(fingerprint)
            if not models:
                return dict(data, status="signed_in")
            try:
                async with asyncio.timeout(2):
                    limits = await session.call("account/rateLimits/read")
                if limits.get("ordinaryUsageAllowed") is False:
                    raise CodexError("quota_exhausted")
            except TimeoutError:
                pass  # quota metadata is optional, never estimate remaining usage
            except CodexError as error:
                if error.status != "unavailable":
                    raise
            return dict(data, status="ready", binding="codex_cli", models=models)
    except CodexError as error:
        return dict(data, status="unavailable" if error.status == "changed" else error.status)
    except (OSError, ValueError, KeyError, AttributeError, TypeError):
        return dict(data, status="unavailable")
