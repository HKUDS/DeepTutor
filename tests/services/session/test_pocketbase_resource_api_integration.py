"""通过产品路由验收隔离 PocketBase 的可信资源。"""

from contextlib import contextmanager

from fastapi import FastAPI
import httpx
import pytest

from deeptutor.api.routers import outputs, sessions
from deeptutor.multi_user.context import reset_current_user, set_current_user
from deeptutor.multi_user.models import CurrentUser, UserScope
from deeptutor.services.path_service import PathService
from deeptutor.services.session.pocketbase_store import PocketBaseSessionStore
from deeptutor.services.workspace.context import WorkspaceScope, workspace_context
from tests.services.session.test_pocketbase_ownership_integration import (
    ownership_server as ownership_server,
)
from tests.services.session.test_pocketbase_ownership_integration import (
    protected_pocketbase as protected_pocketbase,
)


@contextmanager
def _account_workspace(root, owner, workspace):
    account_root = root / owner
    token = set_current_user(
        CurrentUser(owner, owner, "user", UserScope("user", owner, account_root))
    )
    try:
        with workspace_context(WorkspaceScope(workspace, account_root, account_root / workspace)):
            yield
    finally:
        reset_current_user(token)


@pytest.mark.asyncio
async def test_protected_pocketbase_resources_use_the_product_api(
    protected_pocketbase, tmp_path, monkeypatch
):
    from deeptutor.services.session.pocketbase_ownership_runtime import pocketbase_turn_writes

    _, pb = protected_pocketbase
    # 旧格式的数据仍存在，但不是资源目录的可信来源。
    pb.collection("sessions").create(
        {
            "session_id": "legacy-lesson",
            "user_id": "alice",
            "title": "Unverified lesson",
            "preferences_json": {"workspace_id": "alpha"},
        }
    )
    pb.collection("messages").create(
        {
            "session_id": "legacy-lesson",
            "role": "assistant",
            "content": "Legacy answer remains readable.",
            "attachments_json": [{"generated": True, "filename": "legacy.txt"}],
        }
    )

    files = PathService(tmp_path / "outputs")
    monkeypatch.setattr(outputs, "_request_path_service", lambda: files)
    monkeypatch.setattr(sessions, "get_session_store", PocketBaseSessionStore)
    app = FastAPI()
    app.include_router(sessions.router, prefix="/api/sessions")
    base = "/api/sessions/resources"
    svg = '<svg xmlns="http://www.w3.org/2000/svg"><title>Trusted plot</title></svg>'

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as api:
        with _account_workspace(tmp_path, "alice", "alpha"):
            store = PocketBaseSessionStore()
            history = await api.get("/api/sessions/legacy-lesson")
            assert history.status_code == 200, history.text
            assert history.json()["title"] == "Unverified lesson"
            assert [message["content"] for message in history.json()["messages"]] == [
                "Legacy answer remains readable."
            ]
            session = await store.create_session(
                title="Motion lesson", session_id="protected-lesson"
            )
            sid = session["id"]
            turn = await store.begin_turn(
                sid, capability="math_animator", owner_id="worker", fencing_token=1
            )
            tid = turn["turn_id"]
            relative_path = f"workspace/chat/math_animator/{tid}/artifacts/lesson.mp4"
            file = files.get_public_outputs_root() / relative_path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(b"CLIP")
            with pocketbase_turn_writes(tid, "worker", 1):
                message_id = await store.add_message(sid, "assistant", "The lesson is ready.")
                assert isinstance(message_id, str) and message_id
                assert await store.link_turn_message(tid, message_id)
                await store.append_events(
                    tid,
                    [
                        {
                            "type": "result",
                            "source": "visualize",
                            "metadata": {"render_type": "svg", "payload": {"data": svg}},
                        },
                        {
                            "type": "result",
                            "source": "math_animator",
                            "metadata": {
                                "artifacts": [
                                    {
                                        "type": "video",
                                        "filename": "lesson.mp4",
                                        "content_type": "video/mp4",
                                        "url": f"/files/outputs/{relative_path}",
                                    }
                                ]
                            },
                        },
                    ],
                    fencing_token=1,
                )
            listing = await api.get(base)
            assert listing.status_code == 200, listing.text
            page = listing.json()
            assert page["history_coverage"] == "verified_only"
            assert page["counts"]["all"] == page["total"] == 2
            assert set(item["session_id"] for item in page["items"]) == {sid}
            assert set(item["message_id"] for item in page["items"]) == {message_id}
            assert svg not in listing.text and relative_path not in listing.text
            by_kind = {item["kind"]: item for item in page["items"]}
            svg_url = f"{base}/{by_kind['visualization']['resource_id']}"
            media_url = f"{base}/{by_kind['video']['resource_id']}"
            preview = await api.get(svg_url)
            assert preview.status_code == 200, preview.text
            assert preview.json() == {"type": "svg", "content": svg}
            media_preview = await api.get(media_url)
            assert media_preview.status_code == 200, media_preview.text
            assert media_preview.json() == {
                "type": "video",
                "url": f"{media_url}/content",
            }
            partial = await api.get(f"{media_url}/content", headers={"Range": "bytes=1-2"})
            assert partial.status_code == 206, partial.text
            assert partial.content == b"LI"

        for owner, workspace in (("bob", "alpha"), ("alice", "beta")):
            with _account_workspace(tmp_path, owner, workspace):
                listing = await api.get(base)
                assert listing.status_code == 200, listing.text
                assert listing.json()["history_coverage"] == "verified_only"
                assert listing.json()["total"] == 0
                assert (await api.get(svg_url)).status_code == 404
                assert (await api.get(f"{media_url}/content")).status_code == 404


