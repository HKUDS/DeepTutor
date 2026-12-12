"""API contract tests for /api/mastery-paths/construct/* endpoints."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from deeptutor.api.routers.mastery_path import router as mastery_router
from deeptutor.services.path_service import PathService


def test_construct_api_diagnose_model_timeline_diff_and_revert(
    tmp_path: Path, monkeypatch
) -> None:
    path_svc = PathService(workspace_root=tmp_path)
    monkeypatch.setattr("deeptutor.learning.construct.service.get_path_service", lambda: path_svc)

    app = FastAPI()
    app.include_router(mastery_router, prefix="/api/mastery-paths")
    client = TestClient(app)

    # 1. Surface complaint trying to claim supported-diagnosis is rejected (400)
    bad = client.post(
        "/api/mastery-paths/construct/diagnose",
        json={
            "gap_id": "gap-1",
            "subject": "physics",
            "knowledge_id": "physics/em/lenz-law",
            "situation_fingerprint": "flux-reversal",
            "observable_problem": "Cannot tell current direction",
            "write_class": "supported-diagnosis",
            "hypotheses": [
                {"hypothesis_class": "concept-unestablished", "status": "active"},
                {"hypothesis_class": "procedure-unavailable", "status": "active"},
            ],
        },
    )
    assert bad.status_code == 400

    # 2. Valid suspected-blocker write succeeds and creates commit 1
    ok_diag = client.post(
        "/api/mastery-paths/construct/diagnose",
        json={
            "gap_id": "gap-1",
            "subject": "physics",
            "knowledge_id": "physics/em/lenz-law",
            "situation_fingerprint": "flux-reversal",
            "observable_problem": "Cannot tell current direction",
            "probe_count": 2,
            "shared_intervention": True,
            "hypotheses": [
                {"hypothesis_class": "concept-unestablished", "status": "active"},
            ],
        },
    )
    assert ok_diag.status_code == 200
    commit_1 = ok_diag.json()["receipt"]["commit_id"]
    assert commit_1

    # 3. Promote a reusable model with 2 distinct observations -> commit 2
    ok_model = client.post(
        "/api/mastery-paths/construct/models",
        json={
            "model_id": "model-lenz",
            "title": "Dual-stage Flux Direction Check",
            "subject": "physics",
            "knowledge_id": "physics/em/lenz-law",
            "one_sentence": "Split motion into flux-increase and flux-decrease phases.",
            "recognition_cues": ["Magnet inserts then withdraws"],
            "answer_structure": ["Mark dPhi/dt sign per phase", "Apply right-hand rule"],
            "common_traps": ["Assuming direction stays fixed"],
            "promotion_evidence_ids": ["ev:1", "ev:2"],
            "promote": True,
        },
    )
    assert ok_model.status_code == 200
    commit_2 = ok_model.json()["receipt"]["commit_id"]

    # 4. Inspect timeline, diff, retention, and revert commit 2
    tl = client.get("/api/mastery-paths/construct/timeline", params={"subject": "physics"})
    assert tl.status_code == 200
    assert len(tl.json()["commits"]) == 2

    diff_res = client.get("/api/mastery-paths/construct/diff", params={"commit_id": commit_2})
    assert diff_res.status_code == 200
    assert any("model-lenz.md" in h["path"] for h in diff_res.json()["hunks"])

    ret = client.get("/api/mastery-paths/construct/retention/physics/em/lenz-law")
    assert ret.status_code == 200
    assert ret.json()["retention"]["kp_id"] == "physics/em/lenz-law"

    rev = client.post(
        "/api/mastery-paths/construct/revert",
        json={"commit_id": commit_2, "reason": "Undo premature model"},
    )
    assert rev.status_code == 200
    assert rev.json()["commit"]["reverts_commit_id"] == commit_2
