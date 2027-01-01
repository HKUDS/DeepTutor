"""Deferred schemas preserve routing, dependency admission and OpenAPI."""

import json
import shutil
import subprocess
import sys
from types import ModuleType

from fastapi import APIRouter, Depends, FastAPI, HTTPException, WebSocket
from fastapi.testclient import TestClient
import pytest

from deeptutor.api import router_index
from deeptutor.api import router_loader as module


@pytest.fixture
def fixture_router(monkeypatch, tmp_path):
    fixture = ModuleType("_deferred_router_fixture")
    router = APIRouter()

    @router.get("/items/{item_id}", name="fixture_item")
    async def item(item_id: int, q: str = ""):
        return {"id": item_id, "q": q}

    @router.websocket("/socket")
    async def socket(ws: WebSocket):
        await ws.accept()
        await ws.send_json({"ok": True})
        await ws.close()

    fixture.router = router
    monkeypatch.setitem(sys.modules, fixture.__name__, fixture)
    reference = fixture.__name__ + ":router"
    patterns = [
        {"kind": "http", "path": "/items/{item_id}", "name": "fixture_item", "methods": ["GET"]},
        {"kind": "websocket", "path": "/socket", "name": "socket", "methods": []},
    ]
    path = tmp_path / "index.json"
    root = tmp_path / "routers"
    root.mkdir()
    (root / "fixture.py").write_text("original")
    (root / "helper.py").write_text("shared")
    monkeypatch.setattr(router_index, "INDEX_PATH", path)
    path.write_text(
        json.dumps({"fingerprint": module.source_fingerprint(), "routers": {reference: patterns}})
    )
    monkeypatch.setattr(module, "INDEX_PATH", path)
    return reference, path


def test_lazy_routes_keep_validation_methods_redirects_url_generation_and_websockets(
    fixture_router,
):
    ref, _ = fixture_router
    app = FastAPI()
    loader = module.RouterLoader(app, lazy=True)
    loader.include(ref, prefix="/api", tags=["fixture"])
    deferred = app.routes[-1]
    assert deferred.loaded is None
    assert str(app.url_path_for("fixture_item", item_id=7)) == "/api/items/7"
    with TestClient(app) as client:
        assert client.get("/missing").status_code == 404
        assert deferred.loaded is None
        assert client.post("/api/items/7").status_code == 405
        # FastAPI 0.169+ answers HEAD on GET routes; older versions return 405.
        assert client.head("/api/items/7").status_code in {200, 405}
        loaded = deferred.loaded
        assert client.get("/api/items/7?q=value").json() == {"id": 7, "q": "value"}
        assert client.get("/api/items/bad").status_code == 422
        assert client.get("/api/items/7/", follow_redirects=False).status_code == 307
        with client.websocket_connect("/api/socket") as ws:
            assert ws.receive_json() == {"ok": True}
        assert deferred.loaded is loaded


def test_lazy_route_authentication_is_original_dependency(fixture_router):
    ref, _ = fixture_router
    app = FastAPI()

    async def deny():
        raise HTTPException(403, "fixture denied")

    loader = module.RouterLoader(app, lazy=True)
    loader.include(ref, prefix="/api", dependencies=[Depends(deny)])
    with TestClient(app) as client:
        assert client.get("/api/items/7").status_code == 403
    app.dependency_overrides[deny] = lambda: None
    with TestClient(app) as client:
        assert client.get("/api/items/7").status_code == 200


def test_lazy_and_eager_openapi_identical_and_stale_index_loads_eagerly(fixture_router):
    ref, path = fixture_router
    lazy, eager = FastAPI(), FastAPI()
    module.RouterLoader(lazy, lazy=True).include(ref, prefix="/api", tags=["fixture"])
    module.RouterLoader(eager).include(ref, prefix="/api", tags=["fixture"])
    assert lazy.openapi() == eager.openapi()
    assert not any(isinstance(r, module.DeferredRouter) for r in lazy.routes)
    (path.parent / "routers" / "fixture.py").write_text("changed")
    fallback = FastAPI()
    module.RouterLoader(fallback, lazy=True).include(ref, prefix="/api", tags=["fixture"])
    assert not any(isinstance(r, module.DeferredRouter) for r in fallback.routes)
    assert fallback.openapi() == eager.openapi()


