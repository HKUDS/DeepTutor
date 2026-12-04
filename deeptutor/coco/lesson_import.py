"""Import one lesson from the web page instead of the PowerShell manual.

The page runs the same tools as the manual (``coco/tools/*.py``), one step at
a time, as subprocesses of the server, and shows their output live. Nothing
here re-implements a step; this module only

* finds the lessons under ``<资料根目录>/剧情主题`` and what each already has,
* turns (lesson, step, options) into the argv of the matching tool, and
* runs one job at a time and keeps its output for the page to poll.

Folders and parameters come from ``lesson_options`` (set on the page).
"""

from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass, field
import json
import os
from pathlib import Path
import sys
import time
from typing import Any
from uuid import uuid4

from deeptutor.coco.lesson_options import (
    LESSON_DIR_RE,
    REPO_ROOT,
    Lesson,
    LessonOptions,
    Settings,
    card_images,
    default_options,
    effective_options,
    parse_lesson,
    split_list,
    teacher_dirs,
    textbook_items,
    textbook_sources,
    voice_names,
)
from deeptutor.coco.lesson_steps import Library, load_runs, record_run, step_states

MAX_LOG_LINES = 4000
STEPS = ("notes", "teacher", "kb", "videos", "grant", "practice")

__all__ = ["Lesson", "Settings", "parse_lesson"]


def notes_dir(lesson: Lesson, grade: str = "") -> Path:
    """DeepTutor's own copy of the lesson (教学版, 整理稿, 时间轴), filed under
    the grade it is imported as."""
    return REPO_ROOT / "data" / "coco" / "lessons" / (grade or lesson.grade) / lesson.name


def kb_raw_dir(kb_name: str) -> Path:
    return REPO_ROOT / "data" / "knowledge_bases" / kb_name / "raw"


def _count(directory: Path, pattern: str) -> int:
    return sum(1 for p in directory.glob(pattern) if p.is_file()) if directory.is_dir() else 0


def _rendered(notes: Path) -> int:
    count = 0
    for timeline in (notes / "timeline").glob("*.json"):
        try:
            count += json.loads(timeline.read_text(encoding="utf-8-sig")).get("video") is not None
        except (OSError, ValueError):
            continue
    return count


def lesson_status(
    settings: Settings,
    lesson: Lesson,
    kb_name: str,
    runs: dict[str, Any] | None = None,
    library: Library = Library(),
) -> dict[str, Any]:
    options = effective_options(settings, lesson)
    src, notes = Path(options.source_dir), notes_dir(lesson, options.grade)
    practice_csv = Path(options.practice_dir) / f"{lesson.name}-课后练习.csv"
    rendered = _rendered(notes)
    sheets = _count(src, "讲解总表-第*集-*.md")
    extras = (src / "额外视频.json").is_file()
    return {
        "key": lesson.key,
        "grade": lesson.grade,
        "name": lesson.name,
        "options": asdict(options),
        "defaults": asdict(default_options(settings, lesson)),
        "has_teacher_png": bool(teacher_dirs(options)),
        "has_textbook": bool(textbook_sources(options)),
        # Without 讲解总表 or 额外视频 there are no videos: steps 1, 4, 5 do not apply.
        "has_video": bool(sheets or extras),
        "material_labels": material_labels(options),
        "practice_sources": practice_sources(options),
        "has_card_png": bool(card_images(options)),
        "sheets": sheets,
        "extras": extras,
        "notes": _count(notes / "notes", "*.md"),
        "materials": _count(notes / "materials", "*.md"),
        "videos_ready": rendered,
        "in_kb": _count(kb_raw_dir(kb_name) / lesson.name, "*"),
        "steps": step_states(
            lesson.key,
            notes,
            kb_raw_dir(kb_name) / lesson.name,
            practice_csv,
            load_runs() if runs is None else runs,
            folder=options.folder,
            learner=options.learner,
            rendered=rendered,
            library=library,
            has_video=bool(sheets or extras),
            expected_materials=expected_materials(lesson, options),
        ),
    }


def material_labels(options: LessonOptions) -> list[str]:
    """Names of the 整理稿 step 2 produces: 教师版, 教材版, 练习册, 知识卡 …"""
    labels = ["教师版"] if teacher_dirs(options) else []
    labels += [label for label, _ in textbook_items(options)]
    labels += ["知识卡"] if card_images(options) else []
    return labels


def expected_materials(lesson: Lesson, options: LessonOptions) -> list[str]:
    """File names step 2 produces with these options."""
    return [f"{lesson.name}-{label}.md" for label in material_labels(options)]


