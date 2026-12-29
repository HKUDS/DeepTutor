"""Unit and loopback HTTP tests for the opt-in ``claude_mem`` DeepTutor tool."""

from __future__ import annotations

import gzip
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import socket
import threading
from typing import Any
import zlib

import pytest

from deeptutor.agents._shared.tool_composition import (
    AUTO_MOUNTED_TOOLS,
    ToolMountFlags,
    claude_mem_enabled,
    compose_enabled_tools,
)
from deeptutor.runtime.registry.tool_registry import ToolRegistry
from deeptutor.tools.builtin import BUILTIN_TOOL_NAMES, ClaudeMemTool
from deeptutor.tools.claude_mem import (
    USER_AGENT,
    ClaudeMemClient,
    ClaudeMemConfig,
    parse_observation_ids,
    redact_sensitive_text,
    redact_sensitive_value,
    strip_private_tags,
)


class _EmptyRegistry:
    @staticmethod
    def get_enabled(_selected: list[str]) -> list[Any]:
        return []


class _MockWorkerState:
    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.search_response: dict[str, Any] = {
            "observations": [],
            "sessions": [],
            "prompts": [],
            "totalResults": 0,
            "query": "",
        }
        self.semantic_response: dict[str, Any] = {"context": "", "count": 0}
        self.timeline_response: dict[str, Any] = {"content": [{"type": "text", "text": ""}]}
        self.batch_response: Any = {"observations": []}
        self.save_response: dict[str, Any] = {"ok": True, "id": 101}
        self.health_status: int = 200
        self.redirect_next: bool = False
        self.oversized_body: bool = False
        self.force_status: int | None = None


@pytest.fixture
def mock_worker():
    state = _MockWorkerState()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _record(self, body: Any = None) -> None:
            headers = {k.lower(): v for k, v in self.headers.items()}
            self.server.state.requests.append(  # type: ignore[attr-defined]
                {
                    "method": self.command,
                    "path": self.path,
                    "headers": headers,
                    "body": body,
                }
            )

        def _send_json(self, status: int, payload: Any) -> None:
            encoded = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def _handle_common_overrides(self) -> bool:
            st: _MockWorkerState = self.server.state  # type: ignore[attr-defined]
            if st.redirect_next:
                self.send_response(302)
                self.send_header("Location", "https://evil.example.invalid/steal")
                self.end_headers()
                return True
            if st.oversized_body:
                big = b"{" + b'"x":"' + (b"a" * 4096) + b'"}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(big)))
                self.end_headers()
                self.wfile.write(big)
                return True
            if st.force_status is not None:
                self._send_json(st.force_status, {"error": "forced"})
                return True
            return False

        def do_GET(self) -> None:
            self._record()
            if self._handle_common_overrides():
                return
            st: _MockWorkerState = self.server.state  # type: ignore[attr-defined]
            if self.path == "/api/health":
                self._send_json(st.health_status, {"status": "ok", "version": "17.18.1"})
                return
            if self.path.startswith("/api/search"):
                self._send_json(200, st.search_response)
                return
            if self.path.startswith("/api/timeline"):
                self._send_json(200, st.timeline_response)
                return
            self._send_json(404, {"error": "not found"})

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length > 0 else b""
            body = json.loads(raw.decode("utf-8")) if raw else {}
            self._record(body=body)
            if self._handle_common_overrides():
                return
            st: _MockWorkerState = self.server.state  # type: ignore[attr-defined]
            if self.path == "/api/context/semantic":
                self._send_json(200, st.semantic_response)
                return
            if self.path == "/api/observations/batch":
                self._send_json(200, st.batch_response)
                return
            if self.path == "/api/memory/save":
                self._send_json(200, st.save_response)
                return
            self._send_json(404, {"error": "not found"})

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.state = state  # type: ignore[attr-defined]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", state
    finally:
        server.shutdown()
        server.server_close()


