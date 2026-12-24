from __future__ import annotations

import asyncio
from pathlib import Path
import sqlite3

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from deeptutor.api.routers import sessions
from deeptutor.services.session.sqlite_store import SQLiteSessionStore


def test_unsupported_backend_does_not_fall_back_to_sqlite(monkeypatch):
    class UnsupportedStore:
        pass

    monkeypatch.setattr(sessions, "get_session_store", lambda: UnsupportedStore())
    monkeypatch.setattr(
        sessions,
        "get_sqlite_session_store",
        lambda: pytest.fail("Must not fall back to SQLite"),
    )
    app = FastAPI()
    app.include_router(sessions.router, prefix="/api/sessions")
    from deeptutor.services.session.resources import _identifier

    resource_id = _identifier("lesson", "visualization", "svg")
    with TestClient(app) as client:
        for path in ("", f"/{resource_id}", f"/{resource_id}/content"):
            response = client.get(f"/api/sessions/resources{path}")
            assert response.status_code == 503
            assert response.json() == {"detail": "Resource history unavailable for this backend"}


def test_verified_history_coverage_is_reported_only_on_success(monkeypatch):
    class CatalogStore:
        resource_history_coverage = "verified_only"
        unavailable = False

        async def resource_candidates(self, session_id=None):
            if self.unavailable:
                raise RuntimeError("Ownership service unavailable")
            return []

    store = CatalogStore()
    monkeypatch.setattr(sessions, "get_session_store", lambda: store)
    app = FastAPI()
    app.include_router(sessions.router, prefix="/api/sessions")
    with TestClient(app) as client:
        response = client.get("/api/sessions/resources")
        assert response.status_code == 200
        assert response.json()["history_coverage"] == "verified_only"
        assert response.json()["total"] == 0

        store.resource_history_coverage = None
        assert "history_coverage" not in client.get("/api/sessions/resources").json()

        store.resource_history_coverage = "verified_only"
        store.unavailable = True
        response = client.get("/api/sessions/resources")
        assert response.status_code == 503
        assert "history_coverage" not in response.json()


def test_structured_visualizations_are_inert_and_inline_previews_are_byte_bounded(
    tmp_path,
    monkeypatch,
):
    import json

    store = SQLiteSessionStore(tmp_path / "history.db")
    chart = {"type": "line", "data": {"labels": ["<script>not executable</script>"]}}
    geometry = {"commands": ["A=(0,0)"]}
    oversized = "界" * 400_000  # Fewer than 1 Mi characters, but more than 1 MiB.
    mermaid = "graph TD\nA[开始] --> B[完成]"

    async def seed():
        await store.create_session(title="Visualization", session_id="lesson")
        turn = await store.create_turn("lesson", capability="visualize")
        mid = await store.add_message("lesson", "assistant", "Visualizations")
        await store.link_turn_message(turn["turn_id"], mid)
        await store.append_events(
            turn["turn_id"],
            [
                {
                    "type": "result",
                    "source": "visualize",
                    "metadata": {
                        "render_type": subtype,
                        "payload": {"data": value},
                    },
                }
                for subtype, value in (
                    ("chartjs", chart),
                    ("geogebra", geometry),
                    ("mermaid", mermaid),
                    ("svg", oversized),
                    ("html", oversized),
                )
            ],
        )

    asyncio.run(seed())
    monkeypatch.setattr(sessions, "get_session_store", lambda: store)
    app = FastAPI()
    app.include_router(sessions.router, prefix="/api/sessions")
    with TestClient(app) as client:
        path = "/api/sessions/resources"
        listing = client.get(path)
        assert "not executable" not in listing.text
        assert "graph TD" not in listing.text
        items = {item["subtype"]: item for item in listing.json()["items"]}
        assert items["mermaid"]["preview_descriptor"] == {"type": "mermaid"}
        assert client.get(f"{path}/{items['mermaid']['resource_id']}").json() == {
            "type": "mermaid",
            "content": mermaid,
        }
        for subtype, expected in (("chartjs", chart), ("geogebra", geometry)):
            detail = client.get(f"{path}/{items[subtype]['resource_id']}").json()
            assert detail["type"] == "text"
            assert json.loads(detail["content"]) == expected
        for subtype in ("svg", "html"):
            assert client.get(f"{path}/{items[subtype]['resource_id']}").json() == {
                "type": "unavailable",
                "reason": "invalid",
            }


