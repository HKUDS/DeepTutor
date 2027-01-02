"""Record a saved video lesson's narration again, without rewriting the lesson.

A lesson keeps its script beside its page: ``source/Lesson.tsx`` (the animation) and
``source/voice.ts`` (each scene's narration text, length, captions and inline audio).
Re-recording speaks that script with the voice selected in Settings, recompiles the
unchanged animation against the new audio so captions and scene lengths follow it, and
only then publishes. The build happens in a private staging directory beside the lesson;
whatever fails or is cancelled before publishing, the playable lesson is untouched.

Publishing replaces ``artifacts/lesson.html`` in one step, then ``source/voice.ts``. The
page goes first because it is what learners play: should the process die between the
two, the page already carries the new audio and the stale voice data at worst reports a
scene as missing, which a retry records again; it never claims audio the page lacks.

Retrying only the missing scenes publishes whatever was recorded, even if some scenes
fail again: every scene keeps its captions and timing either way, exactly like a lesson
whose narration partly failed at generation. A full re-record replaces every scene's
voice, so it publishes only when every scene was recorded.
"""

from __future__ import annotations

from dataclasses import dataclass
from html import unescape
from pathlib import Path
import re
import shutil
import tempfile

from deeptutor.agents.video_lesson.narration import (
    NarrationLine,
    NarrationUnavailable,
    read_voice,
    record,
    voice_entry,
    voice_source,
)
from deeptutor.agents.video_lesson.runtime import (
    KIT_FILES,
    VideoLessonRuntimeError,
    build_lesson,
    write_page,
)
from deeptutor.services.file_io import atomic_replace, read_text

PAGE = Path("artifacts") / "lesson.html"
LESSON = Path("source") / "Lesson.tsx"
VOICE = Path("source") / "voice.ts"
_STAGE_PREFIX = ".narration-"
_TITLE = re.compile(r"<title>(.*?)</title>", re.S)
_LANG = re.compile(r'<html lang="([^"]*)"')


class LessonStateError(Exception):
    """The request does not apply to this lesson as it is saved."""


class RenarrateError(RuntimeError):
    """Recording or rebuilding failed; the saved lesson is unchanged."""


@dataclass
class SavedNarration:
    title: str
    language: str
    scenes: dict[str, dict]  # ``voice.ts`` entries in scene order

    @property
    def missing(self) -> list[str]:
        return [key for key, entry in self.scenes.items() if not entry.get("src")]


def load_narration(lesson_dir: Path) -> SavedNarration | None:
    """The lesson's saved script, or ``None`` when it was saved without one."""
    if not (lesson_dir / LESSON).is_file():
        return None
    try:
        scenes = read_voice(read_text(lesson_dir / VOICE))
        if scenes is None:
            return None
        # Title and language as the page was written; the head is the first few lines.
        with (lesson_dir / PAGE).open(encoding="utf-8") as page:
            head = page.read(4096)
    except (OSError, UnicodeDecodeError):
        return None
    title = _TITLE.search(head)
    lang = _LANG.search(head)
    return SavedNarration(
        title=unescape(title.group(1)) if title else "",
        language="zh" if lang and lang.group(1).startswith("zh") else "en",
        scenes=scenes,
    )


async def rerecord(lesson_dir: Path, *, missing_only: bool) -> tuple[SavedNarration, int]:
    """Record the missing scenes (or all of them) and publish the rebuilt lesson.

    Returns the published narration and the lesson's new playing time in seconds.
    """
    saved = load_narration(lesson_dir)
    if saved is None:
        raise LessonStateError(
            "This lesson was saved without its narration script, so it cannot be recorded again."
        )
    keys = saved.missing if missing_only else list(saved.scenes)
    if not keys:
        raise LessonStateError("Every scene of this lesson already has narration.")
    try:
        clips = await record(
            [NarrationLine(key, saved.scenes[key]["text"]) for key in keys], saved.language
        )
    except NarrationUnavailable as exc:
        raise RenarrateError(f"{exc} The lesson is unchanged.") from exc
    recorded = {key: voice_entry(clip) for key, clip in clips.items() if clip is not None}
    if not recorded or (not missing_only and len(recorded) < len(keys)):
        raise RenarrateError(
            f"{len(keys) - len(recorded)} of {len(keys)} scenes could not be recorded. "
            "The lesson is unchanged."
        )
    published = SavedNarration(saved.title, saved.language, {**saved.scenes, **recorded})
    seconds = await _publish(lesson_dir, published)
    return published, seconds


async def _publish(lesson_dir: Path, narration: SavedNarration) -> int:
    for stale in lesson_dir.glob(f"{_STAGE_PREFIX}*"):  # left by a run the process lost
        shutil.rmtree(stale, ignore_errors=True)
    stage = Path(tempfile.mkdtemp(prefix=_STAGE_PREFIX, dir=lesson_dir))
    try:
        source = stage / LESSON.parent
        source.mkdir()
        # The saved animation and the kit it was written against, never a newer kit.
        for name in {*KIT_FILES, LESSON.name} - {VOICE.name}:
            if (lesson_dir / LESSON.parent / name).is_file():
                shutil.copyfile(lesson_dir / LESSON.parent / name, source / name)
        (stage / VOICE).write_text(voice_source(narration.scenes), encoding="utf-8")
        try:
            build = await build_lesson(stage / LESSON, source / "player.js")
        except VideoLessonRuntimeError as exc:
            raise RenarrateError(f"{exc} The lesson is unchanged.") from exc
        if not build.ok:
            detail = "; ".join(build.errors[:2]) or build.stage
            raise RenarrateError(
                f"The lesson could not be rebuilt with the new narration ({detail}). "
                "It is unchanged."
            )
        write_page(
            source / "player.js", stage / PAGE, title=narration.title, language=narration.language
        )
        try:
            atomic_replace(stage / PAGE, lesson_dir / PAGE)
        except OSError as exc:  # e.g. a page locked open on Windows past the retries
            raise RenarrateError(
                f"The lesson could not be replaced ({exc}). It is unchanged."
            ) from exc
        atomic_replace(stage / VOICE, lesson_dir / VOICE)
        return build.seconds
    finally:
        shutil.rmtree(stage, ignore_errors=True)


__all__ = ["LessonStateError", "RenarrateError", "SavedNarration", "load_narration", "rerecord"]
