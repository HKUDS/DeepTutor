"""``tools[]`` and the system prompt stay put across the turns of one chat.

Both sit at the very start of the provider's prompt-cache key. Before this
was pinned, a single conversation rewrote them on ordinary messages:

* the first turn of an unconfigured install mounted the four setup tools and a
  ~1k-token ``## setup`` system block (``intro``), and the second turn removed
  them again;
* "把语言切换成中文" mounted them again (``intent``);
* "论文" mounted the three research tools for that one message;
* a first favorite / saved question mid-conversation added a tool, and losing
  it again removed one.

Each of those turned the whole request into a cache miss. These tests drive the
real chat pipeline's tool assembly through such a conversation and require
every turn's ``tools[]`` to equal — or only extend — the previous turn's, and
the system prompt to be byte-identical.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from deeptutor.agents.chat.agentic_pipeline import AgenticChatPipeline
from deeptutor.capabilities.setup import SETUP_TOOL_NAMES
from deeptutor.core.context import Attachment, TurnRuntimeContext, UnifiedContext
from deeptutor.core.tool_protocol import BaseTool, ToolDefinition, ToolResult
from deeptutor.tools.research_tools import SCIENTIFIC_TOOL_NAMES

SESSION = "stable-tools-session"


@pytest.fixture(autouse=True)
def _isolated_runtime(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, bool]:
    from deeptutor.services.path_service import PathService

    monkeypatch.setenv("DEEPTUTOR_HOME", str(tmp_path))
    paths = PathService(workspace_root=tmp_path / "data")
    monkeypatch.setattr(PathService, "_instance", paths)
    paths.ensure_all_directories()
    monkeypatch.setattr(
        "deeptutor.agents.loop.pipeline.get_llm_config",
        lambda: SimpleNamespace(
            binding="openai",
            model="gpt-test",
            api_key="k",
            base_url="u",
            api_version=None,
            extra_headers={},
            reasoning_effort=None,
        ),
    )
    # The user's data, switchable mid-conversation.
    data = {"notebooks": False, "question_bank": False}
    monkeypatch.setattr(
        "deeptutor.agents.loop.pipeline.user_has_notebooks", lambda: data["notebooks"]
    )
    monkeypatch.setattr(
        "deeptutor.agents.loop.pipeline.user_has_question_bank", lambda: data["question_bank"]
    )
    return data


class _Conversation:
    """Runs consecutive turns of one session the way ``run()`` assembles them."""

    def __init__(self, *, language: str = "zh") -> None:
        self.language = language
        self.history: list[dict[str, Any]] = []
        self.previous: dict[str, Any] | None = None

    async def turn(self, message: str, **context_kwargs: Any) -> dict[str, Any]:
        pipeline = AgenticChatPipeline(language=self.language)
        context = UnifiedContext(
            session_id=SESSION,
            user_message=message,
            language=self.language,
            conversation_history=list(self.history),
            runtime=TurnRuntimeContext(previous_model_turn=self.previous),
            **context_kwargs,
        )
        await pipeline._prepare_deferred_tools(context)
        pipeline._exec_enabled = False
        enabled = pipeline._compose_enabled_tools(context)
        schemas = pipeline._turn_tool_schemas(enabled, context)
        system = pipeline._build_system_prompt(enabled, context)
        note = pipeline._capability_pre_loop_seed(context)
        self.previous = {"tools": json.loads(json.dumps(schemas)), "system": system}
        self.history += [
            {"role": "user", "content": message},
            {"role": "assistant", "content": "ok"},
        ]
        return {
            "pipeline": pipeline,
            "tools": schemas,
            "names": [item["function"]["name"] for item in schemas],
            "system": system,
            "note": note,
            "manifest": pipeline._deferred_tools_manifest(),
            "tool_manifest": pipeline._tool_manifest(enabled),
        }


def _only_extends(before: list[dict[str, Any]], after: list[dict[str, Any]]) -> bool:
    return json.dumps(after[: len(before)]) == json.dumps(before)


@pytest.mark.asyncio
async def test_one_conversation_keeps_tools_and_system_stable(
    _isolated_runtime: dict[str, bool],
) -> None:
    chat = _Conversation()

    # Turn 1: a fresh install's first conversation — the setup intro fires.
    first = await chat.turn("什么是导数？")
    assert not set(SETUP_TOOL_NAMES) & set(first["names"])
    assert not set(SCIENTIFIC_TOOL_NAMES) & set(first["names"])
    assert "load_tools" in first["names"]
    assert "## setup" not in first["system"]
    # The product behaviour survives: the model hears about the blocking gap.
    assert "这是用户的第一次对话" in first["note"]
    assert "这个实例目前缺少的配置" in first["note"]
    # Every deferred tool is listed in the catalog from the first turn on.
    for name in (*SETUP_TOOL_NAMES, *SCIENTIFIC_TOOL_NAMES):
        assert name in first["manifest"]

    # Turn 2: the research regex only earns a hint.
    paper = await chat.turn("请帮我找一篇关于导数教学的论文")
    assert paper["tools"] == first["tools"]
    assert paper["system"] == first["system"]
    assert paper["manifest"] == first["manifest"]
    assert "load_tools" in paper["note"] and "preprint" in paper["note"]

    # Turn 3: a configuration request only earns a note.
    switch = await chat.turn("把语言切换成中文")
    assert switch["tools"] == first["tools"]
    assert switch["system"] == first["system"]
    assert "load_tools" in switch["note"] and "apply_setting" in switch["note"]
    assert "第一次对话" not in switch["note"], "the intro is offered once"

    # Turn 4: the user's first favorite and saved question appear.
    _isolated_runtime.update(notebooks=True, question_bank=True)
    data = await chat.turn("那二阶导数呢？")
    assert _only_extends(switch["tools"], data["tools"])
    assert {"list_favorites", "save_favorite", "question_bank"} <= set(data["names"])
    assert data["system"] == first["system"]
    assert not data["note"]

    # Turn 5: the data is gone again — the tools stay for this conversation.
    _isolated_runtime.update(notebooks=False, question_bank=False)
    after = await chat.turn("谢谢，再举个例子")
    assert after["tools"] == data["tools"]
    assert after["system"] == first["system"]


@pytest.mark.asyncio
async def test_skill_install_mounts_with_an_attached_package_and_then_stays(
    _isolated_runtime: dict[str, bool],
) -> None:
    conversation = _Conversation()
    plain = await conversation.turn("你好")
    assert "propose_skill_install" not in plain["names"]

    attached = await conversation.turn(
        "装上这个", attachments=[Attachment(type="file", filename="my-skill.zip", id="a1")]
    )
    assert "propose_skill_install" in attached["names"]

    later = await conversation.turn("换个名字再装")
    assert later["tools"] == attached["tools"]


@pytest.mark.asyncio
async def test_a_learning_account_is_not_offered_skill_installs(
    _isolated_runtime: dict[str, bool], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("deeptutor.multi_user.learning_access.current_learning_policy", lambda: {})
    turn = await _Conversation().turn(
        "装上这个", attachments=[Attachment(type="file", filename="my-skill.zip", id="a1")]
    )
    assert "propose_skill_install" not in turn["names"]


@pytest.mark.asyncio
async def test_loading_a_tool_leaves_tools_unchanged_and_call_tool_reaches_it(
    _isolated_runtime: dict[str, bool],
) -> None:
    """``load_tools`` used to append the schema to ``tools[]`` mid-turn.

    ``tools[]`` comes first in the provider's cache key, so the very next
    request re-processed the system prompt and the whole history. The schema
    now arrives in the ``load_tools`` result and ``call_tool`` reaches it.
    """
    from deeptutor.tools.builtin import LoadToolsTool

    chat = _Conversation(language="en")
    first = await chat.turn("find me an arxiv paper on teaching derivatives")
    assert "call_tool" in first["names"]
    before = json.dumps(first["tools"])
    loader = first["pipeline"]._deferred_loader
    result = await LoadToolsTool().execute(names=["preprint", "inspect_setup"], _tool_loader=loader)
    assert json.dumps(first["tools"]) == before, "loading must not touch tools[]"
    assert result.metadata["loaded"] == ["preprint", "inspect_setup"]
    assert "call_tool" in result.content
    definitions = [
        json.loads(line) for line in result.content.splitlines() if line.startswith('{"name"')
    ]
    assert [item["name"] for item in definitions] == ["preprint", "inspect_setup"]
    assert all("parameters" in item for item in definitions)
    # The setup protocol still travels with the setup tools.
    assert len(result.metadata["guides"]) == 1
    assert result.metadata["guides"][0] in result.content

    calls, renamed = first["pipeline"]._resolve_proxied_tool_calls(
        [
            {
                "id": "c1",
                "name": "call_tool",
                "arguments": json.dumps({"name": "preprint", "arguments": {"query": "x"}}),
            },
            # Not loaded: left for ``CallToolTool`` to refuse.
            {
                "id": "c2",
                "name": "call_tool",
                "arguments": json.dumps({"name": "apply_setting", "arguments": {}}),
            },
            {"id": "c3", "name": "web_fetch", "arguments": "{}"},
        ]
    )
    assert [call["name"] for call in calls] == ["preprint", "call_tool", "web_fetch"]
    assert json.loads(calls[0]["arguments"]) == {"query": "x"}
    assert renamed == {"c1"}

    # Later turns keep the same tools[] and still reach the loaded tools.
    second = await chat.turn("thanks")
    assert json.dumps(second["tools"]) == before
    assert second["pipeline"]._deferred_loader.callable_through_proxy("preprint")
    again = second["pipeline"]._deferred_loader.load(["preprint"])
    assert again["already_loaded"] == ["preprint"]
    # A model that lost the definition to compaction can read it again.
    assert [item["name"] for item in again["schemas"]] == ["preprint"]
    third = await chat.turn("and once more")
    assert json.dumps(third["tools"]) == before
    assert third["system"] == first["system"]


@pytest.mark.asyncio
async def test_tools_reached_through_call_tool_stay_out_of_the_text_tool_list(
    _isolated_runtime: dict[str, bool],
) -> None:
    """The text tool list (sent as a runtime snapshot when native schemas are
    not trusted) used to list proxied tools beside the real ones: that invited
    a direct call to a tool missing from ``tools[]``, and every load grew the
    list, so another full copy of it was appended to the history."""
    from deeptutor.tools.builtin import LoadToolsTool

    chat = _Conversation(language="en")
    first = await chat.turn("find me an arxiv paper on teaching derivatives")
    await LoadToolsTool().execute(
        names=["research_lit"], _tool_loader=first["pipeline"]._deferred_loader
    )
    second = await chat.turn("thanks")
    assert "research_lit" not in second["tool_manifest"]
    assert second["tool_manifest"] == first["tool_manifest"]
    # The catalog still names it, so a model that lost the definition to
    # compaction or snipping knows to call ``load_tools`` again.
    assert "research_lit" in second["manifest"]


@pytest.mark.asyncio
async def test_runtime_loads_still_land_in_tools(_isolated_runtime: dict[str, bool]) -> None:
    """A runtime-driven ``native`` load (mastery entering outline) mounts the
    schemas: the next turn would mount those tools eagerly anyway."""
    chat = _Conversation(language="en")
    first = await chat.turn("hello")
    loader = first["pipeline"]._deferred_loader
    loader.load(["preprint"])  # proxied first
    outcome = loader.load(["preprint", "research_lit"], native=True)
    assert outcome["schemas"] == []
    names = [item["function"]["name"] for item in first["tools"]]
    assert names[-2:] == ["preprint", "research_lit"]
    chat.previous["tools"] = json.loads(json.dumps(first["tools"]))

    second = await chat.turn("thanks")
    assert second["tools"] == first["tools"]


@pytest.mark.asyncio
async def test_typescript_engine_keeps_loading_into_tools(
    _isolated_runtime: dict[str, bool], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DEEPTUTOR_CHAT_ENGINE", "typescript-native")
    chat = _Conversation(language="en")
    first = await chat.turn("hello")
    assert "call_tool" not in first["names"]
    outcome = first["pipeline"]._deferred_loader.load(["preprint"])
    assert outcome["loaded"] == ["preprint"] and outcome["schemas"] == []
    assert first["tools"][-1]["function"]["name"] == "preprint"


def test_recording_the_loaded_set_keeps_the_proxied_subset(
    _isolated_runtime: dict[str, bool],
) -> None:
    from deeptutor.services.mcp import load_proxied_tools, record_loaded_tools

    record_loaded_tools(SESSION, {"a", "b"}, proxied={"a"})
    # Writers that only know the loaded set (an eagerly opened mode) keep it.
    record_loaded_tools(SESSION, {"a", "b", "c"})
    assert load_proxied_tools(SESSION) == {"a"}
    record_loaded_tools(SESSION, {"b"})
    assert load_proxied_tools(SESSION) == set()


class _FakeDeferredTool(BaseTool):
    """A minimal deferred tool; ``server`` makes it a provider (MCP) tool."""

    deferred = True

    def __init__(self, name: str, *, server: str = "") -> None:
        self._name = name
        if server:
            self.server_name = server

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name=self._name,
            description=f"desc for {self._name}",
            raw_parameters={"type": "object", "properties": {}},
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        return ToolResult(content="ok")


def _proxy_loader(*, proxy: bool = True):
    """A loader with one natively loaded MCP tool and one proxied capability tool."""
    from deeptutor.runtime.registry.deferred_tools import DeferredToolLoader
    from deeptutor.runtime.registry.tool_registry import ToolRegistry

    registry = ToolRegistry()
    for tool in (
        _FakeDeferredTool("mcp_gh_search", server="gh"),
        _FakeDeferredTool("cap_lookup"),
        _FakeDeferredTool("cap_unloaded"),
    ):
        registry.register(tool)
    loader = DeferredToolLoader(
        registry=registry,
        session_id=SESSION,
        loaded=set(),
        capability_names={"cap_lookup", "cap_unloaded"},
        proxied=set(),
    )
    live: list[dict[str, Any]] = [
        {"type": "function", "function": {"name": "web_fetch", "parameters": {}}},
        {"type": "function", "function": {"name": "call_tool", "parameters": {}}},
    ]
    loader.bind_live_schemas(live)
    loader.proxy = True
    loader.load(["mcp_gh_search", "cap_lookup"])
    assert [item["function"]["name"] for item in live][-1] == "mcp_gh_search"
    loader.proxy = proxy
    return loader


def _call(call_id: str, name: Any, arguments: Any = None, *, raw: Any = None) -> dict[str, Any]:
    if raw is None:
        body: dict[str, Any] = {"name": name}
        if arguments is not None:
            body["arguments"] = arguments
        raw = json.dumps(body)
    return {"id": call_id, "name": "call_tool", "arguments": raw}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("call", "reason", "says"),
    [
        (_call("c", "cap_unloaded"), "not_loaded", "is not loaded yet"),
        (_call("c", "no_such_tool"), "unknown", "not a tool available"),
        (_call("c", "call_tool", {}), "self", "cannot call itself"),
        (_call("c", ""), "missing_name", "needs `name`"),
        # Already in ``tools[]``: an MCP tool loads natively, and a built-in.
        (_call("c", "mcp_gh_search", {}), "in_tool_list", "Call it directly"),
        (_call("c", "web_fetch", {}), "in_tool_list", "Call it directly"),
        # Arguments that are not an object, or a string that is not one.
        (_call("c", "cap_lookup", ["q"]), "bad_arguments", "must be a JSON object"),
        (_call("c", "cap_lookup", "not json"), "bad_arguments", "must be a JSON object"),
        (_call("c", "cap_lookup", '["q"]'), "bad_arguments", "must be a JSON object"),
        (_call("c", None, raw="{not json"), "missing_name", "needs `name`"),
    ],
)
async def test_call_tool_says_why_it_cannot_forward_a_call(
    _isolated_runtime: dict[str, bool], call: dict[str, Any], reason: str, says: str
) -> None:
    """Every refusal used to read "load it first" — wrong, and a loop, for a
    tool that is already in ``tools[]`` or for malformed arguments."""
    from deeptutor.tools.builtin import CallToolTool

    pipeline = AgenticChatPipeline(language="en")
    pipeline._deferred_loader = _proxy_loader()
    calls, renamed = pipeline._resolve_proxied_tool_calls([call])
    assert calls == [call] and renamed == set(), "a refused call is left as the model sent it"

    raw = json.loads(call["arguments"]) if call["arguments"].startswith('{"') else {}
    result = await CallToolTool().execute(**raw, _tool_loader=pipeline._deferred_loader)
    assert not result.success
    assert result.metadata["refusal"] == reason
    assert says in result.content


@pytest.mark.asyncio
async def test_call_tool_forwards_an_arguments_string_holding_an_object(
    _isolated_runtime: dict[str, bool],
) -> None:
    """Some models double-encode nested objects; a string that is valid JSON for
    an object is accepted rather than refused."""
    pipeline = AgenticChatPipeline(language="en")
    pipeline._deferred_loader = _proxy_loader()
    calls, renamed = pipeline._resolve_proxied_tool_calls(
        [
            _call("c1", "cap_lookup", json.dumps({"q": "x"})),
            _call("c2", "cap_lookup"),  # No arguments at all: an empty object.
            # No id: still forwarded, but not marked for renaming — an empty
            # id would rename every id-less tool message.
            {**_call("", "cap_lookup", {}), "id": None},
        ]
    )
    assert [call["name"] for call in calls] == ["cap_lookup"] * 3
    assert json.loads(calls[0]["arguments"]) == {"q": "x"}
    assert json.loads(calls[1]["arguments"]) == {}
    assert renamed == {"c1", "c2"}


@pytest.mark.asyncio
async def test_call_tool_does_not_forward_when_the_turn_does_not_proxy(
    _isolated_runtime: dict[str, bool],
) -> None:
    from deeptutor.tools.builtin import CallToolTool

    pipeline = AgenticChatPipeline(language="en")
    pipeline._deferred_loader = _proxy_loader(proxy=False)
    call = _call("c", "cap_lookup", {})
    assert pipeline._resolve_proxied_tool_calls([call]) == ([call], set())
    result = await CallToolTool().execute(
        name="cap_lookup", arguments={}, _tool_loader=pipeline._deferred_loader
    )
    assert result.metadata["refusal"] == "proxy_off"
    assert "Call `cap_lookup` directly" in result.content


@pytest.mark.asyncio
async def test_call_tool_is_not_mounted_without_anything_to_reach(
    _isolated_runtime: dict[str, bool],
) -> None:
    """A loader serving provider tools alone (no built-in/capability tools to
    proxy) keeps ``load_tools`` but has no use for ``call_tool``."""
    from deeptutor.runtime.registry.deferred_tools import DeferredToolLoader

    pipeline = AgenticChatPipeline(language="en")
    context = UnifiedContext(session_id=SESSION, user_message="hi", language="en")
    await pipeline._prepare_deferred_tools(context)
    pipeline._exec_enabled = False
    assert "call_tool" in pipeline._compose_enabled_tools(context)
    pipeline._deferred_loader = DeferredToolLoader(
        registry=pipeline.registry, session_id=SESSION, loaded=set(), proxied=set()
    )
    names = pipeline._compose_enabled_tools(context)
    assert "load_tools" in names
    assert "call_tool" not in names


@pytest.mark.asyncio
async def test_opening_setup_mode_makes_proxied_setup_tools_native(
    _isolated_runtime: dict[str, bool],
) -> None:
    """Setup tools first loaded through ``load_tools`` are proxied. Opening setup
    mode used to leave them that way: not in ``tools[]``, no rules (they were
    already "loaded"), and a note that never mentioned ``call_tool``."""
    from deeptutor.tools.builtin import LoadToolsTool

    chat = _Conversation(language="en")
    first = await chat.turn("hello")
    await LoadToolsTool().execute(
        names=list(SETUP_TOOL_NAMES), _tool_loader=first["pipeline"]._deferred_loader
    )
    assert not set(SETUP_TOOL_NAMES) & set(first["names"])

    opened = await chat.turn("show me my settings", active_capability="setup")
    assert set(SETUP_TOOL_NAMES) <= set(opened["names"])
    assert _only_extends(first["tools"], opened["tools"])
    assert not opened["pipeline"]._deferred_loader.callable_through_proxy("apply_setting")
    assert _CONFIRM_RULE in opened["note"]
    assert opened["note"].count(_CONFIRM_RULE) == 1

    left = await chat.turn("back to calculus")
    assert left["tools"] == opened["tools"]


@pytest.mark.asyncio
async def test_a_setup_turn_says_how_to_reach_proxied_setup_tools(
    _isolated_runtime: dict[str, bool],
) -> None:
    from deeptutor.tools.builtin import LoadToolsTool

    chat = _Conversation(language="en")
    first = await chat.turn("hello")
    await LoadToolsTool().execute(
        names=list(SETUP_TOOL_NAMES), _tool_loader=first["pipeline"]._deferred_loader
    )
    intent = await chat.turn("switch the chat model to gpt-4o")
    assert not set(SETUP_TOOL_NAMES) & set(intent["names"])
    assert _CONFIRM_RULE in intent["note"]
    assert "call_tool" in intent["note"]


@pytest.mark.asyncio
async def test_opening_setup_mode_loads_the_tools_once_and_never_touches_system(
    _isolated_runtime: dict[str, bool],
) -> None:
    chat = _Conversation(language="en")
    plain = await chat.turn("hello")
    opened = await chat.turn("show me my settings", active_capability="setup")
    assert _only_extends(plain["tools"], opened["tools"])
    assert set(SETUP_TOOL_NAMES) <= set(opened["names"])
    assert opened["system"] == plain["system"]
    # The rules arrive once, with the tools.
    assert "inspect_setup" in opened["note"] and "setup mode" in opened["note"]

    again = await chat.turn("and the language?", active_capability="setup")
    assert again["tools"] == opened["tools"]
    assert again["system"] == plain["system"]

    left = await chat.turn("back to calculus")
    assert left["tools"] == opened["tools"]
    assert left["system"] == plain["system"]
    assert not left["note"]


@pytest.mark.asyncio
async def test_unchanged_toggles_give_byte_identical_tools(
    _isolated_runtime: dict[str, bool],
) -> None:
    chat = _Conversation()
    first = await chat.turn("hi", enabled_tools=["web_search", "reason"])
    second = await chat.turn("论文", enabled_tools=["web_search", "reason"])
    assert json.dumps(second["tools"]) == json.dumps(first["tools"])
    # Turning a tool off is the user's call: its schema leaves (one miss).
    third = await chat.turn("hi", enabled_tools=["web_search"])
    assert "reason" not in third["names"]
    fourth = await chat.turn("hi again", enabled_tools=["web_search"])
    assert json.dumps(fourth["tools"]) == json.dumps(third["tools"])


@pytest.mark.asyncio
async def test_a_call_tool_round_runs_the_named_tool_and_keeps_the_models_call(
    _isolated_runtime: dict[str, bool],
) -> None:
    from deeptutor.agents.loop.loop_host import AgentLoopHost

    chat = _Conversation(language="en")
    turn = await chat.turn("hello")
    pipeline = turn["pipeline"]
    pipeline._deferred_loader.load(["preprint"])
    dispatched: list[dict[str, Any]] = []

    async def fake_dispatch(*, tool_calls, **_kwargs):
        dispatched.extend(tool_calls)
        return SimpleNamespace(
            sources=[],
            tool_messages=[
                {"role": "tool", "tool_call_id": call["id"], "name": call["name"], "content": "ok"}
                for call in tool_calls
            ],
            model_messages=[],
            pause=None,
        )

    async def no_op(*_args, **_kwargs):
        return None

    pipeline._dispatch_tool_calls = fake_dispatch
    model_call = {
        "id": "c1",
        "name": "call_tool",
        "arguments": json.dumps({"name": "preprint", "arguments": {"query": "x"}}),
    }
    host = AgentLoopHost.__new__(AgentLoopHost)
    host.pipeline = pipeline
    host.context = UnifiedContext(session_id=SESSION, user_message="hello", language="en")
    host.stream = None
    host.messages = []
    host.state = SimpleNamespace(tool_steps=0, sources=[])
    host.loop = SimpleNamespace(
        _clean=lambda text: text,
        _discard_deferred_output=no_op,
        _release_deferred_output=no_op,
        stage="exploring",
        _transient_model_messages=[],
    )
    host.result = SimpleNamespace(
        text="",
        tool_calls=[model_call],
        reasoning_content="",
        reasoning_declared=False,
        thinking_blocks=None,
        finish_reason="tool_calls",
        response_output_items=None,
    )
    await host.dispatch_tools()

    assert [call["name"] for call in dispatched] == ["preprint"]
    assert json.loads(dispatched[0]["arguments"]) == {"query": "x"}
    assistant, tool_message = host.messages
    # The replayed history is what the model emitted, byte for byte.
    assert assistant["tool_calls"][0]["function"]["name"] == "call_tool"
    assert assistant["tool_calls"][0]["function"]["arguments"] == model_call["arguments"]
    assert tool_message["tool_call_id"] == "c1" and tool_message["name"] == "call_tool"


@pytest.mark.asyncio
async def test_a_turn_without_the_research_module_never_imports_it(
    _isolated_runtime: dict[str, bool], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A minimal install has no ``deeptutor.tools.research_tools``.

    The setup tools alone are deferred there, and building the turn's notes for
    them must not reach for the research module.
    """
    import sys

    from deeptutor.modules import catalog

    real_enabled = catalog.module_enabled

    def enabled(name: str, *args: Any, **kwargs: Any) -> bool:
        return name != "research" and real_enabled(name, *args, **kwargs)

    monkeypatch.setattr(catalog, "module_enabled", enabled)
    # ``None`` in sys.modules makes any import of the module raise ImportError.
    monkeypatch.setitem(sys.modules, "deeptutor.tools.research_tools", None)

    chat = _Conversation()
    first = await chat.turn("请帮我找一篇关于导数教学的论文")
    assert "load_tools" in first["names"]
    assert not set(SCIENTIFIC_TOOL_NAMES) & set(first["names"])
    # The setup tools are still offered on demand, the research hint is not.
    assert "inspect_setup" in first["manifest"]
    assert "preprint" not in first["note"]


