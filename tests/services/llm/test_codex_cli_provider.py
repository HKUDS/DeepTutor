"""Exercise the two main LLM entry points against a deterministic app-server."""

import asyncio
from contextlib import asynccontextmanager
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from deeptutor.runtime.agentic.client import (
    LLMClientConfig,
    build_openai_client,
    close_agentic_client_pool,
)
from deeptutor.services.config.model_catalog import ModelCatalogService
from deeptutor.services.config.provider_runtime import resolve_llm_runtime_config
from deeptutor.services.llm.config import LLMConfig
from deeptutor.services.llm.provider_core import codex_cli_provider as adapter
from deeptutor.services.llm.provider_factory import build_isolated_provider
from deeptutor.services.local_agents import codex
from deeptutor.services.settings.provider_edit import merge_provider_edit
from deeptutor.services.settings.registry_edit import merge_registry_edit

pytestmark = pytest.mark.asyncio
TOOLS = [{"type": "function", "function": {"name": "ask_user", "parameters": {"type": "object"}}}]
MESSAGES = [{"role": "system", "content": "Tutor"}, {"role": "user", "content": "Teach me"}]


class Server:
    def __init__(self, home):
        self.requests = []
        self.events = []
        self.responses = {
            "initialize": {"userAgent": "deeptutor/0.177.4", "codexHome": str(home)},
            "config/read": {
                "config": {
                    "web_search": "disabled",
                    "features": dict.fromkeys(codex._DISABLED, False),
                    "mcp_servers": {"foreign": {"api_key": "private"}},
                }
            },
            "account/read": {
                "account": {"type": "chatgpt", "email": "student@example.org", "planType": "plus"},
                "userId": "private-user",
                "workspaceRouting": {"chatgptAccountId": "private-id"},
            },
            "account/rateLimits/read": {"ordinaryUsageAllowed": True},
            "model/list": {
                "data": [
                    {"model": "hidden", "hidden": True},
                    {
                        "model": "example",
                        "inputModalities": ["text", "image"],
                        "supportedReasoningEfforts": [{"reasoningEffort": "low"}],
                    },
                ]
            },
            "thread/start": {
                "thread": {"environments": [], "ephemeral": True, "id": "thread"},
                "model": "example",
                "modelProvider": "openai",
                "sandbox": {"type": "readOnly"},
                "approvalPolicy": "never",
            },
            "turn/start": {"turn": {"id": "turn"}},
        }
        self.switch = False
        self.started = asyncio.Event()

    @asynccontextmanager
    async def launch(self, executable, *args, cwd):
        assert args[0] == "app-server" and Path(cwd).is_dir()
        assert "features.shell_tool=false" in args and "features.hooks=false" in args
        stream = asyncio.StreamReader()

        def write(line):
            req = json.loads(line)
            method = req["method"]
            self.requests.append((method, req["params"]))
            if method in {"initialized", "turn/interrupt"}:
                return
            if self.switch and method == "thread/start":
                stream.feed_data(b'{"method":"account/updated"}\n')
            reply = self.responses[method]
            if isinstance(reply, list):
                reply = reply.pop(0)
            frame = reply if "error" in reply else {"result": reply}
            stream.feed_data(json.dumps({"id": req["id"], **frame}).encode() + b"\n")
            if method == "turn/start":
                self.started.set()
                for event in self.events:
                    stream.feed_data(json.dumps(event).encode() + b"\n")

        try:
            yield SimpleNamespace(
                stdin=SimpleNamespace(write=write, drain=AsyncMock()), stdout=stream
            )
        finally:
            stream.feed_eof()

    def event(self, method, **kwargs):
        self.events.append(
            {"method": method, "params": {"threadId": "thread", "turnId": "turn", **kwargs}}
        )

    def answer(self, text):
        self.events.clear()
        self.event("item/started", item={"type": "agentMessage", "phase": "commentary", "id": "p"})
        self.event("item/agentMessage/delta", itemId="p", delta="Preparing")
        self.event(
            "item/completed",
            item={"type": "agentMessage", "phase": "commentary", "id": "p", "text": "Preparing"},
        )
        for chunk in (text[:13], text[13:]):
            if chunk:
                self.event("item/agentMessage/delta", itemId="m", delta=chunk)
        self.event("item/completed", item={"type": "agentMessage", "id": "m", "text": text})
        for count in (9, 11):
            self.event(
                "thread/tokenUsage/updated",
                tokenUsage={
                    "total": {
                        "inputTokens": count,
                        "outputTokens": 3,
                        "totalTokens": count + 3,
                        "cachedInputTokens": 5,
                        "reasoningOutputTokens": 1,
                    }
                },
            )
        self.event("turn/completed", turn={"status": "completed", "id": "turn"})

    async def select(self):
        return (await codex.probe("codex"))["models"][0]["id"]


