"""API contract tests for /api/mastery-paths/vibe/* endpoints."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from deeptutor.api.routers.mastery_path import router as mastery_router
from deeptutor.services.path_service import PathService


def test_vibe_branches_artifacts_and_retell_diff_flow(tmp_path: Path, monkeypatch) -> None:
    path_svc = PathService(workspace_root=tmp_path)
    monkeypatch.setattr("deeptutor.learning.construct.service.get_path_service", lambda: path_svc)

    app = FastAPI()
    app.include_router(mastery_router, prefix="/api/mastery-paths")
    client = TestClient(app)

    # Empty repo auto-seeds main when forking a learning branch.
    fork_res = client.post(
        "/api/mastery-paths/vibe/branches/fork",
        json={
            "name": "branch/kp/nuclear-charge",
            "anchor_step": 2,
            "concept": "核电荷数 vs 原子序数",
            "subject": "chemistry",
            "kp_id": "chem/atom/charge",
        },
    )
    assert fork_res.status_code == 200
    assert fork_res.json()["branch"]["name"] == "branch/kp/nuclear-charge"
    assert fork_res.json()["branch"]["anchor_step"] == 2

    branches = client.get("/api/mastery-paths/vibe/branches")
    assert branches.status_code == 200
    names = [b["name"] for b in branches.json()["branches"]]
    assert "main" in names and "branch/kp/nuclear-charge" in names

    # Save L1 artifact, extract one step, combine into L2 review deck.
    save_res = client.post(
        "/api/mastery-paths/vibe/artifacts",
        json={
            "title": "原子结构心智模型",
            "layer": "L1_model",
            "subject": "chemistry",
            "kp_id": "chem/atom/charge",
            "terms": ["核电荷数", "电子层"],
            "steps": [
                {"id": "s1", "label": "质子带正电"},
                {"id": "s2", "label": "核外电子分层排布"},
                {"id": "s3", "label": "最外层决定化学性质"},
            ],
            "branch_name": "branch/kp/nuclear-charge",
        },
    )
    assert save_res.status_code == 200
    art_id = save_res.json()["artifact"]["id"]

    ext_res = client.post(
        "/api/mastery-paths/vibe/artifacts/extract",
        json={"source_id": art_id, "step_indices": [0, 2], "title": "关键性质速查"},
    )
    assert ext_res.status_code == 200
    ext_id = ext_res.json()["artifact"]["id"]
    assert len(ext_res.json()["artifact"]["steps"]) == 2

    comb_res = client.post(
        "/api/mastery-paths/vibe/artifacts/combine",
        json={"source_ids": [art_id, ext_id], "title": "考前复盘卡"},
    )
    assert comb_res.status_code == 200
    assert comb_res.json()["artifact"]["layer"] == "L2_practice"

    # Retell diff compares learner recall against reference artifact and saves L3.
    retell = client.post(
        "/api/mastery-paths/vibe/retell-diff",
        json={
            "title": "原子结构复述",
            "reference_artifact_id": art_id,
            "learner_steps": [
                {"id": "s1", "label": "质子带正电"},
                {"id": "s2", "label": "电子全部挤在最外层", "is_error": True},
            ],
            "subject": "chemistry",
            "branch_name": "branch/kp/nuclear-charge",
            "save_as_l3": True,
        },
    )
    assert retell.status_code == 200
    payload = retell.json()
    assert payload["diff"]["is_mastered"] is False
    assert payload["diff"]["error_count"] == 1
    assert payload["diff"]["missing_count"] == 1
    assert payload["artifact"]["layer"] == "L3_retell"

    # Merge branch back into main and promote.
    merge_res = client.post(
        "/api/mastery-paths/vibe/branches/merge",
        json={
            "source_branch": "branch/kp/nuclear-charge",
            "target_branch": "main",
            "summary": "已区分核电荷数与原子序数",
        },
    )
    assert merge_res.status_code == 200
    assert merge_res.json()["commit"]["action"] == "merge"

    list_res = client.get("/api/mastery-paths/vibe/artifacts", params={"layer": "L3_retell"})
    assert list_res.status_code == 200
    assert len(list_res.json()["artifacts"]) == 1

    # Missing branch returns 404.
    miss = client.post(
        "/api/mastery-paths/vibe/branches/merge",
        json={"source_branch": "branch/nonexistent"},
    )
    assert miss.status_code == 404