@pytest.mark.asyncio
async def test_video_lesson_preview_keeps_pocketbase_scope_without_unverified_history_reads(
    protected_pocketbase, tmp_path, monkeypatch
):
    from deeptutor.services.session.pocketbase_ownership_runtime import pocketbase_turn_writes

    files = PathService(tmp_path / "outputs")
    monkeypatch.setattr(outputs, "_request_path_service", lambda: files)
    monkeypatch.setattr(sessions, "get_session_store", PocketBaseSessionStore)
    app = FastAPI()
    app.include_router(sessions.router, prefix="/api/sessions")
    catalog = "/api/sessions/resources"
    sid = "lesson-preview"

    async def reject_unverified_transcript(*args, **kwargs):
        pytest.fail("Resource preview must not consult legacy PocketBase transcript queries")

    monkeypatch.setattr(
        PocketBaseSessionStore, "get_session_with_messages", reject_unverified_transcript
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as api:
        with _account_workspace(tmp_path, "alice", "alpha"):
            store = PocketBaseSessionStore()
            await store.create_session(title="Lesson preview", session_id=sid)
            turn = await store.begin_turn(
                sid, capability="video_lesson", owner_id="worker", fencing_token=1
            )
            tid = turn["turn_id"]
            page = files.get_agent_dir("video_lesson") / tid / "artifacts" / "lesson.html"
            page.parent.mkdir(parents=True)
            page.write_text("<p>Private lesson</p>", encoding="utf-8")
            relative = page.relative_to(files.get_public_outputs_root()).as_posix()
            artifact = {
                "type": "html",
                "filename": "lesson.html",
                "content_type": "text/html",
                "url": f"/files/outputs/{relative}",
            }
            with pocketbase_turn_writes(tid, "worker", 1):
                mid = await store.add_message(sid, "assistant", "The lesson is ready.")
                assert await store.link_turn_message(tid, mid)
                await store.append_events(
                    tid,
                    [
                        {
                            "type": "result",
                            "source": "video_lesson",
                            "metadata": {"artifacts": [artifact]},
                        }
                    ],
                    fencing_token=1,
                )
            listing = await api.get(catalog)
            assert listing.status_code == 200, listing.text
            [item] = listing.json()["items"]
            assert (item["session_id"], item["message_id"]) == (sid, mid)
            assert item["preview_descriptor"] == {"type": "source"}
            detail = f"{catalog}/{item['resource_id']}"
            assert (await api.get(detail)).json() == {
                "type": "unavailable",
                "reason": "unsupported",
            }
            assert (await api.get(f"{detail}/content")).status_code == 404

        for owner, workspace in (("bob", "alpha"), ("alice", "beta")):
            with _account_workspace(tmp_path, owner, workspace):
                listing = await api.get(catalog)
                assert listing.status_code == 200, listing.text
                assert listing.json()["items"] == []
                assert (await api.get(detail)).status_code == 404
                assert (await api.get(f"{detail}/content")).status_code == 404