@pytest.fixture
def server(tmp_path, monkeypatch):
    stub = Server(tmp_path)
    monkeypatch.setattr(codex, "launch_cli", stub.launch)
    monkeypatch.setattr(adapter, "resolve_cli", lambda name: "codex")
    monkeypatch.setattr(adapter, "local_agents_enabled", lambda: True)
    return stub


@pytest.mark.parametrize("recovers", [True, False])
async def test_workspace_discovery_retries_one_read_only_request(server, recovers):
    failure = {"error": {"code": -32603, "message": "workspace routing discovery failed"}}
    account = server.responses["account/read"]
    server.responses["account/read"] = [failure, account if recovers else failure]
    result = await codex.probe("codex")
    assert result["status"] == ("ready" if recovers else "workspace_unavailable")
    assert ("models" in result) is recovers
    assert [params for method, params in server.requests if method == "account/read"] == [
        {"refreshToken": False},
        {"refreshToken": False},
    ]
    assert "turn/start" not in dict(server.requests)


async def test_other_account_errors_are_not_retried(server):
    server.responses["account/read"] = {"error": {"code": -32603, "message": "private"}}
    result = await codex.probe("codex")
    assert result["status"] == "unavailable" and "private" not in str(result)
    assert sum(method == "account/read" for method, _ in server.requests) == 1


@pytest.mark.parametrize("routing", [None, {}, {"chatgptAccountId": " "}])
async def test_workspace_display_name_cannot_replace_a_stable_id(server, routing):
    account = server.responses["account/read"]
    account["account"]["workspaceName"] = "School"
    account["workspaceRouting"] = routing
    result = await codex.probe("codex")
    assert result["status"] == "workspace_unavailable"
    assert "binding" not in result and "models" not in result
    assert sum(method == "account/read" for method, _ in server.requests) == 2
    assert "model/list" not in dict(server.requests)


async def test_routing_ready_and_display_changes_preserve_verified_identity(server):
    model = await server.select()
    account = server.responses["account/read"]
    account["account"].update(workspaceName="Renamed", email="new@example.org")
    # The first read can return successfully before routing has finished.
    server.responses["account/read"] = [{**account, "workspaceRouting": None}, account]
    server.answer("ok")
    server.events.insert(
        0,
        {
            "method": "account/updated",
            "params": {"authMode": "chatgpt", "reason": "workspaceRoutingReady"},
        },
    )
    reply = await adapter.CodexCLIProvider(model).chat(MESSAGES)
    assert reply.content == "ok"
    assert sum(method == "turn/start" for method, _ in server.requests) == 1
    assert "turn/interrupt" not in dict(server.requests)


async def test_email_distinguishes_accounts_when_user_id_is_unavailable(server):
    account = server.responses["account/read"]
    account.pop("userId")
    first = await server.select()
    account["account"]["email"] = "another@example.org"
    assert await server.select() != first
    account["account"]["email"] = None
    assert (await codex.probe("codex"))["status"] == "unsupported"


async def test_probe_never_infers_or_leaks_identity(server):
    result = await codex.probe("codex")
    assert result["status"] == "ready" and result["plan"] == "plus"
    assert result["version"] == "0.177.4" and result["account"] == "s***@e***"
    assert len(result["models"]) == 1 and result["models"][0]["supported_reasoning_efforts"] == [
        "low"
    ]
    for private in (
        "student",
        "example.org",
        "private",
        server.responses["initialize"]["codexHome"],
    ):
        assert private not in json.dumps(result)
    assert dict(server.requests)["account/read"] == {"refreshToken": False}
    assert set(dict(server.requests)) == {
        "initialize",
        "initialized",
        "config/read",
        "account/read",
        "model/list",
        "account/rateLimits/read",
    }