_CONFIRM_RULE = "Use `ask_user` to confirm any change before `apply_setting`"


@pytest.mark.asyncio
async def test_loaded_setup_tools_get_their_rules_again_on_a_setup_turn(
    _isolated_runtime: dict[str, bool],
) -> None:
    """The ``load_tools`` result can be trimmed from history; the rules must not go with it."""
    chat = _Conversation(language="en")
    first = await chat.turn("hello")
    first["pipeline"]._deferred_loader.load(list(SETUP_TOOL_NAMES))
    chat.previous["tools"] = json.loads(json.dumps(first["tools"]))
    # Only the tools survive in ``tools[]``; the result that carried the rules
    # is gone from what the model sees next.
    chat.history = []

    intent = await chat.turn("switch the chat model to gpt-4o")
    assert _CONFIRM_RULE in intent["note"]
    assert "already loaded" in intent["note"]

    opened = await chat.turn("show me my settings", active_capability="setup")
    assert _CONFIRM_RULE in opened["note"]
    assert opened["note"].count(_CONFIRM_RULE) == 1
    again = await chat.turn("and the theme?", active_capability="setup")
    assert _CONFIRM_RULE in again["note"]

    # An ordinary turn stays quiet even though the tools are loaded. (Opening
    # the mode made the proxied setup tools native — see
    # test_opening_setup_mode_makes_proxied_setup_tools_native.)
    plain = await chat.turn("back to calculus")
    assert not plain["note"]
    assert plain["tools"] == again["tools"]