@pytest.mark.parametrize("change", ["edit", "helper", "add", "delete", "rename", "legacy"])
def test_source_change_invalidates_entire_index(fixture_router, change):
    ref, path = fixture_router
    root = path.parent / "routers"
    source = root / "fixture.py"
    router_index.main()
    if change == "edit":
        source.write_text("modified")
    elif change == "helper":
        (root / "helper.py").write_text("changed")
    elif change == "add":
        (root / "nested").mkdir()
        (root / "nested" / "other.py").write_text("other")
        assert list(module.source_fingerprint()) == ["fixture.py", "helper.py", "nested/other.py"]
    elif change == "delete":
        source.unlink()
    elif change == "rename":
        source.rename(root / "renamed.py")
    else:
        index = json.loads(path.read_text())
        index["fingerprint"] = "a" * 64
        path.write_text(json.dumps(index))

    with pytest.raises(SystemExit, match="out of date"):
        router_index.main()
    loader = module.RouterLoader(FastAPI(), lazy=True)
    assert not loader.index
    loader.include(ref)
    assert ref in loader.records


@pytest.mark.skipif(shutil.which("git") is None, reason="requires git merge-file")
def test_adjacent_router_edits_merge_without_losing_either_digest(fixture_router):
    _, index_path = fixture_router
    index = json.loads(index_path.read_text(encoding="utf-8"))
    root = index_path.parent / "routers"

    def snapshot(name, left, right):
        (root / "fixture.py").write_text(left)
        (root / "helper.py").write_text(right)
        index["fingerprint"] = router_index.source_fingerprint()
        path = index_path.with_name(name)
        path.write_text(json.dumps(index, indent=2) + "\n", encoding="utf-8")
        return path

    base = snapshot("base", "a", "b")
    ours = snapshot("ours", "changed a", "b")
    theirs = snapshot("theirs", "a", "changed b")
    expected = snapshot("both", "changed a", "changed b")
    merged = subprocess.check_output(["git", "merge-file", "-p", ours, base, theirs])
    assert merged == expected.read_bytes()


def test_repository_index_matches_router_sources():
    index = json.loads(module.INDEX_PATH.read_text())
    assert index["fingerprint"] == module.source_fingerprint(), "Run scripts/build_router_index.py"
    from deeptutor.api.main import _router_loader

    for reference, router in _router_loader.records.items():
        if reference not in index["routers"]:
            continue
        expected = [
            (r.path, r.name, sorted(getattr(r, "methods", None) or [])) for r in router.routes
        ]
        actual = [(r["path"], r["name"], r["methods"]) for r in index["routers"][reference]]
        assert expected == actual, reference


def test_listening_subrouters_are_indexed_and_preserve_openapi():
    from deeptutor.api.routers.listening import router
    from deeptutor.modules.catalog import manifests

    index = json.loads(module.INDEX_PATH.read_text())
    contributions = [
        route
        for route in manifests()["server"]["routes"]
        if route["options"].get("prefix") == "/api/listening"
    ]
    assert contributions

    eager, lazy = FastAPI(), FastAPI()
    eager.include_router(router, prefix="/api/listening", tags=["listening"])
    loader = module.RouterLoader(lazy, lazy=True)
    for contribution in contributions:
        reference = contribution["reference"]
        assert contribution["auth"] == "learning"
        assert reference in index["routers"]
        loader.include(reference, **contribution["options"])
        assert isinstance(lazy.routes[-1], module.DeferredRouter)

    assert lazy.openapi() == eager.openapi()


def test_router_index_is_read_as_utf8_regardless_of_locale(fixture_router, monkeypatch):
    from pathlib import Path

    reference, path = fixture_router
    index = json.loads(path.read_text(encoding="utf-8"))
    index["routers"][reference][0]["name"] = "\u00c1LGEBRA"
    path.write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")

    real = Path.read_text

    def read_text(self, encoding=None, errors=None):
        return real(self, encoding=encoding or "cp1252", errors=errors)

    monkeypatch.setattr(Path, "read_text", read_text)
    loader = module.RouterLoader(FastAPI(), lazy=True)
    assert loader.index[reference][0]["name"] == "\u00c1LGEBRA"