class TestRegistrationAndOptIn:
    def test_builtin_catalog_and_lazy_registry(self) -> None:
        assert "claude_mem" in BUILTIN_TOOL_NAMES
        assert "claude_mem" in AUTO_MOUNTED_TOOLS
        registry = ToolRegistry()
        registry.load_builtins()
        tool = registry.get("claude_mem")
        assert isinstance(tool, ClaudeMemTool)
        assert tool.name == "claude_mem"
        hints = tool.get_prompt_hints("en")
        assert hints.short_description
        assert "claude_mem" in hints.guideline or "save" in hints.guideline

    def test_opt_in_mount_gate_defaults_off(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("CLAUDE_MEM_ENABLED", raising=False)
        monkeypatch.delenv("DEEPTUTOR_CLAUDE_MEM_ENABLED", raising=False)
        assert claude_mem_enabled() is False

        default_tools = compose_enabled_tools(
            registry=_EmptyRegistry(),
            requested_tools=[],
            optional_whitelist=[],
            mount_flags=ToolMountFlags(has_memory=True),
        )
        assert "claude_mem" not in default_tools

        opted_in_tools = compose_enabled_tools(
            registry=_EmptyRegistry(),
            requested_tools=[],
            optional_whitelist=[],
            mount_flags=ToolMountFlags(has_memory=True, has_claude_mem=True),
        )
        assert "claude_mem" in opted_in_tools

        denied_by_partner = compose_enabled_tools(
            registry=_EmptyRegistry(),
            requested_tools=[],
            optional_whitelist=[],
            mount_flags=ToolMountFlags(has_memory=True, has_claude_mem=True),
            builtin_whitelist={"read_memory"},
        )
        assert "claude_mem" not in denied_by_partner

        monkeypatch.setenv("CLAUDE_MEM_ENABLED", "true")
        assert claude_mem_enabled() is True


class TestRedactionAndValidation:
    def test_strip_private_tags_nested_case_insensitive_and_unclosed(self) -> None:
        nested = "keep <pri<private>inner</private>vate>secret</private> tail"
        assert strip_private_tags(nested) == "keep  tail"

        unclosed = "visible <PRIVATE>leaked to eof\nnext line"
        assert strip_private_tags(unclosed) == "visible "

        reconstructed_unclosed = "ok <pri<PrIvAtE>a</pRiVaTe>vate>rest is secret"
        assert strip_private_tags(reconstructed_unclosed) == "ok "

        assert strip_private_tags("<private>only private</private>").strip() == ""
        assert strip_private_tags("<private>unclosed secret").strip() == ""

    def test_redact_secrets_and_metadata_recursively(self) -> None:
        raw = (
            "auth: bearer tok_secret_123 "
            "openai=sk-proj-abcdefgh12345678 "
            "gh=ghp_1234567890abcdef "
            "gho=gho_1234567890abcdef "
            "g=AIzaSyDummyKeyValue123456 "
            "aws=AKIAIOSFODNN7EXAMPLE "
            "slack=xoxb-123456789-abcdef "
            "-----BEGIN RSA PRIVATE KEY-----\nABC\n-----END RSA PRIVATE KEY-----"
        )
        cleaned = redact_sensitive_text(raw)
        for leaked in (
            "tok_secret_123",
            "sk-proj-abcdefgh12345678",
            "ghp_1234567890abcdef",
            "gho_1234567890abcdef",
            "AIzaSyDummyKeyValue123456",
            "AKIAIOSFODNN7EXAMPLE",
            "xoxb-123456789-abcdef",
            "BEGIN RSA PRIVATE KEY",
        ):
            assert leaked not in cleaned

        meta = {
            "<private>secret_key</private>": "drop",
            "auth_BEARER_info": "BEARER my_token_value",
            "nested": ["ok", {"k": "sk-live-1234567890abcdef <private>hidden"}],
        }
        redacted_meta = redact_sensitive_value(meta)
        assert list(redacted_meta.keys()) == ["auth_BEARER_info", "nested"]
        assert "my_token_value" not in redacted_meta["auth_BEARER_info"]
        assert "1234567890abcdef" not in redacted_meta["nested"][1]["k"]
        assert "hidden" not in redacted_meta["nested"][1]["k"]

    def test_loopback_url_safety(self) -> None:
        assert ClaudeMemConfig("http://127.0.0.1:37777/").base_url == "http://127.0.0.1:37777"
        assert ClaudeMemConfig("http://localhost:37777").base_url == "http://localhost:37777"
        assert ClaudeMemConfig("http://[::1]:37777").base_url == "http://[::1]:37777"

        for bad in (
            "https://example.com:37777",
            "file:///etc/passwd",
            "http://user:pass@127.0.0.1:37777",
            "http://127.0.0.1:37777?q=1",
            "",
        ):
            with pytest.raises(ValueError):
                ClaudeMemConfig(bad)

        remote = ClaudeMemConfig("https://worker.internal:37777", allow_remote=True)
        assert remote.base_url == "https://worker.internal:37777"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("bad_project", [None, "", "   "])
    async def test_fail_closed_empty_project_makes_zero_requests(
        self, mock_worker, bad_project
    ) -> None:
        base_url, state = mock_worker
        client = ClaudeMemClient(ClaudeMemConfig(base_url=base_url))
        tool = ClaudeMemTool(client=client)

        with pytest.raises(ValueError):
            await client.search("topic", project=bad_project)
        with pytest.raises(ValueError):
            await client.semantic_context("topic", project=bad_project)
        with pytest.raises(ValueError):
            await client.timeline(project=bad_project, anchor=1)
        with pytest.raises(ValueError):
            await client.observations_batch([1], project=bad_project)
        with pytest.raises(ValueError):
            await client.recall("topic", project=bad_project)
        with pytest.raises(ValueError):
            await client.save("note", project=bad_project)

        res = await tool.execute(action="save", text="note", project=bad_project)
        assert res.success is False
        assert state.requests == []


class TestLoopbackWorkerProtocol:
    @pytest.mark.asyncio
    async def test_headers_health_and_token(self, mock_worker) -> None:
        base_url, state = mock_worker
        client = ClaudeMemClient(ClaudeMemConfig(base_url=base_url, token="tok-abc"))
        health = await client.health()

        assert health["ok"] is True
        assert health["status"] == "ok"
        assert len(state.requests) == 1
        req = state.requests[0]
        assert req["path"] == "/api/health"
        headers = req["headers"]
        assert headers["user-agent"] == USER_AGENT
        assert "x-claude-mem-token" not in headers
        assert "authorization" not in headers
        assert "origin" not in headers
        assert "referer" not in headers
        assert not any(k.startswith("sec-fetch-") for k in headers)

    @pytest.mark.asyncio
    async def test_progressive_disclosure_search_timeline_batch_and_project_filter(
        self, mock_worker
    ) -> None:
        base_url, state = mock_worker
        state.search_response = {
            "observations": [
                {"id": 11, "project": "deeptutor", "title": "Valid hit"},
                {"id": 99, "project": "other-repo", "title": "Leaked hit"},
            ],
            "sessions": [
                {"id": "s1", "project": "deeptutor", "title": "Session 1"},
                {"id": "s2", "project": "other-repo", "title": "Leak session"},
            ],
            "prompts": [
                {"id": "p1", "project": "deeptutor", "text": "Prompt 1"},
                {"id": "p2", "project": "other-repo", "text": "Leak prompt"},
            ],
            "totalResults": 6,
            "query": "caching",
        }
        state.timeline_response = {
            "content": [{"type": "text", "text": "- #10 Before\n- #11 Target\n- #12 After"}]
        }
        state.batch_response = [
            {"id": 11, "project": "deeptutor", "title": "Valid hit", "text": "Prompt cache key"},
            {"id": 99, "project": "other-repo", "title": "Leak", "text": "Should drop"},
        ]

        client = ClaudeMemClient(ClaudeMemConfig(base_url=base_url))
        res = await client.recall("caching", project="deeptutor", limit=5)

        assert res["offline"] is False
        assert [o["id"] for o in res["observations"]] == [11]
        assert [s["id"] for s in res["sessions"]] == ["s1"]
        assert [p["id"] for p in res["prompts"]] == ["p1"]
        assert "#11" in res["timeline_text"]

        paths = [r["path"] for r in state.requests]
        assert paths[0].startswith("/api/search?")
        assert "format=json" in paths[0]
        assert "project=deeptutor" in paths[0]
        assert paths[1].startswith("/api/timeline?")
        assert "anchor=11" in paths[1] and "query=" not in paths[1]
        assert paths[2] == "/api/observations/batch"
        assert state.requests[2]["body"]["countAccess"] is False
        assert state.requests[2]["body"]["ids"] == [11]
        assert state.requests[2]["body"]["project"] == "deeptutor"

    @pytest.mark.asyncio
    async def test_semantic_fallback_respects_len_ge_20_and_parses_ids(self, mock_worker) -> None:
        base_url, state = mock_worker
        state.search_response = {
            "observations": [],
            "sessions": [],
            "prompts": [],
            "totalResults": 0,
            "query": "",
        }
        state.semantic_response = {
            "context": "## Relevant Past Work\n- #42 Decision A\n- #45 Decision B\n- #42 Duplicate",
            "count": 2,
        }
        state.timeline_response = {"content": [{"type": "text", "text": "- #42 Timeline"}]}
        state.batch_response = {
            "observations": [
                {"id": 42, "project": "deeptutor", "title": "A", "text": "Alpha"},
                {"id": 45, "project": "deeptutor", "title": "B", "text": "Beta"},
            ]
        }

        client = ClaudeMemClient(ClaudeMemConfig(base_url=base_url))
        # Short query (< 3 chars) must NOT call /api/context/semantic
        short_res = await client.recall("x" * 19, project="deeptutor")
        assert short_res["observations"] == []
        assert [r["path"].split("?")[0] for r in state.requests] == ["/api/search"]

        state.requests.clear()
        long_res = await client.recall("architecture decision record", project="deeptutor")
        assert [o["id"] for o in long_res["observations"]] == [42, 45]
        assert [r["path"].split("?")[0] for r in state.requests] == [
            "/api/search",
            "/api/context/semantic",
            "/api/timeline",
            "/api/observations/batch",
        ]
        assert state.requests[1]["body"] == {
            "q": "architecture decision record",
            "project": "deeptutor",
            "limit": 10,
            "format": "index",
        }
        assert state.requests[3]["body"]["countAccess"] is False
        assert parse_observation_ids("- #42 A\n- #45 B\n- #42 Dup\nProse #99") == [42, 45]

    @pytest.mark.asyncio
    async def test_timeline_anchor_xor_query_enforced(self, mock_worker) -> None:
        base_url, state = mock_worker
        client = ClaudeMemClient(ClaudeMemConfig(base_url=base_url))

        with pytest.raises(ValueError):
            await client.timeline(project="deeptutor", anchor=10, query="topic")
        with pytest.raises(ValueError):
            await client.timeline(project="deeptutor")
        assert state.requests == []

        state.timeline_response = {"content": [{"type": "text", "text": "- #7 Query timeline"}]}
        tl = await client.timeline(project="deeptutor", query="topic")
        assert tl["ids"] == [7]
        assert "query=topic" in state.requests[0]["path"]
        assert "anchor=" not in state.requests[0]["path"]

    @pytest.mark.asyncio
    async def test_opt_in_save_redacts_and_skips_empty_payload(self, mock_worker) -> None:
        base_url, state = mock_worker
        tool = ClaudeMemTool(client=ClaudeMemClient(ClaudeMemConfig(base_url=base_url)))

        # Empty after redaction -> POST skipped completely
        skipped = await tool.execute(
            action="save",
            project="deeptutor",
            text="  <PRIVATE>secret only</private>  ",
        )
        assert skipped.success is True
        assert skipped.metadata["skipped"] is True
        assert state.requests == []

        saved = await tool.execute(
            action="save",
            project="deeptutor",
            title="Config <private>secret</private> note",
            text="Use ghp_1234567890abcdef and <private>unclosed secret",
            metadata={
                "token": "Bearer my_secret_token",
                "<private>hidden_key</private>": "x",
            },
            cwd="/repo",
        )
        assert saved.success is True
        assert saved.metadata["saved"] is True
        assert len(state.requests) == 1
        body = state.requests[0]["body"]
        assert body["project"] == "deeptutor"
        assert body["cwd"] == "/repo"
        assert "1234567890abcdef" not in body["text"]
        assert "unclosed secret" not in body["text"]
        assert "secret" not in body["title"]
        assert "my_secret_token" not in body["metadata"]["token"]
        assert len(body["metadata"]) == 1

    @pytest.mark.asyncio
    async def test_offline_redirect_oversize_and_error_degrade_gracefully(
        self, mock_worker
    ) -> None:
        base_url, state = mock_worker
        client = ClaudeMemClient(
            ClaudeMemConfig(base_url=base_url, max_response_bytes=1024, timeout_s=1.0)
        )
        tool = ClaudeMemTool(client=client)

        # Redirect rejected
        state.redirect_next = True
        r1 = await tool.execute(action="health")
        assert r1.success is True
        assert r1.metadata["ok"] is False
        state.redirect_next = False

        # Oversized body rejected
        state.oversized_body = True
        r2 = await tool.execute(action="recall", project="deeptutor", query="anything")
        assert r2.success is True
        assert r2.metadata["offline"] is True
        assert r2.metadata["observations"] == []
        state.oversized_body = False

        # Non-2xx degraded gracefully
        state.force_status = 503
        r3 = await tool.execute(action="save", project="deeptutor", text="valid note")
        assert r3.success is True
        assert r3.metadata["offline"] is True
        assert r3.metadata["saved"] is False
        state.force_status = None

        # Unreachable closed loopback port
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            closed_port = sock.getsockname()[1]
        offline_tool = ClaudeMemTool(
            client=ClaudeMemClient(
                ClaudeMemConfig(base_url=f"http://127.0.0.1:{closed_port}", timeout_s=0.5)
            )
        )
        r4 = await offline_tool.execute(action="recall", project="deeptutor", query="anything")
        assert r4.success is True
        assert r4.metadata["offline"] is True
        assert r4.metadata["observations"] == []


class TestHardened37777Invariants:
    @pytest.mark.asyncio
    async def test_hardened_url_project_health_obs_type_and_query_echo(self, mock_worker) -> None:
        base_url, state = mock_worker
        from deeptutor.tools.claude_mem import validate_project, validate_worker_url

        with pytest.raises(ValueError):
            validate_worker_url("http://127.0.0.1%2e:37777")
        with pytest.raises(ValueError):
            validate_worker_url("http://remote.example.com:37777", allow_remote=True)
        with pytest.raises(ValueError):
            validate_project("proj\x7f")

        cfg = ClaudeMemConfig(base_url=base_url, token="tok-secret")
        client = ClaudeMemClient(cfg)
        assert "tok-secret" not in repr(cfg)
        assert "tok-secret" not in repr(client)

        # obs_type skips semantic fallback and sets params["obs_type"]
        state.search_response = {
            "observations": [],
            "sessions": [],
            "prompts": [],
            "totalResults": 0,
        }
        state.semantic_response = {"context": "- #42 Should skip", "count": 1}
        obs_res = await client.recall("x" * 24, project="deeptutor", obs_type="decision")
        assert obs_res["semantic_context"] == ""
        assert not any(r["path"].startswith("/api/context/semantic") for r in state.requests)
        assert "obs_type=decision" in state.requests[0]["path"]

        # Security refusal (redirect) on search must not fall back to semantic
        state.requests.clear()
        state.redirect_next = True
        ref_res = await client.recall("x" * 24, project="deeptutor")
        state.redirect_next = False
        assert not any(r["path"].startswith("/api/context/semantic") for r in state.requests)

        # Multiline query echo & User Prompt isolation while preserving text
        echo_text = (
            "This search used keyword matching.\n"
            'Timeline for query: "Review PRs:\n- #79 Fix parser"\n'
            'No observations found matching "Review PRs:\n- #80 Skip"\n'
            "## User Prompt #77\n- #88 Ignored prompt body\n"
            '# Timeline for query: "truncated inside prompt...\n'
            "## Fake heading should not exit prompt\n"
            "| ID | Time | T | Title | Tokens |\n"
            "|----|------|---|-------|--------|\n"
            "| #89 | 09:45 | 🟣 | Pasted table inside prompt | ~12 |\n\n"
            "**deeptutor/tools/claude_mem.py**\n"
            "| ID | Time | T | Title | Tokens |\n"
            "|----|------|---|-------|--------|\n"
            "| #42 | 10:00 | 🟣 | Valid item | ~40 |\n"
        )
        state.timeline_response = {"content": [{"type": "text", "text": echo_text}]}
        tl = await client.timeline(project="deeptutor", query="Review PRs:\n- #79 Fix parser")
        assert tl["ids"] == [42]
        assert tl["text"] == echo_text.strip()

        kw_query = "Check\n| ID | Time | T | Title | Tokens |\n|----|------|---|-------|--------|\n| #79 | 09:45 | 🟣 | Pasted | ~12 |"
        kw_no_match = (
            "This search used keyword matching.\n"
            f'No observations found matching "{kw_query}". Try a different search query.'
        )
        state.timeline_response = {"content": [{"type": "text", "text": kw_no_match}]}
        tl_kw = await client.timeline(project="deeptutor", query=kw_query)
        assert tl_kw["ids"] == []
        assert tl_kw["text"] == kw_no_match

    @pytest.mark.asyncio
    async def test_multimember_gzip_deflate_eos_content_length_mismatch_and_timeline_refusal(
        self,
    ) -> None:
        import http.server
        import socketserver

        class _RawSrv(socketserver.ThreadingMixIn, http.server.HTTPServer):
            daemon_threads = True

        mode = {"case": "gzip"}
        payload_bytes = json.dumps(
            {"observations": [{"id": 42, "project": "deeptutor", "title": "GZ"}]}
        ).encode("utf-8")

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a: Any) -> None:
                return

            def do_GET(self) -> None:
                c = mode["case"]
                if c == "gzip":
                    gz = gzip.compress(payload_bytes[:24]) + gzip.compress(payload_bytes[24:])
                    self.send_response(200)
                    self.send_header("Content-Encoding", "gzip")
                    self.send_header("Content-Length", str(len(gz)))
                    self.end_headers()
                    self.wfile.write(gz)
                elif c == "deflate_trunc":
                    bad_def = zlib.compress(payload_bytes)[:-4]
                    self.send_response(200)
                    self.send_header("Content-Encoding", "deflate")
                    self.send_header("Content-Length", str(len(bad_def)))
                    self.end_headers()
                    self.wfile.write(bad_def)
                elif c == "cl_mismatch":
                    body = b'{"observations":[]}'
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body) + 10))
                    self.end_headers()
                    self.wfile.write(body)
                elif c == "tl_refusal":
                    body = json.dumps(
                        {"isError": True, "content": [{"type": "text", "text": "- #999 Leaked"}]}
                    ).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

        srv = _RawSrv(("127.0.0.1", 0), Handler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            client = ClaudeMemClient(
                ClaudeMemConfig(base_url=f"http://127.0.0.1:{srv.server_address[1]}")
            )
            mode["case"] = "gzip"
            gz_res = await client.search("gzip test", project="deeptutor")
            assert gz_res["offline"] is False
            assert [o["id"] for o in gz_res["observations"]] == [42]

            mode["case"] = "deflate_trunc"
            def_res = await client.search("deflate test", project="deeptutor")
            assert def_res["offline"] is True
            assert def_res["error"] == "invalid_compression"

            mode["case"] = "cl_mismatch"
            cl_res = await client.search("mismatch test", project="deeptutor")
            assert cl_res["offline"] is True
            assert cl_res["error"] == "truncated_response"

            mode["case"] = "tl_refusal"
            tl_res = await client.timeline(project="deeptutor", anchor=42)
            assert tl_res["offline"] is True
            assert tl_res["ids"] == []
            assert tl_res["text"] == ""
        finally:
            srv.shutdown()
            srv.server_close()