@pytest.mark.asyncio
async def test_a_partner_turn_does_not_offer_the_setup_tools(
    _isolated_runtime: dict[str, bool],
) -> None:
    """Every setup write is refused on a partner turn; listing the tools only invites a failure."""
    chat = _Conversation(language="en")
    turn = await chat.turn("switch the chat model to gpt-4o", metadata={"source": "partner"})
    for name in SETUP_TOOL_NAMES:
        assert name not in turn["manifest"]
        assert name not in turn["names"]
    assert "load_tools" not in turn["note"]
    assert "inspect_setup" not in turn["note"]

    # A non-partner (even non-admin) turn keeps them: personal preferences are
    # still the user's to change.
    owner = _Conversation(language="en")
    plain = await owner.turn("switch the chat model to gpt-4o")
    assert "inspect_setup" in plain["manifest"]


_KB_TOOLS = ("rag", "kb_files", "knowledge_frontier")


@pytest.fixture
def _plain_kbs(monkeypatch: pytest.MonkeyPatch) -> None:
    """Attached KBs are ordinary RAG KBs (no PageIndex SDK lookup)."""
    import deeptutor.services.rag.pipelines.pageindex as pageindex

    monkeypatch.setattr(pageindex, "is_pageindex_kb", lambda _kb: False)


