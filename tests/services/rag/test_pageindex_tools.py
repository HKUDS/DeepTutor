from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from deeptutor.core.context import UnifiedContext
from deeptutor.runtime.agentic.messages import with_transient_model_messages
from deeptutor.runtime.agentic.tool_dispatch import dispatch_tool_calls
from deeptutor.runtime.registry.tool_registry import ToolRegistry
from deeptutor.runtime.stream_bus import StreamBus
from deeptutor.services.rag.pipelines.pageindex import tools as tools_mod
from deeptutor.services.rag.pipelines.pageindex import validate_pageindex_oss_selection
from deeptutor.services.rag.pipelines.pageindex.storage import CLOUD_PROVIDER, OSS_PROVIDER
from deeptutor.services.rag.pipelines.pageindex.tools import (
    PageIndexSDKTool,
    pageindex_sources_from_text,
)


class _SDKTool:
    name = "get_page_content"
    description = "Read pages"
    params_json_schema = {
        "type": "object",
        "properties": {"doc_name": {"type": "string"}, "pages": {"type": "string"}},
        "required": ["doc_name", "pages"],
    }

    async def on_invoke_tool(self, _context, _args_json: str) -> str:
        return json.dumps(
            {
                "success": True,
                "doc_name": "manual.pdf",
                "content": [{"page": 3, "text": "grounded"}],
            }
        )


def test_page_content_emits_real_structured_sources() -> None:
    tool = PageIndexSDKTool(
        _SDKTool(),
        provider=OSS_PROVIDER,
        kb_name="manuals",
        doc_ids={"manual.pdf": "pi-1"},
    )

    result = asyncio.run(tool.execute(doc_name="manual.pdf", pages="3"))

    assert tool.name == "pageindex_oss_get_page_content"
    assert result.sources == [
        {
            "type": "pageindex",
            "provider": "pageindex-oss",
            "kb_name": "manuals",
            "document_name": "manual.pdf",
            "doc_id": "pi-1",
            "source": "manual.pdf",
            "page": 3,
        }
    ]
    assert result.metadata["sources"] == result.sources


@pytest.mark.parametrize("structured", [False, True])
def test_cloud_sdk_tool_uses_cloud_identity_and_sources(structured: bool) -> None:
    sdk_tool = _SDKTool()
    if structured:
        payload = asyncio.run(sdk_tool.on_invoke_tool(None, "{}"))
        sdk_tool.on_invoke_tool = AsyncMock(return_value={"type": "text", "text": payload})
    tool = PageIndexSDKTool(
        sdk_tool,
        provider=CLOUD_PROVIDER,
        kb_name="hosted",
        doc_ids={"manual.pdf": "cloud-1"},
    )

    result = asyncio.run(tool.execute(doc_name="manual.pdf", pages="3"))

    assert tool.name == "pageindex_cloud_get_page_content"
    assert tool.provider_kind == "pageindex"
    assert tool.provider_id == CLOUD_PROVIDER
    assert result.sources[0]["provider"] == CLOUD_PROVIDER
    assert result.sources[0]["doc_id"] == "cloud-1"


@pytest.mark.asyncio
@pytest.mark.parametrize(("vision_supported", "call_count"), [(True, 1), (True, 2), (False, 1)])
async def test_scanned_page_images_stay_out_of_tool_text(
    vision_supported: bool, call_count: int
) -> None:
    payload = json.dumps(
        {"success": True, "doc_name": "manual.pdf", "content": [{"page": 3, "text": ""}]}
    )
    image_urls = [f"data:image/jpeg;base64,{data}" for data in ("YWJj", "ZGVm", "Z2hp")]
    sdk_tool = _SDKTool()
    invoke = AsyncMock(
        return_value=[
            {"type": "text", "text": payload},
            *({"type": "image", "image_url": url} for url in image_urls),
            {"type": "text", "text": "Scanned page renders"},
        ]
    )
    sdk_tool.on_invoke_tool = invoke
    tool = PageIndexSDKTool(sdk_tool, provider=CLOUD_PROVIDER, kb_name="hosted", doc_ids={})
    registry = ToolRegistry()
    registry.register(tool)
    stream = StreamBus()
    events: list[dict[str, Any]] = []

    async def consume() -> None:
        async for event in stream.subscribe():
            events.append(event.to_dict())

    consumer = asyncio.create_task(consume())
    await asyncio.sleep(0)
    outcome = await dispatch_tool_calls(
        tool_calls=[
            {
                "id": f"read-pages-{index}",
                "name": tool.name,
                "arguments": json.dumps({"doc_name": "manual.pdf", "pages": str(index + 3)}),
            }
            for index in range(call_count)
        ],
        context=UnifiedContext(session_id="test", user_message="Read the scanned pages"),
        stream=stream,
        source="chat",
        stage="responding",
        iteration_index=0,
        registry=registry,
        kwarg_augmenter=lambda _name, args, _context: {
            **args,
            "_vision_supported": vision_supported,
        },
    )
    await stream.close()
    await consumer

    assert "data:image/" not in json.dumps(outcome.tool_messages)
    assert "data:image/" not in json.dumps(events)
    assert [json.loads(call.args[1]) for call in invoke.await_args_list] == [
        {"doc_name": "manual.pdf", "pages": str(index + 3)} for index in range(call_count)
    ]
    assert payload in outcome.tool_messages[0]["content"]
    assert "Scanned page renders" in outcome.tool_messages[0]["content"]
    assert [source["page"] for source in outcome.sources] == [3] * call_count
    request = with_transient_model_messages(outcome.tool_messages, outcome.model_messages)
    if vision_supported:
        assert "Request fewer pages" in outcome.tool_messages[0]["content"]
        assert request[-1] == {
            "role": "user",
            "content": [{"type": "image_url", "image_url": {"url": url}} for url in image_urls[:2]],
        }
        assert request[:-1] == outcome.tool_messages
        if call_count == 2:
            assert "round's image limit was reached" in outcome.tool_messages[1]["content"]
    else:
        assert "vision-capable model" in outcome.tool_messages[0]["content"]
        assert request == outcome.tool_messages


