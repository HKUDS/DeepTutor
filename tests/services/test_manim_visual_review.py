from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from deeptutor.agents.math_animator import visual_review


@pytest.mark.asyncio
@pytest.mark.parametrize("use_runtime", [True, False])
async def test_video_review_launches_tools_in_renderer_environment(
    tmp_path, monkeypatch, use_runtime
):
    env = {"PATH": str(tmp_path)} if use_runtime else None
    monkeypatch.setattr(visual_review.shutil, "which", lambda name, **_: str(tmp_path / name))
    calls = []

    async def launch(executable, *args, **kwargs):
        calls.append((executable, kwargs["env"]))
        process = AsyncMock(returncode=0)
        process.communicate.return_value = (b"0", b"")
        if Path(executable).name == "ffmpeg":
            Path(args[-1]).touch()
        return process

    monkeypatch.setattr(visual_review.asyncio, "create_subprocess_exec", launch)
    video = tmp_path / "test.mp4"
    video.touch()
    service = visual_review.VisualReviewService("test", output_dir=tmp_path, env=env)
    assert len(await service._extract_video_frames(video)) == 1
    assert calls == [
        (str(tmp_path / tool) if use_runtime else tool, env) for tool in ("ffprobe", "ffmpeg")
    ]