@pytest.mark.asyncio
async def test_detaching_the_knowledge_base_keeps_the_kb_tools_mounted(_plain_kbs: None) -> None:
    conversation = _Conversation(language="en")
    first = await conversation.turn("What does chapter 2 say?", knowledge_bases=["my-kb"])
    second = await conversation.turn("Thanks. And in general?")
    third = await conversation.turn("Look at chapter 3 again", knowledge_bases=["my-kb"])

    assert set(_KB_TOOLS) <= set(first["names"])
    assert set(_KB_TOOLS) <= set(second["names"])
    assert _only_extends(first["tools"], second["tools"])
    assert json.dumps(third["tools"]) == json.dumps(second["tools"])


@pytest.mark.asyncio
async def test_a_kb_tool_kept_only_for_the_cache_refuses_every_knowledge_base(
    _plain_kbs: None,
) -> None:
    from deeptutor.tools.builtin import RAGTool

    conversation = _Conversation(language="en")
    await conversation.turn("What does chapter 2 say?", knowledge_bases=["my-kb"])
    detached = await conversation.turn("Thanks. And in general?")
    reattached = await conversation.turn("Back to chapter 2", knowledge_bases=["my-kb"])

    def rag_kwargs(turn: dict[str, Any], **context_kwargs: Any) -> dict[str, Any]:
        context = UnifiedContext(session_id=SESSION, user_message="q", **context_kwargs)
        return turn["pipeline"]._augment_tool_kwargs(
            "rag", {"query": "q", "kb_name": "my-kb"}, context
        )

    kwargs = rag_kwargs(detached)
    assert kwargs["_attached_kb_names"] == []
    with pytest.raises(ValueError, match="not attached"):
        await RAGTool().execute(**kwargs)
    assert "_attached_kb_names" not in rag_kwargs(reattached, knowledge_bases=["my-kb"])