def practice_sources(options: LessonOptions) -> list[str]:
    """整理稿 the practice questions come from; automatic when not chosen."""
    chosen = split_list(options.practice_from)
    if chosen:
        return chosen
    if teacher_dirs(options):
        return ["教师版"]
    return [label for label in material_labels(options) if "练习" in label]


def has_video(options: LessonOptions) -> bool:
    src = Path(options.source_dir)
    return bool(_count(src, "讲解总表-第*集-*.md")) or (src / "额外视频.json").is_file()


def list_lessons(
    settings: Settings, kb_name: str, library: Library = Library()
) -> list[dict[str, Any]]:
    """Every lesson folder with its status; ``library`` lets the video steps
    be checked against the reading library (see ``lesson_steps.read_library``)."""
    root = settings.douyin_root / "剧情主题"
    if not root.is_dir():
        raise FileNotFoundError(f"资料根目录下找不到「剧情主题」：{root}。请在上面选择资料根目录")
    runs = load_runs()
    return [
        lesson_status(settings, parse_lesson(d.name), kb_name, runs, library)
        for d in sorted(root.iterdir())
        if d.is_dir() and LESSON_DIR_RE.match(d.name)
    ]


def all_voices(settings: Settings) -> list[str]:
    roots = {settings.douyin_root / "配音"} | {
        Path(v["voice_root"]) for v in settings.lessons.values() if v.get("voice_root")
    }
    return sorted({name for root in roots for name in voice_names(root)})


# -- steps ----------------------------------------------------------------
def _tool(name: str) -> list[str]:
    return [sys.executable, "-X", "utf8", str(REPO_ROOT / "coco" / "tools" / name)]


def _notes_command(lesson: Lesson, options: LessonOptions) -> list[str]:
    cmd = [*_tool("build_lesson_notes.py"), "--lesson-dir", options.source_dir]
    if options.grade != lesson.grade:
        cmd += ["--grade", options.grade]
    cmd += ["--voice-root", options.voice_root, "--video-dir", options.video_dir]
    if options.voice:
        cmd += ["--voice-name", options.voice]
    if options.tsx_dir:
        cmd += ["--tsx-dir", options.tsx_dir]
    if options.skip_missing_voice:
        cmd.append("--skip-missing-voice")
    return cmd


def _teacher_commands(lesson: Lesson, options: LessonOptions, force: bool) -> list[list[str]]:
    materials = notes_dir(lesson, options.grade) / "materials"
    # Already organized (and maybe hand-checked) ones are skipped unless forced.
    tail = ["--out-dir", str(materials), "--force" if force else "--skip-existing"]
    digitize = _tool("digitize_materials.py")
    commands = []
    folders = teacher_dirs(options)
    if folders:
        commands.append(
            [*digitize, "--source", *folders, "--title", f"{lesson.name}-教师版"]
            + ["--kind", "讲义", *tail]
        )
    for label, source in textbook_items(options):
        commands.append(
            [*digitize, "--source", source, "--title", f"{lesson.name}-{label}"]
            + ["--kind", "讲义", *tail]
        )
    cards = card_images(options)
    if cards:
        commands.append(
            [*digitize, "--source", *cards, "--title", f"{lesson.name}-知识卡"]
            + ["--kind", "知识卡", *tail]
        )
    if not commands:
        raise FileNotFoundError(
            "没有可整理的资料：教师版、教材、知识卡图片都没找到，请在导入参数里填写"
        )
    return commands


def step_commands(
    step: str, lesson: Lesson, options: LessonOptions, kb_name: str, force: bool = False
) -> list[list[str]]:
    """The tool invocations for one step, as in the manual."""
    notes = notes_dir(lesson, options.grade)
    if step == "notes":
        if not Path(options.source_dir).is_dir():
            raise FileNotFoundError(f"找不到课程目录 {options.source_dir}")
        return [_notes_command(lesson, options)]
    if step == "teacher":
        return _teacher_commands(lesson, options, force)
    if step == "kb":
        return [
            [*_tool("update_kb.py"), "--kb", kb_name, "--lessons-root", str(notes.parent)]
            + ["--lesson", lesson.name]
        ]
    if step == "videos":
        return [
            [*_tool("import_videos.py"), "--lesson-dir", str(notes)]
            + ["--video-dir", options.video_dir, "--folder", options.folder]
        ]
    if step == "grant":
        return [[*_tool("grant_lesson.py"), "--folder", options.folder, "--user", options.learner]]
    if step == "practice":
        sources = practice_sources(options)
        if not sources:
            raise ValueError(
                "没有教师版，也没有名字里带「练习」的教材资料：请在导入参数的「练习题来源」里选"
            )
        return [
            [
                *_tool("build_practice.py"),
                "--lesson-dir",
                str(notes),
                "--out-dir",
                options.practice_dir,
                "--from",
                *sources,
            ]
        ]
    raise ValueError(f"未知步骤：{step}")