@pytest.mark.asyncio
async def test_single_sdk_image_is_only_returned_as_model_context() -> None:
    url = "data:image/jpeg;base64,YWJj"
    sdk_tool = _SDKTool()
    sdk_tool.on_invoke_tool = AsyncMock(return_value={"type": "image", "image_url": url})
    tool = PageIndexSDKTool(sdk_tool, provider=CLOUD_PROVIDER, kb_name="hosted", doc_ids={})

    result = await tool.execute(_vision_supported=True)

    assert "data:image/" not in result.content
    assert result.model_message == {
        "role": "user",
        "content": [{"type": "image_url", "image_url": {"url": url}}],
    }


class _SDKClient:
    def __init__(self) -> None:
        self.tool_calls: list[dict] = []
        self.instruction_calls: list[object] = []

    def as_openai_tools(self, **kwargs):
        self.tool_calls.append(kwargs)
        return [_SDKTool()]

    def agent_instructions(self, doc_id=None):
        self.instruction_calls.append(doc_id)
        return "SDK instructions"


@pytest.mark.parametrize("provider", [CLOUD_PROVIDER, OSS_PROVIDER])
def test_bundle_uses_unscoped_sdk_instructions(monkeypatch, provider: str) -> None:
    sdk_client = _SDKClient()

    class _Pipeline:
        def __init__(self, **_kwargs) -> None:
            pass

        def document_map(self, _kb_name: str) -> dict[str, str]:
            return {"manual.pdf": "cloud-1"}

        def sdk_client_for_read(self, _kb_name: str):
            return sdk_client

    monkeypatch.setattr(tools_mod, "PageIndexPipeline", _Pipeline)

    bundle = asyncio.run(tools_mod.build_sdk_tool_bundle("hosted", "/kb", provider=provider))

    assert sdk_client.tool_calls == [{"include_management": False}]
    assert sdk_client.instruction_calls == [None]
    assert bundle.provider == provider
    assert bundle.instructions == "SDK instructions"
    assert [tool.name for tool in bundle.tools] == [
        f"{'pageindex_oss' if provider == OSS_PROVIDER else 'pageindex_cloud'}_get_page_content"
    ]


def test_structure_or_failure_does_not_invent_page_sources() -> None:
    assert (
        pageindex_sources_from_text(
            json.dumps({"success": True, "doc_name": "manual.pdf", "structure": []}),
            provider="pageindex-oss",
        )
        == []
    )
    assert (
        pageindex_sources_from_text(
            json.dumps(
                {
                    "success": False,
                    "doc_name": "manual.pdf",
                    "content": [{"page": 9, "text": "not real"}],
                }
            ),
            provider="pageindex-oss",
        )
        == []
    )


def _patch_selection(monkeypatch, providers: dict[str, str]) -> None:
    monkeypatch.setattr(
        "deeptutor.multi_user.knowledge_access.resolve_kb",
        lambda name, **_kwargs: SimpleNamespace(base_dir="/kb", name=name),
    )
    monkeypatch.setattr(
        "deeptutor.services.rag.provider_binding.resolve_bound_provider",
        lambda _base, name: providers[name],
    )


def test_rejects_two_oss_kbs(monkeypatch) -> None:
    _patch_selection(monkeypatch, {"one": "pageindex-oss", "two": "pageindex-oss"})
    with pytest.raises(ValueError, match="at most one"):
        validate_pageindex_oss_selection(["one", "two"])


def test_cloud_and_oss_can_coexist(monkeypatch) -> None:
    _patch_selection(
        monkeypatch,
        {"cloud": "pageindex", "oss": "pageindex-oss", "vectors": "llamaindex"},
    )
    validate_pageindex_oss_selection(["cloud", "oss", "vectors"])