def test_geogebra_is_only_projected_from_a_formal_tool_result(tmp_path, monkeypatch):
    store = SQLiteSessionStore(tmp_path / "history.db")

    async def seed():
        await store.create_session(title="Geometry", session_id="geometry")
        turn = await store.create_turn("geometry")
        tid = turn["turn_id"]
        mid = await store.add_message("geometry", "assistant", "```ggbscript\nNot a source\n```")
        await store.link_turn_message(tid, mid)
        await store.append_events(
            tid,
            [
                {
                    "type": "tool_result",
                    "source": "chat",
                    "metadata": {
                        "tool": "geogebra_analysis",
                        "call_id": "geo_1",
                        "tool_metadata": {"final_ggb_commands": ["A=(0,0)", "B=(1,1)"]},
                    },
                },
                {
                    "type": "tool_result",
                    "source": "chat",
                    "metadata": {
                        "tool": "exec",
                        "call_id": "exec_1",
                        "tool_metadata": {"final_ggb_commands": ["Not GeoGebra"]},
                    },
                },
            ],
        )

    asyncio.run(seed())
    monkeypatch.setattr(sessions, "get_session_store", lambda: store)
    app = FastAPI()
    app.include_router(sessions.router, prefix="/api/sessions")
    with TestClient(app) as client:
        path = "/api/sessions/resources"
        [item] = client.get(path).json()["items"]
        assert item["kind"] == "visualization"
        assert item["subtype"] == "geogebra"
        assert client.get(f"{path}/{item['resource_id']}").json() == {
            "type": "text",
            "content": "A=(0,0)\nB=(1,1)",
        }


def test_resource_media_reauthorizes_and_rejects_foreign_paths(tmp_path, monkeypatch):
    from deeptutor.api.routers import outputs
    from deeptutor.services.path_service import PathService

    store = SQLiteSessionStore(tmp_path / "history.db")
    paths = PathService(tmp_path / "files")
    monkeypatch.setattr(outputs, "_request_path_service", lambda: paths)

    async def seed():
        await store.create_session(title="Motion lesson", session_id="motion")
        turn = await store.create_turn("motion", capability="math_animator")
        tid = turn["turn_id"]
        rel = f"workspace/chat/math_animator/{tid}/artifacts/clip.mp4"
        foreign_rel = "workspace/chat/math_animator/other_turn/artifacts/foreign.mp4"
        for path, data in [(rel, b"CLIP"), (foreign_rel, b"PRIVATE")]:
            asset = paths.get_public_outputs_root() / path
            asset.parent.mkdir(parents=True, exist_ok=True)
            asset.write_bytes(data)
        mid = await store.add_message("motion", "assistant", "Here is the motion.")
        await store.link_turn_message(tid, mid)
        await store.append_events(
            tid,
            [
                {
                    "type": "result",
                    "source": "math_animator",
                    "metadata": {
                        "artifacts": [
                            {
                                "type": "video",
                                "filename": "clip.mp4",
                                "content_type": "video/mp4",
                                "url": f"/files/outputs/{rel}",
                            },
                            {
                                "type": "video",
                                "filename": "foreign.mp4",
                                "content_type": "video/mp4",
                                "url": f"/files/outputs/{foreign_rel}?dt_workspace=other",
                            },
                            {
                                "type": "video",
                                "filename": "remote.mp4",
                                "content_type": "video/mp4",
                                "url": "https://example.invalid/video.mp4",
                            },
                            {
                                "type": "image",
                                "filename": "poster.png",
                                "content_type": "image/png",
                                "url": f"/files/outputs/workspace/chat/math_animator/{tid}/artifacts/poster.png",
                            },
                        ],
                    },
                }
            ],
        )

    asyncio.run(seed())
    monkeypatch.setattr(sessions, "get_session_store", lambda: store)
    app = FastAPI()
    app.include_router(sessions.router, prefix="/api/sessions")
    with TestClient(app) as client:
        path = "/api/sessions/resources"
        [item] = client.get(path).json()["items"]
        url = f"{path}/{item['resource_id']}"
        assert item["title"] == "clip.mp4"
        assert client.get(url).json() == {"type": "video", "url": f"{url}/content"}
        content = client.get(f"{url}/content", headers={"Range": "bytes=1-2"})
        assert content.status_code == 206
        assert content.headers["content-type"] == "video/mp4"
        assert content.content == b"LI"
        asyncio.run(store.soft_delete_session("motion"))
        assert client.get(f"{url}/content").status_code == 404