# -- jobs -----------------------------------------------------------------
@dataclass
class Job:
    job_id: str
    lesson: str
    step: str
    kb: str = ""
    state: str = "running"  # running | done | failed
    lines: list[str] = field(default_factory=list)
    dropped: int = 0  # lines trimmed from the front; positions stay absolute
    started: float = field(default_factory=time.time)
    finished: float | None = None

    def add(self, line: str) -> None:
        self.lines.append(line)
        extra = len(self.lines) - MAX_LOG_LINES
        if extra > 0:
            del self.lines[:extra]
            self.dropped += extra

    def view(self, since: int = 0) -> dict[str, Any]:
        """Lines from absolute position ``since``; ``next`` is the one to ask for next."""
        return {
            "job_id": self.job_id,
            "lesson": self.lesson,
            "step": self.step,
            "kb": self.kb,
            "state": self.state,
            "lines": self.lines[max(0, since - self.dropped) :],
            "next": self.dropped + len(self.lines),
            "started": self.started,
            "finished": self.finished,
        }


class JobBusy(RuntimeError):
    pass


_jobs: dict[str, Job] = {}
_current: Job | None = None
# The loop keeps only weak references to tasks; hold them until they finish.
_tasks: set[asyncio.Task[None]] = set()


def get_job(job_id: str) -> Job | None:
    return _jobs.get(job_id)


def current_job() -> Job | None:
    return _current if _current is not None and _current.state == "running" else None


def _child_env(settings: Settings) -> dict[str, str]:
    env = dict(os.environ)
    env["DEEPTUTOR_HOME"] = str(REPO_ROOT)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    if settings.extra_path:
        env["PATH"] = settings.extra_path + os.pathsep + env.get("PATH", "")
    return env


def _keep(line: str) -> bool:
    # tqdm progress bars from the indexer are noise on the page.
    return bool(line.strip()) and "mmindex" not in line and "it/s]" not in line


async def _stream(process: asyncio.subprocess.Process, job: Job) -> None:
    """Copy output to the job line by line. Reads fixed chunks: progress bars
    redraw with ``\r`` and no newline, which would overflow a line reader."""
    assert process.stdout is not None
    pending = ""
    while chunk := await process.stdout.read(65536):
        pending += chunk.decode("utf-8", errors="replace").replace("\r", "\n")
        *complete, pending = pending.split("\n")
        for line in complete:
            if _keep(line):
                job.add(line.rstrip())
    if _keep(pending):
        job.add(pending.rstrip())


async def _run_one(argv: list[str], env: dict[str, str], job: Job) -> int:
    process = await asyncio.create_subprocess_exec(  # nosec B603 - argv built from fixed tools
        *argv,
        cwd=str(REPO_ROOT),
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    try:
        await _stream(process, job)
        return await process.wait()
    except BaseException:
        # Never leave an orphan running once the job is reported as over.
        if process.returncode is None:
            process.kill()
            await process.wait()
        raise


async def _run_job(job: Job, commands: list[list[str]], env: dict[str, str]) -> None:
    global _current
    try:
        for argv in commands:
            job.add(f"$ {Path(argv[3]).name} " + " ".join(argv[4:]))
            code = await _run_one(argv, env, job)
            if code != 0:
                job.add(f"✗ 失败（退出码 {code}），后面的命令没有运行")
                job.state = "failed"
                return
        job.state = "done"
    except Exception as exc:  # surfaced on the page, never swallowed
        job.add(f"✗ 运行出错：{exc}")
        job.state = "failed"
    finally:
        job.finished = time.time()
        record_run(job.lesson, job.step, job.state == "done", job.finished)
        if _current is job:
            _current = None


def start_job(
    lesson: Lesson, step: str, commands: list[list[str]], settings: Settings, kb: str = ""
) -> Job:
    global _current
    if current_job() is not None:
        raise JobBusy(f"「{_current.lesson}」的「{_current.step}」还在运行")  # type: ignore[union-attr]
    job = Job(uuid4().hex[:12], lesson.key, step, kb)
    _jobs[job.job_id] = job
    for old in sorted(_jobs.values(), key=lambda j: j.started)[:-20]:
        _jobs.pop(old.job_id, None)
    _current = job
    task = asyncio.get_running_loop().create_task(_run_job(job, commands, _child_env(settings)))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return job