@pytest.mark.asyncio
async def test_a_conversation_without_a_knowledge_base_never_mounts_the_kb_tools() -> None:
    conversation = _Conversation(language="en")
    for message in ("hello", "explain recursion"):
        turn = await conversation.turn(message)
        assert not set(_KB_TOOLS) & set(turn["names"])


@pytest.mark.asyncio
async def test_a_book_page_reference_keeps_propose_book_edit_for_the_session() -> None:
    from deeptutor.modules.catalog import module_enabled

    if not module_enabled("books"):
        pytest.skip("books module not installed")
    conversation = _Conversation(language="en")
    book = {"book_references": [{"book_id": "b1", "page_ids": ["p1"]}]}
    first = await conversation.turn("Improve this page", metadata=book)
    second = await conversation.turn("Now explain the idea")

    assert "propose_book_edit" in first["names"]
    assert "propose_book_edit" in second["names"]
    assert _only_extends(first["tools"], second["tools"])


@pytest.mark.asyncio
async def test_a_research_message_without_deferral_keeps_the_research_tools() -> None:
    """A partner whitelist without ``load_tools`` mounts research tools off the message."""
    from deeptutor.modules.catalog import module_enabled

    if not module_enabled("research"):
        pytest.skip("research module not installed")
    allowed = [*SCIENTIFIC_TOOL_NAMES, "web_search", "ask_user"]
    partner = {"source": "partner"}
    conversation = _Conversation(language="en")
    first = await conversation.turn(
        "find arxiv papers on transformers", allowed_builtin_tools=allowed, metadata=partner
    )
    second = await conversation.turn(
        "thanks, summarise them", allowed_builtin_tools=allowed, metadata=partner
    )

    assert set(SCIENTIFIC_TOOL_NAMES) <= set(first["names"])
    assert json.dumps(second["tools"]) == json.dumps(first["tools"])


