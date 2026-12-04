"""HTTP boundaries of the CoCo progress endpoints."""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
import pytest


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _grant(user_id: str, surfaces: list[str]) -> None:
    from deeptutor.multi_user.grants import save_grant

    save_grant(
        user_id,
        {
            "enabled_tools": [],
            "mcp_tools": [],
            "cli_apps": [],
            "exec_enabled": False,
            "learning_policy": {
                "age_band": "9-12",
                "locked_persona": "teacher",
                "allowed_capabilities": ["chat", "immersive_reading"],
                "default_capability": "immersive_reading",
                "allowed_surfaces": surfaces,
                "reading": {"allow_upload": False, "material_ids": [], "extensions": []},
            },
        },
    )


def _seed_lesson(root: Path, user_id: str) -> None:
    reading = root / "data" / "users" / user_id / "user" / "workspace" / "reading"
    reading.mkdir(parents=True)
    with sqlite3.connect(reading / "_catalog.sqlite3") as db:
        db.executescript("""
        CREATE TABLE reading_materials(material_id TEXT PRIMARY KEY, title TEXT);
        CREATE TABLE reading_workspaces(workspace_id TEXT PRIMARY KEY, title TEXT, created_at REAL);
        CREATE TABLE reading_workspace_materials(workspace_id TEXT, material_id TEXT, tab_order INTEGER);
        INSERT INTO reading_materials VALUES ('m1', '第1集');
        INSERT INTO reading_workspaces VALUES ('rw_q11', 'Q11平均数II', 1);
        INSERT INTO reading_workspace_materials VALUES ('rw_q11', 'm1', 0);
        """)


@pytest.fixture
def setup(mu_isolated_root, monkeypatch):
    from deeptutor.api.routers import auth as auth_router
    from deeptutor.api.routers.auth import require_admin, require_learning_surface
    from deeptutor.coco import routes
    from deeptutor.multi_user.identity import save_user
    from deeptutor.services.auth import TokenPayload, hash_password

    root = save_user("root", hash_password("root-password"), role="admin")
    learner = save_user("coco", hash_password("learner-password"), preset="learner")
    other = save_user("plain", hash_password("plain-password"))
    tokens = {
        "root": TokenPayload(username="root", role="admin", user_id=root["id"]),
        "coco": TokenPayload(username="coco", role="user", user_id=learner["id"]),
    }
    monkeypatch.setattr(auth_router, "AUTH_ENABLED", True)
    monkeypatch.setattr(auth_router, "decode_token", lambda token: tokens.get(token))
    _grant(learner["id"], ["chat", "reading", "learning"])
    _seed_lesson(mu_isolated_root, learner["id"])

    app = FastAPI()
    app.include_router(
        routes.router,
        prefix="/api/reading/coco",
        dependencies=[Depends(require_learning_surface)],
    )
    app.include_router(
        routes.admin_router, prefix="/api/coco/admin", dependencies=[Depends(require_admin)]
    )
    return TestClient(app), {"root": root, "coco": learner, "plain": other}


def test_learner_reads_her_own_progress_without_details(setup) -> None:
    client, _users = setup
    response = client.get("/api/reading/coco/progress", headers=_auth("coco"))
    assert response.status_code == 200
    (lesson,) = response.json()["lessons"]
    assert lesson["title"] == "Q11平均数II" and lesson["videos_total"] == 1
    assert "mistakes" not in lesson["practice"] and "recent_questions" not in lesson


def test_learner_without_reading_surface_is_refused(setup) -> None:
    client, users = setup
    _grant(users["coco"]["id"], ["chat"])
    assert client.get("/api/reading/coco/progress", headers=_auth("coco")).status_code == 403


def test_learner_cannot_use_the_parent_view(setup) -> None:
    client, users = setup
    assert client.get("/api/coco/admin/learners", headers=_auth("coco")).status_code == 403
    path = f"/api/coco/admin/learners/{users['coco']['id']}/progress"
    assert client.get(path, headers=_auth("coco")).status_code == 403


def test_admin_lists_learners_and_reads_details(setup) -> None:
    client, users = setup
    listed = client.get("/api/coco/admin/learners", headers=_auth("root")).json()["learners"]
    assert listed == [{"user_id": users["coco"]["id"], "username": "coco"}]
    report = client.get(
        f"/api/coco/admin/learners/{users['coco']['id']}/progress", headers=_auth("root")
    ).json()
    assert report["username"] == "coco"
    (lesson,) = report["lessons"]
    assert lesson["practice"]["mistakes"] == [] and lesson["recent_questions"] == []


def test_admin_report_rejects_unknown_and_admin_accounts(setup) -> None:
    client, users = setup
    for user_id in ("u_missing", users["root"]["id"]):
        path = f"/api/coco/admin/learners/{user_id}/progress"
        assert client.get(path, headers=_auth("root")).status_code == 404