def test_generated_html_documents_are_previewed_after_file_authorization(tmp_path, monkeypatch):
    from deeptutor.api.routers import outputs
    from deeptutor.services.path_service import PathService

    store = SQLiteSessionStore(tmp_path / "history.db")
    paths = PathService(tmp_path / "files")
    monkeypatch.setattr(outputs, "_request_path_service", lambda: paths)
    contents = {
        "Report.HTML": b"<h1>Study</h1><p>Notes</p>",
        "table.htm": b"<table><tr><td>Example</td></tr></table>",
        "empty.htm": b"",
        "boundary.htm": b"<p>" + b"x" * (1024 * 1024 - 7) + b"</p>",
        "notes.md": b"# Plain notes",
        "invalid.html": b"\xff",
        "large.html": b"x" * (1024 * 1024 + 1),
    }

    async def seed():
        await store.create_session(title="Documents", session_id="documents")
        turn = await store.create_turn("documents")
        tid = turn["turn_id"]
        root = f"workspace/chat/chat/{tid}/exec"
        for name, content in contents.items():
            file = paths.get_public_outputs_root() / root / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(content)
        attachments = [
            {"generated": True, "filename": name, "url": f"/files/outputs/{root}/{name}"}
            for name in [*contents, "missing.htm"]
        ]
        attachments.append(
            {
                "generated": True,
                "filename": "foreign.html",
                "url": "/files/outputs/workspace/chat/chat/other-turn/exec/foreign.html",
            }
        )
        mid = await store.add_message(
            "documents", "assistant", "Documents", attachments=attachments
        )
        await store.link_turn_message(tid, mid)

    asyncio.run(seed())
    monkeypatch.setattr(sessions, "get_session_store", lambda: store)
    app = FastAPI()
    app.include_router(sessions.router, prefix="/api/sessions")
    with TestClient(app) as client:
        path = "/api/sessions/resources"
        listing = client.get(path)
        assert listing.status_code == 200
        assert "<h1>Study</h1>" not in listing.text
        assert str(paths.get_public_outputs_root()) not in listing.text
        items = {item["title"]: item for item in listing.json()["items"]}
        assert all(item["kind"] == "document" for item in items.values())
        for name in ("Report.HTML", "table.htm", "empty.htm", "boundary.htm"):
            assert items[name]["preview_descriptor"] == {"type": "file_text"}
            assert client.get(f"{path}/{items[name]['resource_id']}").json() == {
                "type": "html",
                "content": contents[name].decode("utf-8"),
            }
        assert client.get(f"{path}/{items['notes.md']['resource_id']}").json() == {
            "type": "text",
            "content": "# Plain notes",
        }
        for name, reason in (
            ("missing.htm", "missing"),
            ("invalid.html", "invalid"),
            ("large.html", "invalid"),
            ("foreign.html", "unsupported"),
        ):
            assert client.get(f"{path}/{items[name]['resource_id']}").json() == {
                "type": "unavailable",
                "reason": reason,
            }
        url = f"{path}/{items['Report.HTML']['resource_id']}"
        asyncio.run(store.soft_delete_session("documents"))
        assert client.get(url).status_code == 404