@pytest.mark.asyncio
async def test_chat_retaining_provider_loader_preserves_loaded_mcp_on_incomplete_discovery(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When Chat retains the provider loader (no local replacement), a transient
    MCP outage must not wipe previously loaded tools from ``loaded_tools.json``."""
    from deeptutor.runtime.providers import view as view_module
    from deeptutor.services.mcp.session_state import load_loaded_tools, record_loaded_tools

    class _FakeMcpTool(BaseTool):
        deferred = True

        def __init__(self, name: str, provider: str, owner: str = "_shared") -> None:
            self._name = name
            self.provider_kind = "mcp"
            self.provider_id = provider
            self.owner = owner

        def get_definition(self) -> ToolDefinition:
            return ToolDefinition(
                name=self._name,
                description=f"desc {self._name}",
                raw_parameters={"type": "object", "properties": {}},
            )

        async def execute(self, **kwargs: Any) -> ToolResult:
            return ToolResult(content="ok")

    live_tool = _FakeMcpTool("mcp_gh_search", "gh")
    down_tool = _FakeMcpTool("mcp_down_query", "down")
    down_online = False

    class _Manager:
        async def ensure_started(self) -> None:
            return None

        async def ensure_scope(self, owner: str) -> list[BaseTool]:
            return []

        def adapters_for(self, owner: str = "_shared") -> list[BaseTool]:
            if owner != "_shared":
                return []
            return [live_tool, down_tool] if down_online else [live_tool]

        def status(self, owner: str = "_shared") -> list[dict[str, Any]]:
            if owner != "_shared":
                return []
            return [
                {"name": "gh", "status": "connected"},
                {"name": "down", "status": "connected" if down_online else "error"},
            ]

    monkeypatch.setattr("deeptutor.services.mcp.get_mcp_manager", lambda: _Manager())
    monkeypatch.setattr("deeptutor.multi_user.tool_access.allowed_mcp_tools", lambda: None)
    monkeypatch.setattr(view_module, "_cli_app_tools", lambda scope: [])

    record_loaded_tools(SESSION, {"mcp_gh_search", "mcp_down_query"})
    # Exclude ``load_tools`` so ``_mount_local_deferred_tools`` returns early
    # and the turn attaches the original provider loader directly.
    allowed_builtins = ["web_search"]
    conversation = _Conversation(language="en")

    degraded = await conversation.turn("check github", allowed_builtin_tools=allowed_builtins)
    assert "mcp_gh_search" in degraded["names"]
    assert "mcp_down_query" not in degraded["names"]
    assert load_loaded_tools(SESSION) == {"mcp_gh_search", "mcp_down_query"}

    # Next turn: server recovers and the previously loaded tool is restored.
    down_online = True
    recovered = await conversation.turn("check down server", allowed_builtin_tools=allowed_builtins)
    assert {"mcp_gh_search", "mcp_down_query"} <= set(recovered["names"])