@pytest.mark.parametrize(
    ("method", "response", "status"),
    [
        ("account/read", {"account": None}, "login_required"),
        ("account/read", {"account": None, "requiresOpenaiAuth": False}, "custom"),
        ("account/read", {"account": {"type": "apiKey"}}, "custom"),
        ("account/read", {"error": {"message": "401 expired private"}}, "login_required"),
        ("config/read", {"config": {"model_provider": "relay"}}, "custom"),
        ("config/read", {"config": {"chatgpt_base_url": "https://relay.invalid"}}, "custom"),
        ("config/read", {"config": {"notify": ["unsafe"]}}, "unsupported"),
        ("account/rateLimits/read", {"ordinaryUsageAllowed": False}, "quota_exhausted"),
        ("model/list", {"data": []}, "signed_in"),
        ("model/list", {"data": [], "nextCursor": "loop"}, "unavailable"),
    ],
)
async def test_probe_admission(server, method, response, status):
    server.responses[method] = response
    result = await codex.probe("codex")
    assert result["status"] == status and "binding" not in result
    assert "private" not in str(result)


@pytest.mark.parametrize(
    "feature", ["view_image", "image_generation", "goals", "browser_use", "web_search"]
)
async def test_cli_must_apply_native_tool_restrictions_before_any_turn(server, feature):
    model = await server.select()
    config = server.responses["config/read"]["config"]
    if feature == "web_search":
        config["web_search"] = "live"
    else:
        assert f"features.{feature}=false" in codex._ARGS
        config["features"][feature] = True
    server.requests.clear()
    response = await adapter.CodexCLIProvider(model).chat(MESSAGES)
    assert response.finish_reason == "error"
    assert "isolate" in response.content
    assert [method for method, _ in server.requests] == ["initialize", "initialized", "config/read"]


@pytest.mark.parametrize(
    "changed",
    [
        "user",
        "workspace",
        "home",
        "model",
        "auth_event",
        "sandbox",
        "environment",
        "instructions",
        "disabled",
    ],
)
async def test_no_prompt_sent_after_identity_or_policy_change(server, monkeypatch, changed):
    model = await server.select()
    account = server.responses["account/read"]
    thread = server.responses["thread/start"]
    match changed:
        case "user":
            account["userId"] = "new"
        case "workspace":
            account["workspaceRouting"]["chatgptAccountId"] = "new"
        case "home":
            server.responses["initialize"]["codexHome"] += "2"
        case "model":
            server.responses["model/list"]["data"] = []
        case "sandbox":
            thread["sandbox"]["networkAccess"] = True
        case "instructions":
            thread["instructionSources"] = ["other/AGENTS.md"]
        case "environment":
            thread["thread"]["environments"] = None
        case "auth_event":
            server.switch = True
        case "disabled":
            monkeypatch.setattr(adapter, "local_agents_enabled", lambda: False)
    server.requests.clear()
    response = await adapter.CodexCLIProvider(model).chat(MESSAGES)
    assert response.finish_reason == "error"
    assert "turn/start" not in dict(server.requests)
    if changed == "disabled":
        assert not server.requests