def _watch_one_video(root: Path, user_id: str) -> None:
    mastery = root / "data" / "users" / user_id / "user" / "workspace" / "learning" / "mastery"
    mastery.mkdir(parents=True)
    with sqlite3.connect(mastery / "mastery.sqlite3") as db:
        db.executescript("""
        CREATE TABLE reading_progress(material_id TEXT, furthest_percentage REAL, updated_at REAL);
        INSERT INTO reading_progress VALUES ('m1', 1.0, 1);
        """)


@pytest.fixture
def with_points(setup, mu_isolated_root):
    client, users = setup
    _watch_one_video(mu_isolated_root, users["coco"]["id"])
    return client, users


def test_parent_manages_rewards_and_the_learner_cannot(with_points) -> None:
    client, _users = with_points
    created = client.post(
        "/api/coco/admin/rewards", json={"title": "贴纸", "cost": 10}, headers=_auth("root")
    )
    assert created.status_code == 200
    reward_id = created.json()["reward_id"]
    assert (
        client.post(
            "/api/coco/admin/rewards", json={"title": "x", "cost": 0}, headers=_auth("root")
        ).status_code
        == 422
    )
    for method, path in (
        ("post", "/api/coco/admin/rewards"),
        ("put", f"/api/coco/admin/rewards/{reward_id}"),
        ("delete", f"/api/coco/admin/rewards/{reward_id}"),
    ):
        kwargs = {"json": {"title": "白拿", "cost": 1}} if method != "delete" else {}
        response = getattr(client, method)(path, headers=_auth("coco"), **kwargs)
        assert response.status_code == 403


def test_learner_redeems_and_parent_decides(with_points, monkeypatch) -> None:
    from deeptutor.coco import routes

    told: list[str] = []
    monkeypatch.setattr(routes, "notify_soon", told.append)
    client, users = with_points
    reward_id = client.post(
        "/api/coco/admin/rewards", json={"title": "贴纸", "cost": 10}, headers=_auth("root")
    ).json()["reward_id"]
    mine = client.get("/api/reading/coco/points", headers=_auth("coco")).json()
    assert mine["balance"] == 10 and [r["title"] for r in mine["rewards"]] == ["贴纸"]

    redeemed = client.post(
        "/api/reading/coco/points/redeem", json={"reward_id": reward_id}, headers=_auth("coco")
    )
    assert redeemed.status_code == 200
    again = client.post(
        "/api/reading/coco/points/redeem", json={"reward_id": reward_id}, headers=_auth("coco")
    )
    assert again.status_code == 409  # not enough points left
    assert told == [
        "【coco 兑换奖励】coco 用 10 分换了「贴纸」。\n"
        "兑现后请在「学习进度」页点「已兑现」；不同意的话点「退回积分」。"
    ]  # the parent hears about the exchange, once

    learner = users["coco"]["id"]
    redemption = redeemed.json()["redemption_id"]
    decide = f"/api/coco/admin/learners/{learner}/redemptions/{redemption}"
    assert (
        client.post(decide, json={"status": "refunded"}, headers=_auth("coco")).status_code == 403
    )
    assert (
        client.post(decide, json={"status": "refunded"}, headers=_auth("root")).json()["status"]
        == "refunded"
    )
    parent_view = client.get(f"/api/coco/admin/learners/{learner}/points", headers=_auth("root"))
    assert parent_view.json()["balance"] == 10


def test_unknown_reward_is_not_found(with_points) -> None:
    client, _users = with_points
    response = client.post(
        "/api/reading/coco/points/redeem", json={"reward_id": "rwd_none"}, headers=_auth("coco")
    )
    assert response.status_code == 404


def test_learner_reads_how_far_each_episode_is(with_points) -> None:
    client, _users = with_points
    response = client.get("/api/reading/coco/episodes", headers=_auth("coco"))
    assert response.status_code == 200
    assert response.json() == {
        "episodes": [{"material_id": "m1", "fraction": 1.0, "status": "watched"}]
    }


def test_learner_gets_a_think_card(setup, monkeypatch) -> None:
    from deeptutor.coco import routes, think_card
    from deeptutor.coco.think_card import ThinkCard

    seen: list[tuple[str, str, str | None]] = []

    async def fake(text: str, previous: str = "", image: str | None = None) -> ThinkCard:
        seen.append((text, previous, image))
        return ThinkCard(show=True, kind="想一想", text="先数一数图里有几条线？")

    monkeypatch.setattr(routes, "make_card", fake)
    monkeypatch.setattr(think_card, "_last_request", {})
    client, _ = setup
    body = {"text": "这题不会", "previous": "", "image": "data:image/png;base64,AAAA"}
    first = client.post("/api/reading/coco/think-card", json=body, headers=_auth("coco"))
    assert first.status_code == 200
    assert first.json() == {"show": True, "kind": "想一想", "text": "先数一数图里有几条线？"}
    assert seen == [("这题不会", "", "data:image/png;base64,AAAA")]
    # A double send right after is answered without another model call.
    again = client.post("/api/reading/coco/think-card", json=body, headers=_auth("coco"))
    assert again.json()["show"] is False and len(seen) == 1