def test_official_video_lesson_preview_only_links_to_its_source_message(tmp_path, monkeypatch):
    from deeptutor.api.routers import outputs
    from deeptutor.services.path_service import PathService

    store = SQLiteSessionStore(tmp_path / "history.db")
    paths = PathService(tmp_path / "files")
    monkeypatch.setattr(outputs, "_request_path_service", lambda: paths)
    monkeypatch.setattr(sessions, "get_session_store", lambda: store)
    app = FastAPI()
    app.include_router(sessions.router, prefix="/api/sessions")
    catalog = "/api/sessions/resources"
    html = "<!doctype html><p>Original course player</p>"
    large_player = html + "<!--" + "x" * (2 * 1024 * 1024) + "-->"

    async def seed():
        await store.create_session(title="Motion lesson", session_id="lesson")
        turn = await store.create_turn("lesson", capability="video_lesson")
        tid = turn["turn_id"]
        page = paths.get_agent_dir("video_lesson") / tid / "artifacts" / "lesson.html"
        page.parent.mkdir(parents=True)
        page.write_text(html, encoding="utf-8")
        rel = page.relative_to(paths.get_public_outputs_root()).as_posix()
        artifact = {
            "type": "html",
            "filename": "lesson.html",
            "content_type": "text/html",
            "url": f"/files/outputs/{rel}",
            "label": "Motion lesson",
        }
        mid = await store.add_message(
            "lesson",
            "assistant",
            "The lesson is ready.",
            attachments=[{**artifact, "generated": True}],
        )
        await store.append_events(
            tid, [{"type": "result", "source": "chat", "metadata": {"artifacts": [artifact]}}]
        )
        await store.link_turn_message(tid, mid)
        return tid, mid, page, artifact

    with TestClient(app) as client:
        tid, mid, page, artifact = asyncio.run(seed())
        [attachment] = client.get(catalog).json()["items"]
        assert attachment["preview_descriptor"] == {"type": "file_text"}
        detail = f"{catalog}/{attachment['resource_id']}"
        assert client.get(detail).json() == {"type": "html", "content": html}

        asyncio.run(
            store.append_events(
                tid,
                [
                    {
                        "type": "result",
                        "source": "video_lesson",
                        "metadata": {"artifacts": [artifact]},
                    }
                ],
            )
        )
        listing = client.get(catalog)
        assert listing.status_code == 200
        assert html not in listing.text and artifact["url"] not in listing.text
        [item] = listing.json()["items"]
        assert (item["kind"], item["subtype"]) == ("video", "html")
        assert item["resource_id"] == attachment["resource_id"]
        assert item["preview_descriptor"] == {"type": "source"}
        assert (item["session_id"], item["message_id"]) == ("lesson", str(mid))
        session = client.get(f"/api/sessions/{item['session_id']}").json()
        [message] = session["messages"]
        assert str(message["id"]) == item["message_id"]
        assert message["role"] == "assistant"
        [result] = [event for event in message["events"] if event["source"] == "video_lesson"]
        assert result["metadata"]["artifacts"] == [artifact]
        page.write_text(large_player, encoding="utf-8")
        assert client.get(detail).json() == {"type": "source", "reason": "video_lesson"}
        assert client.get(f"{detail}/content").status_code == 404

        original_open = Path.open

        def deny_lesson(path, *args, **kwargs):
            if path == page:
                raise PermissionError("Unusable lesson fixture")
            return original_open(path, *args, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(Path, "open", deny_lesson)
            assert client.get(detail).json() == {"type": "unavailable", "reason": "missing"}

        page.unlink()
        assert client.get(detail).json() == {"type": "unavailable", "reason": "missing"}
        page.write_text(html, encoding="utf-8")
        get_history = store.get_session_with_messages

        async def delete_before_history_read(session_id):
            assert await store.soft_delete_session(session_id)
            return await get_history(session_id)

        with monkeypatch.context() as patch:
            patch.setattr(store, "get_session_with_messages", delete_before_history_read)
            assert client.get(detail).status_code == 404
        assert asyncio.run(store.restore_session("lesson"))

        asyncio.run(store.delete_message(mid))
        assert client.get(detail).status_code == 404
        assert client.get(catalog).json()["items"] == []


@pytest.mark.parametrize(
    "reason", ["workspace-items", "second-artifact", "newer-result", "trace-budget"]
)
def test_existing_video_lesson_not_selected_by_source_chat_is_unavailable(
    tmp_path, monkeypatch, reason
):
    from deeptutor.api.routers import outputs
    from deeptutor.services.path_service import PathService

    store = SQLiteSessionStore(tmp_path / "history.db")
    paths = PathService(tmp_path / "files")
    monkeypatch.setattr(outputs, "_request_path_service", lambda: paths)
    monkeypatch.setattr(sessions, "get_session_store", lambda: store)
    app = FastAPI()
    app.include_router(sessions.router, prefix="/api/sessions")

    async def seed():
        await store.create_session(title="Lesson", session_id="lesson")
        turn = await store.create_turn("lesson", capability="video_lesson")
        tid = turn["turn_id"]
        mid = await store.add_message("lesson", "assistant", "Lesson", capability="video_lesson")
        await store.link_turn_message(tid, mid)
        page = paths.get_agent_dir("video_lesson") / tid / "artifacts" / "lesson.html"
        page.parent.mkdir(parents=True)
        page.write_text("<p>Lesson player</p>", encoding="utf-8")
        relative = page.relative_to(paths.get_public_outputs_root()).as_posix()
        artifact = {
            "type": "html",
            "filename": "lesson.html",
            "content_type": "text/html",
            "url": f"/files/outputs/{relative}",
        }
        another_page = {
            **artifact,
            "filename": "other.html",
            "url": f"/files/outputs/{relative}.extra",
        }
        metadata = {"artifacts": [artifact]}
        if reason == "workspace-items":
            metadata = {"workspace_items": [artifact]}
        elif reason == "second-artifact":
            metadata = {"artifacts": [another_page, artifact]}
        elif reason == "trace-budget":
            metadata["code"] = {"language": "tsx", "content": "x" * (145 * 1024)}
        events = [{"type": "result", "source": "video_lesson", "metadata": metadata}]
        if reason == "newer-result":
            events.append(
                {"type": "result", "source": "chat", "metadata": {"artifacts": [another_page]}}
            )
        await store.append_events(tid, [*events, {"type": "done", "source": "video_lesson"}])

    asyncio.run(seed())
    catalog = "/api/sessions/resources"
    with TestClient(app) as client:
        if reason == "trace-budget":
            [message] = client.get("/api/sessions/lesson").json()["messages"]
            assert all(event["type"] != "result" for event in message["events"])
        listing = client.get(catalog)
        assert listing.status_code == 200
        item = next(item for item in listing.json()["items"] if item["title"] == "lesson.html")
        detail = f"{catalog}/{item['resource_id']}"
        assert client.get(detail).json() == {"type": "unavailable", "reason": "unsupported"}
        assert client.get(f"{detail}/content").status_code == 404


def test_projects_final_research_and_generated_non_image_attachments(tmp_path, monkeypatch):
    store = SQLiteSessionStore(tmp_path / "history.db")

    async def seed():
        await store.create_session(title="Lesson", session_id="lesson")
        turn = await store.create_turn("lesson", capability="deep_research")
        mid = await store.add_message(
            "lesson",
            "assistant",
            "My report",
            attachments=[
                {
                    "generated": True,
                    "filename": "Standalone.html",
                    "mime_type": "text/html",
                    "url": "/files/outputs/workspace/chat/chat/turn_1/exec/report.html?dt_workspace=",
                },
                {
                    "generated": True,
                    "filename": "Picture.png",
                    "mime_type": "image/png",
                    "url": "/files/outputs/workspace/chat/chat/turn_1/exec/pic.png",
                },
                {
                    "generated": False,
                    "filename": "Upload.pdf",
                    "mime_type": "application/pdf",
                    "url": "/files/attachments/lesson/attachment/upload.pdf",
                },
            ],
        )
        await store.link_turn_message(turn["turn_id"], mid)
        await store.append_events(
            turn["turn_id"],
            [
                {
                    "type": "result",
                    "source": "deep_research",
                    "timestamp": 1700000000,
                    "metadata": {
                        "response": "Research body",
                        "metadata": {
                            "mode": "agentic_research",
                            "topic": "Research title",
                        },
                    },
                }
            ],
        )

    asyncio.run(seed())
    monkeypatch.setattr(sessions, "get_session_store", lambda: store)
    app = FastAPI()
    app.include_router(sessions.router, prefix="/api/sessions")
    with TestClient(app) as client:
        path = "/api/sessions/resources"
        listing = client.get(path, params={"limit": 1}).json()
        assert listing["total"] == listing["counts"]["document"] == 2
        [item] = listing["items"]
        assert item["title"] == "Standalone.html"
        [report] = client.get(path, params={"offset": 1}).json()["items"]
        assert report["title"] == "Research title"
        assert "Research body" not in str(report)
        assert client.get(f"{path}/{report['resource_id']}").json() == {
            "type": "text",
            "content": "Research body",
        }
        assert client.get(path, params={"kind": "audio"}).json()["counts"]["document"] == 2
        assert client.get(path, params={"offset": 80}).json()["total"] == 2


def test_lists_formal_visualization_and_rechecks_before_preview(tmp_path, monkeypatch):
    store = SQLiteSessionStore(tmp_path / "history.db")
    markup = "<svg><title>PrivatePreviewText</title></svg>"

    async def seed():
        await store.create_session(title="Fourier lesson", session_id="lesson")
        turn = await store.create_turn("lesson", capability="visualize")
        await store.append_events(
            turn["turn_id"],
            [
                {"type": "thinking", "source": "visualize", "content": "not a resource"},
                {
                    "type": "result",
                    "source": "visualize",
                    "timestamp": 1700000000,
                    "metadata": {"render_type": "svg", "payload": {"data": markup}},
                },
            ],
        )
        message_id = await store.add_message("lesson", "assistant", "Here is the plot.")
        return turn["turn_id"], message_id

    turn_id, message_id = asyncio.run(seed())
    with sqlite3.connect(store.db_path) as connection:
        connection.execute(
            "UPDATE turns SET assistant_message_id = ? WHERE id = ?", (message_id, turn_id)
        )
    monkeypatch.setattr(sessions, "get_session_store", lambda: store)
    app = FastAPI()
    app.include_router(sessions.router, prefix="/api/sessions")

    with TestClient(app) as client:
        result = client.get("/api/sessions/resources", params={"q": " FOURIER "})
        assert result.status_code == 200
        assert "PrivatePreviewText" not in result.text
        body = result.json()
        assert body["total"] == 1
        assert body["counts"] == {
            "all": 1,
            "visualization": 1,
            "video": 0,
            "audio": 0,
            "document": 0,
            "other": 0,
        }
        [item] = body["items"]
        assert item["message_id"] == str(message_id)
        assert item["created_at"] == "2023-11-14T22:13:20Z"
        assert item["preview_descriptor"] == {"type": "svg"}
        assert client.get("/api/sessions/resources", params={"kind": "images"}).status_code == 422
        assert (
            client.get("/api/sessions/resources", params={"q": "PrivatePreviewText"}).json()[
                "total"
            ]
            == 0
        )
        url = f"/api/sessions/resources/{item['resource_id']}"
        assert client.get(url).json() == {"type": "svg", "content": markup}
        asyncio.run(store.soft_delete_session("lesson"))
        assert client.get(url).status_code == 404
        assert client.get("/api/sessions/resources").json()["total"] == 0


def test_finds_visualizations_by_generated_title_and_retains_legacy_fallback(tmp_path, monkeypatch):
    store = SQLiteSessionStore(tmp_path / "history.db")

    async def seed():
        await store.create_session(title="Lesson 17", session_id="lesson")
        for metadata in (
            {
                "render_type": "svg",
                "presentation": {"title": "Damped harmonic motion"},
                "payload": {"data": "<svg/>"},
            },
            {
                "render_type": "mermaid",
                "presentation": {"title": "  "},
                "payload": {"title": "Legacy diagram", "data": "graph TD; A-->B"},
            },
            {"render_type": "html", "payload": {"data": "<p>Legacy</p>"}},
        ):
            turn = await store.create_turn("lesson", capability="visualize")
            message_id = await store.add_message("lesson", "assistant", "Diagram")
            await store.link_turn_message(turn["turn_id"], message_id)
            await store.append_events(
                turn["turn_id"], [{"type": "result", "source": "visualize", "metadata": metadata}]
            )
            await store.transition_turn(turn["turn_id"], "completed", expected_status="running")

    asyncio.run(seed())
    monkeypatch.setattr(sessions, "get_session_store", lambda: store)
    app = FastAPI()
    app.include_router(sessions.router, prefix="/api/sessions")
    with TestClient(app) as client:
        url = "/api/sessions/resources"
        all_items = client.get(url).json()["items"]
        assert {item["title"] for item in all_items} == {
            "Damped harmonic motion",
            "Legacy diagram",
            "HTML",
        }
        for title in ("Damped harmonic motion", "Legacy diagram", "HTML"):
            [item] = client.get(url, params={"kind": "visualization", "q": title}).json()["items"]
            assert item["title"] == title
            assert item["session_title"] == "Lesson 17"
            assert item["resource_id"] == next(
                candidate["resource_id"] for candidate in all_items if candidate["title"] == title
            )
