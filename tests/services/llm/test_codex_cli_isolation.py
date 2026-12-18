"""Opt-in wire check with an installed CLI, an empty home and a loopback stub."""

import asyncio
import json
import os

import pytest

from deeptutor.services.local_agents import codex
from deeptutor.services.local_agents.process import launch_cli, resolve_cli


@pytest.mark.skipif(os.getenv("DEEPTUTOR_TEST_CODEX_CLI") != "1", reason="requires Codex CLI")
@pytest.mark.asyncio
async def test_native_tools_at_the_model_boundary(tmp_path):
    """Inspect actual declarations. The stub never generates a tool call."""
    from websockets import serve
    from websockets.exceptions import ConnectionClosed

    executable = resolve_cli("codex")
    assert executable, "Install a supported Codex CLI to run this opt-in check."
    received = asyncio.Event()
    requests = []

    async def inspect_request(socket):
        try:
            async for data in socket:
                request = json.loads(data)
                if request.get("type") == "response.create":
                    requests.append(request.get("tools", []))
                    if request.get("generate") is not False:
                        received.set()
                await socket.send(
                    json.dumps(
                        {
                            "type": "error",
                            "status": 400,
                            "error": {"type": "invalid_request_error", "message": "Test complete"},
                        }
                    )
                )
        except ConnectionClosed:
            pass

    env = {
        key: value
        for key, value in os.environ.items()
        if key.upper() in {"SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP", "PATHEXT", "LANG"}
    }
    env.update(
        HOME=str(tmp_path),
        USERPROFILE=str(tmp_path),
        CODEX_HOME=str(tmp_path),
        OPENAI_API_KEY="unused-test-value",
        NO_PROXY="127.0.0.1,localhost",
        HTTP_PROXY="http://127.0.0.1:1",
        HTTPS_PROXY="http://127.0.0.1:1",
    )
    async with asyncio.timeout(30), serve(inspect_request, "127.0.0.1", 0) as stub:
        endpoint = f"http://127.0.0.1:{stub.sockets[0].getsockname()[1]}/v1"
        args = (
            *codex._ARGS,
            "-c",
            f"openai_base_url={endpoint}",
            "-c",
            "analytics.enabled=false",
            "-c",
            "cli_auth_credentials_store=file",
            "-c",
            "check_for_update_on_startup=false",
            "-c",
            "features.api_key_model_discovery=false",
        )
        async with launch_cli(executable, *args, cwd=str(tmp_path), env=env) as child:
            session = codex.CodexSession(child, str(tmp_path))
            session.info = await session.call(
                "initialize",
                clientInfo={"name": "deeptutor", "version": "1.0.0"},
                capabilities={"experimentalApi": True},
            )
            await session.send("initialized", {}, request=False)
            # The production identity check rejects custom endpoints. This test
            # exercises thread configuration in isolation, with no account read.
            cfg = (await session.call("config/read", includeLayers=False))["config"]
            assert cfg.get("openai_base_url") == endpoint
            thread = await session.start_thread("gpt-5.4", "Answer briefly.")
            await session.call(
                "turn/start",
                threadId=thread,
                environments=[],
                input=[{"type": "text", "text": "test"}],
                outputSchema={
                    "type": "object",
                    "properties": {"answer": {"type": "string"}},
                    "required": ["answer"],
                    "additionalProperties": False,
                },
            )
            await received.wait()

    # Some CLIs always declare a client-side question. DeepTutor rejects these
    # requests over RPC. Nothing with native execution may be offered.
    for tools in requests:
        for tool in tools:
            if tool["type"] == "namespace":
                assert tool["name"] == "message_user"
                functions = tool["tools"]
            else:
                functions = [tool]
            for function in functions:
                assert (function["type"], function["name"]) == ("function", "request_user_input")