def test_think_card_rejects_oversized_text(setup) -> None:
    client, _ = setup
    response = client.post(
        "/api/reading/coco/think-card", json={"text": "题" * 5000}, headers=_auth("coco")
    )
    assert response.status_code == 422


def test_lesson_import_is_admin_only_and_validates_input(setup, tmp_path, monkeypatch) -> None:
    from deeptutor.coco import lesson_import, lesson_options

    client, _ = setup
    monkeypatch.setattr(lesson_import, "kb_raw_dir", lambda kb: tmp_path / kb / "raw")
    (tmp_path / "四年级数学思维" / "raw").mkdir(parents=True)
    root = tmp_path / "douYinGZ"
    (root / "配音").mkdir(parents=True)
    settings_file = tmp_path / "lesson_import.json"
    monkeypatch.setattr(lesson_options, "settings_path", lambda: settings_file)
    settings_file.write_text(json.dumps({"douyin_root": str(root)}), encoding="utf-8")
    body = {"kb": "四年级数学思维", "lesson": "四年级-Q11平均数II", "step": "notes"}
    run = "/api/coco/admin/lessons/run"

    assert client.post(run, json=body, headers=_auth("coco")).status_code == 403
    missing = client.post(run, json=body, headers=_auth("root"))
    assert missing.status_code == 400 and "找不到文件夹" in missing.json()["detail"]
    assert client.post(run, json={**body, "kb": "../x"}, headers=_auth("root")).status_code == 404
    assert client.post(run, json={**body, "step": "rm"}, headers=_auth("root")).status_code == 422
    assert client.get("/api/coco/admin/lessons/jobs/nope", headers=_auth("root")).status_code == 404

    (root / "剧情主题" / "四年级-Q11平均数II").mkdir(parents=True)
    for ref in ["四年级数学思维", "account:kb:四年级数学思维"]:
        listed = client.get(f"/api/coco/admin/lessons?kb={ref}", headers=_auth("root"))
        assert listed.status_code == 200, listed.text
        body_json = listed.json()
        assert [row["key"] for row in body_json["lessons"]] == ["四年级-Q11平均数II"]
        assert body_json["learners"] == ["coco"]
    no_video = client.post(run, json=body, headers=_auth("root"))
    assert no_video.status_code == 400 and "没有视频" in no_video.json()["detail"]
    bad_ref = client.get("/api/coco/admin/lessons?kb=account:kb:../x", headers=_auth("root"))
    assert bad_ref.status_code == 404

    options = "/api/coco/admin/lessons/options"
    saved = client.put(
        options,
        json={"lesson": "四年级-Q11平均数II", "options": {"folder": "第11讲"}},
        headers=_auth("root"),
    )
    assert saved.status_code == 200 and saved.json()["folder"] == "第11讲"
    stored = json.loads(settings_file.read_text(encoding="utf-8"))
    assert stored["lessons"]["四年级-Q11平均数II"] == {"folder": "第11讲"}
    refused = client.put(
        options,
        json={"lesson": "四年级-Q11平均数II", "options": {"learner": "plain"}},
        headers=_auth("root"),
    )
    assert refused.status_code == 400  # not a learner account

    browse = client.get(f"/api/coco/admin/lessons/browse?path={root}", headers=_auth("root"))
    assert sorted(Path(d).name for d in browse.json()["dirs"]) == ["剧情主题", "配音"]
    assert (
        client.get("/api/coco/admin/lessons/browse?path=x", headers=_auth("coco")).status_code
        == 403
    )
    no_root = client.put(
        "/api/coco/admin/lessons/settings",
        json={"douyin_root": str(tmp_path / "没有")},
        headers=_auth("root"),
    )
    assert no_root.status_code == 400


def test_bank_pins_are_kept_per_account(setup) -> None:
    client, _users = setup
    pins = "/api/reading/coco/bank/pins"
    assert client.get(pins, headers=_auth("coco")).json() == {"pinned": []}
    saved = client.put(pins, json={"pinned": [3, 1, 3]}, headers=_auth("coco"))
    assert saved.status_code == 200 and saved.json() == {"pinned": [3, 1]}
    assert client.get(pins, headers=_auth("coco")).json() == {"pinned": [3, 1]}
    # The parent's bar is separate from hers.
    assert client.get(pins, headers=_auth("root")).json() == {"pinned": []}
    for bad in ([0], ["x"], list(range(1, 300))):
        assert client.put(pins, json={"pinned": bad}, headers=_auth("coco")).status_code == 422
    assert client.get(pins).status_code == 401