async def test_agentic_chat_tools_replay_and_usage(server):
    model = await server.select()
    client = build_openai_client(
        LLMClientConfig(binding="codex_cli", model=model, api_key="", base_url=None)
    )
    server.answer(
        json.dumps({"answer": "", "calls": [{"name": "ask_user", "arguments": '{"level":1}'}]})
    )
    try:
        stream = await client.chat.completions.create(
            model=model,
            stream=True,
            messages=MESSAGES,
            tools=TOOLS,
            tool_choice={"type": "function", "function": {"name": "ask_user"}},
            reasoning_effort="low",
        )
        chunks = [chunk async for chunk in stream]
    finally:
        await close_agentic_client_pool()
    calls = [c for chunk in chunks for c in (chunk.choices[0].delta.tool_calls or [])]
    assert len(calls) == 1 and calls[0].function.name == "ask_user"
    assert json.loads(calls[0].function.arguments) == {"level": 1}
    assert not any(c.choices[0].delta.content for c in chunks)
    requests = dict(server.requests)
    assert requests["turn/start"]["effort"] == "low"
    assert requests["turn/start"]["outputSchema"]["properties"]["calls"]["minItems"] == 1
    thread = requests["thread/start"]
    assert thread["ephemeral"] and thread["environments"] == [] and thread["sandbox"] == "read-only"
    assert thread["config"]["mcp_servers"] == {"foreign": {"enabled": False}}
    assert "Tutor" in thread["baseInstructions"] and "dynamicTools" not in thread
    history = [
        *MESSAGES,
        {
            "role": "assistant",
            "_provider_response_state": "private",
            "tool_calls": [
                {"id": calls[0].id, "function": {"name": "ask_user", "arguments": "{}"}}
            ],
        },
        {"role": "tool", "tool_call_id": calls[0].id, "content": "beginner"},
    ]
    server.answer(json.dumps({"answer": "Hello\n学生", "calls": []}))
    output = AsyncMock()
    provider = build_isolated_provider(
        LLMConfig(model=model, api_key="", binding="codex_cli", provider_name="codex_cli")
    )
    reply = await provider.chat_stream(history, TOOLS, on_content_delta=output)
    assert reply.content == "Hello\n学生" == "".join(a.args[0] for a in output.await_args_list)
    body = dict(server.requests)["turn/start"]["input"][0]["text"]
    assert "beginner" in body and calls[0].id in body and "private" not in body
    assert reply.usage["total_tokens"] == 14 and reply.usage["cache_read_input_tokens"] == 5
    assert reply.usage["reasoning_tokens"] == 1


async def test_structured_output_and_inline_images(server):
    provider = adapter.CodexCLIProvider(await server.select())
    server.answer('{"result":"ok"}')
    image = {"type": "image_url", "image_url": {"url": "data:image/png;base64,QUJD"}}
    schema = {"type": "object", "properties": {"result": {"type": "string"}}}
    response = await provider.chat(
        [{"role": "user", "content": [image]}],
        response_format={"type": "json_schema", "json_schema": {"schema": schema}},
    )
    assert response.finish_reason == "stop"
    turn = dict(server.requests)["turn/start"]
    assert turn["input"][1] == {"type": "image", "url": image["image_url"]["url"]}
    assert turn["outputSchema"] == schema
    image["image_url"]["url"] = "file:///private"
    server.requests.clear()
    response = await provider.chat([{"role": "user", "content": [image]}])
    assert response.finish_reason == "error" and "turn/start" not in dict(server.requests)


async def test_large_inline_images_are_echoed_in_one_user_message(server):
    model = await server.select()
    urls = ["data:image/png;base64," + char * (3 * 1024 * 1024) for char in "AB"]
    images = [{"type": "image_url", "image_url": {"url": url}} for url in urls]
    server.answer("ok")
    item = {
        "type": "userMessage",
        "id": "image-input",
        "content": [{"type": "image", "url": url} for url in urls],
    }
    server.events[:0] = [
        {"method": event, "params": {"threadId": "thread", "turnId": "turn", "item": item}}
        for event in ("item/started", "item/completed")
    ]
    reply = await adapter.CodexCLIProvider(model).chat([{"role": "user", "content": images}])
    assert reply.content == "ok"
    assert dict(server.requests)["turn/start"]["input"][1:] == item["content"]


async def test_oversize_turn_is_rejected_before_writing_to_the_cli(server, monkeypatch):
    monkeypatch.setattr(codex, "_MAX_TURN_BYTES", 256)
    async with codex.connect("codex") as session:
        with pytest.raises(codex.CodexError, match="smaller images"):
            await session.call("turn/start", input=[{"type": "text", "text": "字" * 100}])
    assert "turn/start" not in dict(server.requests)


async def test_frame_budget_includes_all_chunks_and_respects_line_boundaries():
    stream = asyncio.StreamReader(limit=4)
    stream.feed_data(b"12345")
    pending = asyncio.create_task(codex._read_frame(stream, 9))
    await asyncio.sleep(0)
    stream.feed_data(b"678\nnext\n")
    assert await pending == b"12345678\n"
    assert await codex._read_frame(stream, 5) == b"next\n"
    stream.feed_data(b"oversized")
    with pytest.raises(codex.CodexError):
        await codex._read_frame(stream, 8)


