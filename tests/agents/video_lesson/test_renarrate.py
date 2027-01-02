"""Re-recording a saved lesson's narration publishes all-or-nothing and never loses the lesson."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from deeptutor.agents.video_lesson import renarrate, runtime
from deeptutor.agents.video_lesson.narration import Clip, estimate, read_voice, voice_module
from deeptutor.services.path_service import PathService

SCRIPT = {"s1": "First idea.", "s2": "Second idea.", "s3": "Third idea."}


def _save_lesson(lesson_dir: Path, voiced: set[str]) -> None:
    """A lesson as the capability leaves it: script, kit, voice data and page."""
    source = lesson_dir / "source"
    source.mkdir(parents=True)
    (source / "Lesson.tsx").write_text("export const Lesson = () => null;", encoding="utf-8")
    (source / "kit.tsx").write_text("// saved kit", encoding="utf-8")
    clips = {
        key: Clip(text, 30, [(0, text)], b"OLD-" + key.encode())
        if key in voiced
        else estimate(text, "en")
        for key, text in SCRIPT.items()
    }
    (source / "voice.ts").write_text(voice_module(clips), encoding="utf-8")
    bundle = source / "player.js"
    bundle.write_text("original player", encoding="utf-8")
    runtime.write_page(
        bundle, lesson_dir / "artifacts" / "lesson.html", title="Fractions & more", language="en"
    )
    bundle.unlink()


def _files(lesson_dir: Path) -> tuple[bytes, bytes]:
    return (
        (lesson_dir / "artifacts" / "lesson.html").read_bytes(),
        (lesson_dir / "source" / "voice.ts").read_bytes(),
    )


@pytest.fixture
def tts(monkeypatch: pytest.MonkeyPatch) -> dict:
    """A fake TTS: records every requested text, fails the texts listed in ``failing``."""
    state: dict = {"spoken": [], "failing": set(), "gate": None}

    async def fake_record(lines, language):
        state["spoken"].extend(line.text for line in lines)
        if state["gate"] is not None:
            await state["gate"].wait()
        return {
            line.id: None
            if line.text in state["failing"]
            else Clip(line.text, 60, [(0, line.text)], b"NEW-" + line.id.encode())
            for line in lines
        }

    monkeypatch.setattr(renarrate, "record", fake_record)
    return state


@pytest.fixture
def builds(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """A fake build: the bundle embeds the voice data it was compiled against."""
    built: list[Path] = []

    async def fake_build(lesson: Path, bundle: Path):
        built.append(lesson)
        voice = (lesson.parent / "voice.ts").read_text(encoding="utf-8")
        bundle.write_text(f"rebuilt with {voice}", encoding="utf-8")
        return runtime.BuildResult(True, "done", [], [{"frame": 299}])

    monkeypatch.setattr(renarrate, "build_lesson", fake_build)
    return built


def _no_staging_left(lesson_dir: Path) -> bool:
    return not list(lesson_dir.glob(".narration-*"))


def test_saved_status_reports_the_scenes_without_audio(tmp_path: Path) -> None:
    _save_lesson(tmp_path, voiced={"s1"})

    saved = renarrate.load_narration(tmp_path)

    assert saved is not None
    assert saved.missing == ["s2", "s3"]
    assert (saved.title, saved.language) == ("Fractions & more", "en")


def test_lessons_saved_without_their_script_offer_nothing(tmp_path: Path) -> None:
    _save_lesson(tmp_path, voiced=set())
    # Older lessons kept the kit's empty default instead of their narration.
    (tmp_path / "source" / "voice.ts").write_text(
        "export const VOICE: Record<string, unknown> = {};\n", encoding="utf-8"
    )

    assert renarrate.load_narration(tmp_path) is None


@pytest.mark.asyncio
async def test_retry_records_only_the_silent_scenes(
    tmp_path: Path, tts: dict, builds: list
) -> None:
    _save_lesson(tmp_path, voiced={"s1"})

    published, seconds = await renarrate.rerecord(tmp_path, missing_only=True)

    assert tts["spoken"] == ["Second idea.", "Third idea."]
    assert published.missing == []
    assert seconds == 10
    scenes = read_voice((tmp_path / "source" / "voice.ts").read_text(encoding="utf-8"))
    assert scenes is not None
    assert list(scenes) == ["s1", "s2", "s3"]
    assert scenes["s1"]["src"] == "data:audio/mpeg;base64,T0xELXMx"  # OLD-s1 kept as is
    assert scenes["s2"]["frames"] == 60  # captions and length follow the new audio
    page = (tmp_path / "artifacts" / "lesson.html").read_text(encoding="utf-8")
    assert "rebuilt with" in page and scenes["s3"]["src"] in page
    assert "<title>Fractions &amp; more</title>" in page
    assert (tmp_path / "source" / "kit.tsx").read_text(encoding="utf-8") == "// saved kit"
    assert _no_staging_left(tmp_path)


@pytest.mark.asyncio
async def test_a_silent_lesson_gets_narration_for_every_scene(
    tmp_path: Path, tts: dict, builds: list
) -> None:
    _save_lesson(tmp_path, voiced=set())

    published, _ = await renarrate.rerecord(tmp_path, missing_only=True)

    assert tts["spoken"] == list(SCRIPT.values())
    assert published.missing == []
    assert renarrate.load_narration(tmp_path).missing == []  # what a reopened lesson reports


@pytest.mark.asyncio
async def test_a_retry_that_still_fails_keeps_the_original(
    tmp_path: Path, tts: dict, builds: list
) -> None:
    _save_lesson(tmp_path, voiced={"s1"})
    before = _files(tmp_path)
    tts["failing"] = {"Second idea.", "Third idea."}

    with pytest.raises(renarrate.RenarrateError, match="2 of 2 scenes"):
        await renarrate.rerecord(tmp_path, missing_only=True)

    assert _files(tmp_path) == before
    assert builds == []
    assert _no_staging_left(tmp_path)


@pytest.mark.asyncio
async def test_a_partly_successful_retry_keeps_what_it_recorded(
    tmp_path: Path, tts: dict, builds: list
) -> None:
    _save_lesson(tmp_path, voiced={"s1"})
    tts["failing"] = {"Third idea."}

    published, _ = await renarrate.rerecord(tmp_path, missing_only=True)

    assert published.missing == ["s3"]
    assert renarrate.load_narration(tmp_path).missing == ["s3"]


@pytest.mark.asyncio
async def test_full_rerecord_with_one_failing_scene_keeps_the_original_audio(
    tmp_path: Path, tts: dict, builds: list
) -> None:
    _save_lesson(tmp_path, voiced={"s1", "s2", "s3"})
    before = _files(tmp_path)
    tts["failing"] = {"Second idea."}

    with pytest.raises(renarrate.RenarrateError, match="1 of 3 scenes"):
        await renarrate.rerecord(tmp_path, missing_only=False)

    assert tts["spoken"] == list(SCRIPT.values())
    assert _files(tmp_path) == before
    assert _no_staging_left(tmp_path)


@pytest.mark.asyncio
async def test_full_rerecord_replaces_every_scene(tmp_path: Path, tts: dict, builds: list) -> None:
    _save_lesson(tmp_path, voiced={"s1", "s2", "s3"})

    await renarrate.rerecord(tmp_path, missing_only=False)

    scenes = read_voice((tmp_path / "source" / "voice.ts").read_text(encoding="utf-8"))
    assert all("TkVXLX" in entry["src"] for entry in scenes.values())  # every clip is NEW-*


@pytest.mark.asyncio
async def test_a_failed_rebuild_keeps_the_original(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, tts: dict
) -> None:
    _save_lesson(tmp_path, voiced=set())
    before = _files(tmp_path)

    async def broken_build(lesson: Path, bundle: Path):
        bundle.write_text("half", encoding="utf-8")
        return runtime.BuildResult(False, "validate", ["frame 12 threw"])

    monkeypatch.setattr(renarrate, "build_lesson", broken_build)

    with pytest.raises(renarrate.RenarrateError, match="frame 12 threw"):
        await renarrate.rerecord(tmp_path, missing_only=True)

    assert _files(tmp_path) == before
    assert _no_staging_left(tmp_path)


@pytest.mark.asyncio
async def test_a_cancelled_rerecord_leaves_no_half_written_lesson(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, tts: dict
) -> None:
    _save_lesson(tmp_path, voiced=set())
    before = _files(tmp_path)
    started = asyncio.Event()

    async def slow_build(lesson: Path, bundle: Path):
        bundle.write_text("partial", encoding="utf-8")
        started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(renarrate, "build_lesson", slow_build)
    task = asyncio.create_task(renarrate.rerecord(tmp_path, missing_only=True))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert _files(tmp_path) == before
    assert _no_staging_left(tmp_path)


@pytest.fixture
def lesson_api(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """The narration router as mounted for a signed-in user, over an isolated workspace."""
    from fastapi import Depends, FastAPI

    from deeptutor.api.routers import auth as auth_router
    from deeptutor.api.routers import video_lessons
    from deeptutor.multi_user import paths as multi_user_paths

    admin_root = tmp_path / "data"
    monkeypatch.setattr(multi_user_paths, "ADMIN_WORKSPACE_ROOT", admin_root)
    monkeypatch.setattr(multi_user_paths, "USERS_ROOT", admin_root / "users")
    monkeypatch.setattr(multi_user_paths, "_path_services", {})
    monkeypatch.setattr(auth_router, "AUTH_ENABLED", False)
    app = FastAPI()
    app.include_router(
        video_lessons.router,
        prefix="/api/video-lessons",
        dependencies=[Depends(auth_router.require_auth)],
    )
    lessons = PathService(workspace_root=admin_root).get_agent_dir("video_lesson")
    return app, lessons


@pytest.mark.asyncio
async def test_api_rejects_a_second_recording_of_the_same_lesson(
    lesson_api, tts: dict, builds: list
) -> None:
    import httpx

    app, lessons = lesson_api
    _save_lesson(lessons / "turn-1", voiced=set())
    tts["gate"] = asyncio.Event()
    url = "/api/video-lessons/turn-1/narration"

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        first = asyncio.create_task(client.post(url, json={"scope": "all"}))
        while not tts["spoken"]:
            await asyncio.sleep(0.01)

        second = await client.post(url, json={"scope": "missing"})
        running = await client.get(url)
        tts["gate"].set()
        finished = await first
        after = await client.get(url)

    assert second.status_code == 409
    assert running.json()["recording"] is True
    assert finished.status_code == 200
    assert finished.json()["missing"] == [] and finished.json()["duration_seconds"] == 10
    assert after.json() == {**finished.json(), "duration_seconds": None}
    assert tts["spoken"] == list(SCRIPT.values())  # recorded once


@pytest.mark.asyncio
async def test_api_reports_saved_narration_and_its_voice(lesson_api) -> None:
    import httpx

    app, lessons = lesson_api
    _save_lesson(lessons / "turn-1", voiced={"s1"})

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        status = (await client.get("/api/video-lessons/turn-1/narration")).json()
        unknown = await client.get("/api/video-lessons/turn-9/narration")

    assert status["available"] is True and status["recording"] is False
    assert (status["scenes"], status["missing"]) == (3, ["s2", "s3"])
    assert status["voice"]["provider"]
    assert unknown.status_code == 404


@pytest.mark.asyncio
async def test_api_offers_nothing_for_lessons_saved_without_narration(
    lesson_api, tts: dict, builds: list
) -> None:
    import httpx

    app, lessons = lesson_api
    _save_lesson(lessons / "turn-1", voiced=set())
    (lessons / "turn-1" / "source" / "voice.ts").unlink()

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        status = (await client.get("/api/video-lessons/turn-1/narration")).json()
        attempt = await client.post(
            "/api/video-lessons/turn-1/narration", json={"scope": "missing"}
        )

    assert status == {
        "available": False,
        "recording": False,
        "scenes": 0,
        "missing": [],
        "voice": None,
        "duration_seconds": None,
    }
    assert attempt.status_code == 409
    assert tts["spoken"] == []


@pytest.mark.asyncio
async def test_api_reports_a_failed_recording_without_touching_the_lesson(
    lesson_api, tts: dict, builds: list
) -> None:
    import httpx

    app, lessons = lesson_api
    _save_lesson(lessons / "turn-1", voiced={"s1", "s2", "s3"})
    before = _files(lessons / "turn-1")
    tts["failing"] = {"Third idea."}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        failed = await client.post("/api/video-lessons/turn-1/narration", json={"scope": "all"})
        status = (await client.get("/api/video-lessons/turn-1/narration")).json()

    assert failed.status_code == 502
    assert "unchanged" in failed.json()["detail"]
    assert status["recording"] is False
    assert _files(lessons / "turn-1") == before
