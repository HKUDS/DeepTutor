from __future__ import annotations

import asyncio
import sqlite3

from fastapi import FastAPI
from fastapi.testclient import TestClient

from deeptutor.api.routers import sessions
from deeptutor.services.session.sqlite_store import SQLiteSessionStore


def test_structured_visualizations_are_inert_and_inline_previews_are_byte_bounded(
    tmp_path,
    monkeypatch,
):
    import json

    store = SQLiteSessionStore(tmp_path / "history.db")
    chart = {"type": "line", "data": {"labels": ["<script>not executable</script>"]}}
    geometry = {"commands": ["A=(0,0)"]}
    oversized = "界" * 400_000  # Fewer than 1 Mi characters, but more than 1 MiB.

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
        items = {item["subtype"]: item for item in listing.json()["items"]}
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