@pytest.mark.parametrize("scenario", ["approval", "shell", "tool", "quota", "malformed"])
async def test_errors_are_safe_and_unauthorized_tools_never_return(server, scenario):
    provider = adapter.CodexCLIProvider(await server.select())
    if scenario == "approval":
        server.events.append({"id": 8, "method": "item/commandExecution/requestApproval"})
    elif scenario == "shell":
        server.event("item/started", item={"type": "commandExecution"})
    elif scenario == "tool":
        server.answer(json.dumps({"answer": "", "calls": [{"name": "exec", "arguments": "{}"}]}))
    elif scenario == "malformed":
        server.answer("private")
    else:
        server.event("error", error={"message": "usageLimit private"})
    response = await provider.chat(MESSAGES, TOOLS)
    assert (
        response.finish_reason == "error"
        and not response.tool_calls
        and "private" not in response.content
    )
    assert "turn/interrupt" in dict(server.requests)
    if scenario == "quota":
        assert "usage limit" in response.content


async def test_cancellation_interrupts(server):
    provider = adapter.CodexCLIProvider(await server.select())
    task = asyncio.create_task(provider.chat(MESSAGES))
    await asyncio.wait_for(server.started.wait(), 2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert dict(server.requests)["turn/interrupt"] == {"threadId": "thread", "turnId": "turn"}


async def test_connect_and_disconnect_preserve_existing_provider(server, tmp_path):
    model = await server.select()
    service = ModelCatalogService(tmp_path / "catalog.json")
    catalog = service.load()
    key = {
        "id": "remote",
        "name": "Existing",
        "binding": "openai",
        "api_key": "unchanged",
        "models": [{"id": "original", "model": "remote-model"}],
    }
    before = service.save(
        merge_provider_edit(catalog, "llm", key, activate=True, active_model_id="original")
    )
    local = {
        "id": "local",
        "name": "CLI",
        "binding": "codex_cli",
        "models": [{"id": "selected", "model": model}],
    }
    active = service.save(
        merge_provider_edit(before, "llm", local, activate=True, active_model_id="selected")
    )
    config = resolve_llm_runtime_config(active, service=service)
    assert config.binding == "codex_cli" and config.model == model and not config.api_key
    edit = {
        "kind": "model",
        "service": "llm",
        "profile_id": "local",
        "model_id": "selected",
        "delete": True,
    }
    ref = {"profile_id": "local", "model_id": "selected"}
    choice = {"mode": "reference", "selection": {**ref, "reasoning_effort": "low"}}
    for task in (choice, {"overrides": {"title": choice}}):
        pinned = {**active, "services": {**active["services"], "task": task}}
        with pytest.raises(ValueError, match="background tasks"):
            merge_registry_edit(pinned, edit)
    active["services"]["llm"]["fallbacks"] = [ref]
    with pytest.raises(ValueError, match="fallback"):
        merge_registry_edit(active, edit)
    active["services"]["llm"]["fallbacks"] = []
    disconnected = service.save(merge_registry_edit(active, edit))
    assert disconnected["services"]["llm"] == before["services"]["llm"]
    assert "account/logout" not in dict(server.requests)


@pytest.mark.parametrize(
    "choice",
    [{"type": "function", "function": {}}, "invalid", {"type": "function", "name": "unknown"}],
)
async def test_invalid_tool_choice_never_broadens_tool_access(server, choice):
    provider = adapter.CodexCLIProvider(await server.select())
    reply = await provider.chat(MESSAGES, TOOLS, tool_choice=choice)
    assert reply.finish_reason == "error"
    assert "turn/start" not in dict(server.requests)


async def test_native_home_instructions_and_two_tool_requests(server):
    model = await server.select()
    server.responses["thread/start"]["instructionSources"] = [
        str(Path(server.responses["initialize"]["codexHome"]) / "AGENTS.md")
    ]
    server.answer(
        json.dumps(
            {
                "answer": "",
                "calls": [
                    {"name": "ask_user", "arguments": '{"n":1}'},
                    {"name": "ask_user", "arguments": '{"n":2}'},
                ],
            }
        )
    )
    reply = await adapter.CodexCLIProvider(model).chat(MESSAGES, TOOLS)
    assert [call.arguments["n"] for call in reply.tool_calls] == [1, 2]
    assert reply.tool_calls[0].id != reply.tool_calls[1].id


async def test_malformed_catalog_never_exposes_diagnostics(server):
    server.responses["model/list"] = {"unexpected": "private"}
    result = await codex.probe("codex")
    assert result["status"] == "unavailable" and "private" not in str(result)
