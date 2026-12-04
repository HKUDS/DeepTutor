"""Folders and parameters of the lesson-import page.

Nothing is fixed in code: the material root (douYinGZ) and every per-lesson
folder or name can be set on the page. Each option has a default derived from
the douYinGZ layout; only the values the user changed are saved, so a lesson
keeps following the defaults wherever it was not edited.

Saved in ``workspace/coco/lesson_import.json`` of the admin::

    {"douyin_root": "D:/.../douYinGZ", "extra_path": "C:/.../ffmpeg",
     "lessons": {"四年级-Q10相遇问题II": {"voice": "行程问题II"}}}
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields, replace
import json
import os
from pathlib import Path
import re
import string
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
SETTINGS_NAME = "lesson_import.json"
LESSON_DIR_RE = re.compile(r"^(.+?年级)-(.+)$")
DEFAULT_LEARNER = "coco"
# The lesson folder itself, and one level down (lessons that merge two
# lectures keep each lecture's images in its own sub-folder).
DEFAULT_CARD_PATTERNS = "知识卡*.png;*知识点*.png;*/知识卡*.png;*/*知识点*.png"
# Options that must name an existing folder, and those that may not exist yet.
EXISTING_DIRS = ("source_dir", "voice_root")
OPTIONAL_DIRS = ("video_dir", "tsx_dir", "practice_dir")


@dataclass(frozen=True)
class Lesson:
    grade: str
    name: str

    @property
    def key(self) -> str:
        return f"{self.grade}-{self.name}"


@dataclass(frozen=True)
class Settings:
    douyin_root: Path
    extra_path: str = ""
    lessons: dict[str, dict[str, Any]] = field(default_factory=dict)


@dataclass(frozen=True)
class LessonOptions:
    grade: str  # grade it is imported under (the folder name may say otherwise)
    source_dir: str  # the lesson folder (讲解总表, 教师版png, …)
    voice: str  # name used in 配音/<voice>-第N集-… ("" = lesson name)
    voice_root: str  # 配音
    video_dir: str  # rendered MP4s
    tsx_dir: str  # remotion/src/lNN with EpN.tsx
    skip_missing_voice: bool  # leave out episodes not voiced yet
    teacher_dir: str  # 教师版 folders or files (png/jpg/pdf), ";"-separated
    textbook_dir: str  # 教材版 folders or files; only when there is no 教师版
    card_patterns: str  # knowledge-card images under the lesson folder, ";"-separated
    folder: str  # reading-library folder title
    learner: str  # account the lesson is granted to
    practice_dir: str  # where the practice csv goes
    # 整理稿 names the practice questions come from ("练习册;拓展题");
    # "" = automatic: 教师版 if there is one, else those named 练习…
    practice_from: str


def parse_lesson(key: str) -> Lesson:
    match = LESSON_DIR_RE.match(key)
    if not match or "/" in key or "\\" in key or ".." in key:
        raise ValueError(f"课程目录名应形如「四年级-Q11平均数II」：{key}")
    return Lesson(match.group(1), match.group(2))


def lecture_number(name: str) -> int | None:
    """``Q05长方形数表`` -> 5, ``08加乘原理综合`` -> 8, ``X0910…`` -> 910."""
    digits = lecture_digits(name)
    return int(digits) if digits else None


def lecture_digits(name: str) -> str:
    """The lecture code as written: ``X0203三角形`` -> ``0203``."""
    match = re.match(r"[A-Z]?(\d+)", name)
    return match.group(1) if match else ""


def split_list(value: str) -> list[str]:
    return [part.strip() for part in value.split(";") if part.strip()]


# -- settings file ----------------------------------------------------------
def settings_path() -> Path:
    from deeptutor.coco.store import db_path
    from deeptutor.multi_user.paths import get_admin_path_service

    return db_path(get_admin_path_service()).parent / SETTINGS_NAME


def _read(path: Path) -> dict[str, Any]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def _write(path: Path, raw: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")


def load_settings(path: Path | None = None) -> Settings:
    raw = _read(path or settings_path())
    root = raw.get("douyin_root") or str(REPO_ROOT.parent / "douYinGZ")
    lessons = {
        str(k): dict(v) for k, v in (raw.get("lessons") or {}).items() if isinstance(v, dict)
    }
    # Older file: only remembered voice names.
    for key, voice in (raw.get("voices") or {}).items():
        lessons.setdefault(str(key), {}).setdefault("voice", str(voice))
    return Settings(Path(root), str(raw.get("extra_path") or ""), lessons)


def save_global(douyin_root: str, extra_path: str, path: Path | None = None) -> Settings:
    root = Path(douyin_root.strip())
    if not root.is_absolute() or not (root / "剧情主题").is_dir():
        raise ValueError(f"资料根目录下要有「剧情主题」文件夹：{douyin_root}")
    extra = extra_path.strip()
    if extra and not Path(extra).is_dir():
        raise ValueError(f"找不到 ffmpeg 目录：{extra}")
    path = path or settings_path()
    _write(path, {**_read(path), "douyin_root": str(root), "extra_path": extra})
    return load_settings(path)


# -- per-lesson options -----------------------------------------------------
def voice_names(voice_root: Path) -> list[str]:
    """Names in ``配音/<name>-第1集-…`` folders."""
    if not voice_root.is_dir():
        return []
    names = {d.name.split("-第1集", 1)[0] for d in voice_root.glob("*-第1集*") if d.is_dir()}
    return sorted(names)


def suggest_voice(lesson: Lesson, voices: list[str]) -> str:
    matches = [v for v in voices if v in lesson.name]
    return max(matches, key=len) if matches else ""


def _default_tsx(root: Path, name: str) -> str:
    digits = lecture_digits(name)
    if not digits:
        return ""
    src = root / "remotion" / "src"
    written = src / f"l{digits}"  # l0203
    return str(written if written.is_dir() else src / f"l{int(digits)}")


def _default_textbook(source: Path, teacher: str) -> str:
    """教材版 only when the lesson has no 教师版: the two hold the same problems,
    and 教师版 also has the answers and explanations."""
    if material_sources(teacher):
        return ""
    own = source / "教材版png"
    return str(own) if own.is_dir() else ""


def _default_teacher_dirs(source: Path) -> str:
    own = source / "教师版png"
    if own.is_dir():
        return str(own)
    nested = sorted(d for d in source.glob("*/教师版png") if d.is_dir())
    return ";".join(str(d) for d in nested) or str(own)


def default_options(settings: Settings, lesson: Lesson, grade: str = "") -> LessonOptions:
    root = settings.douyin_root
    source = root / "剧情主题" / lesson.key
    voice_root = root / "配音"
    grade = grade or lesson.grade
    teacher = _default_teacher_dirs(source)
    return LessonOptions(
        grade=grade,
        source_dir=str(source),
        voice=suggest_voice(lesson, voice_names(voice_root)),
        voice_root=str(voice_root),
        video_dir=str(root / "remotion" / "out" / lesson.key),
        tsx_dir=_default_tsx(root, lesson.name),
        skip_missing_voice=True,
        teacher_dir=teacher,
        textbook_dir=_default_textbook(source, teacher),
        card_patterns=DEFAULT_CARD_PATTERNS,
        folder=f"{grade}·{lesson.name}",
        learner=DEFAULT_LEARNER,
        practice_dir=str(REPO_ROOT / "data" / "coco" / "练习题"),
        practice_from="",
    )


def effective_options(settings: Settings, lesson: Lesson) -> LessonOptions:
    saved = settings.lessons.get(lesson.key, {})
    known = {f.name for f in fields(LessonOptions)}
    # Defaults that name the grade (the library folder) follow a changed grade.
    defaults = default_options(settings, lesson, str(saved.get("grade") or ""))
    return replace(defaults, **{k: v for k, v in saved.items() if k in known})


def _check_name(label: str, value: str) -> None:
    if not value.strip() or any(c in value for c in '/\\:*?"<>|') or ".." in value:
        raise ValueError(f"{label}不合法：{value!r}")


def validate_options(lesson: Lesson, options: LessonOptions, learners: list[str]) -> None:
    for name in EXISTING_DIRS + OPTIONAL_DIRS:
        value = getattr(options, name)
        if name == "tsx_dir" and not value:
            continue
        if not Path(value).is_absolute():
            raise ValueError(f"{name} 要写完整路径（如 D:\\…）：{value}")
    for name in EXISTING_DIRS:
        if not Path(getattr(options, name)).is_dir():
            raise ValueError(f"找不到文件夹：{getattr(options, name)}")
    if Path(options.source_dir).name != lesson.key:
        raise ValueError(f"课程目录的文件夹名要是「{lesson.key}」：{options.source_dir}")
    for label, value in (("教师版", options.teacher_dir), ("教材", options.textbook_dir)):
        for item in split_list(value):
            if not Path(item).is_absolute():
                raise ValueError(f"{label}资料要写完整路径：{item}")
    _check_name("年级", options.grade)
    if options.voice:
        _check_name("配音名", options.voice)
    _check_name("资料库文件夹名", options.folder)
    for name in split_list(options.practice_from):
        _check_name("练习题来源", name)
    for pattern in split_list(options.card_patterns):
        if any(c in pattern for c in "\\:") or ".." in pattern or pattern.startswith("/"):
            raise ValueError(
                f"知识卡图片写课程目录里的文件名样式（如 知识卡*.png、*/知识卡*.png）：{pattern}"
            )
    if options.learner not in learners:
        raise ValueError(f"没有学生账号「{options.learner}」")


def options_from(base: LessonOptions, changes: dict[str, Any]) -> LessonOptions:
    known = {f.name: f for f in fields(LessonOptions)}
    picked: dict[str, Any] = {}
    for key, value in changes.items():
        if key not in known:
            continue
        if key == "skip_missing_voice":
            picked[key] = bool(value)
        else:
            picked[key] = str(value or "").strip()
    return replace(base, **picked)


def apply_changes(
    settings: Settings, lesson: Lesson, base: LessonOptions, changes: dict[str, Any]
) -> LessonOptions:
    """``base`` with the page's changes; a folder name still at its default
    follows a changed grade (三年级·X0203三角形 -> 四年级·X0203三角形)."""
    updated = options_from(base, changes)
    old_default = default_options(settings, lesson, base.grade).folder
    if updated.grade != base.grade and updated.folder == old_default:
        updated = replace(updated, folder=default_options(settings, lesson, updated.grade).folder)
    return updated


def save_lesson_options(
    settings: Settings, lesson: Lesson, options: LessonOptions, path: Path | None = None
) -> None:
    """Keep only the values that differ from the defaults."""
    # Grade-dependent defaults (folder name) follow the chosen grade; the
    # grade itself is compared with the one in the folder name.
    defaults = {**asdict(default_options(settings, lesson, options.grade)), "grade": lesson.grade}
    changed = {k: v for k, v in asdict(options).items() if defaults.get(k) != v}
    path = path or settings_path()
    raw = _read(path)
    lessons = dict(raw.get("lessons") or {})
    for key, voice in (raw.pop("voices", None) or {}).items():  # older file layout
        lessons.setdefault(str(key), {}).setdefault("voice", str(voice))
    if changed:
        lessons[lesson.key] = changed
    else:
        lessons.pop(lesson.key, None)
    _write(path, {**raw, "lessons": lessons})


def card_images(options: LessonOptions) -> list[str]:
    src = Path(options.source_dir)
    found: set[Path] = set()
    for pattern in split_list(options.card_patterns):
        found.update(p for p in src.glob(pattern) if p.is_file())
    return [str(p) for p in sorted(found)]


MATERIAL_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp", ".pdf"})


def material_sources(value: str) -> list[str]:
    """Existing folders, and png/jpg/pdf files, from a ";"-separated list."""
    found = []
    for item in split_list(value):
        path = Path(item)
        if path.is_dir() or (path.is_file() and path.suffix.lower() in MATERIAL_SUFFIXES):
            found.append(item)
    return found


def teacher_dirs(options: LessonOptions) -> list[str]:
    return material_sources(options.teacher_dir)


def textbook_sources(options: LessonOptions) -> list[str]:
    return material_sources(options.textbook_dir)


def material_label(source: str) -> str:
    """Name of the 整理稿 one 教材 item becomes: ``教材版png`` -> 教材版,
    ``要导入-拓展题png`` -> 拓展题, ``第3讲-数形结合-练习册.pdf`` -> 练习册."""
    path = Path(source)
    name = path.stem if path.is_file() else path.name
    name = name.rsplit("-", 1)[-1] if path.is_file() else name.split("-", 1)[-1]
    for tail in ("png", "PNG", "图片", "_"):
        name = name.removesuffix(tail)
    return name.strip(" _-") or "教材"


def textbook_items(options: LessonOptions) -> list[tuple[str, str]]:
    """(label, source) per 教材 item, each organized into its own 整理稿, so
    adding an item later only organizes the new one."""
    items: list[tuple[str, str]] = []
    used: set[str] = set()
    for source in textbook_sources(options):
        label = material_label(source)
        unique, n = label, 2
        while unique in used:
            unique, n = f"{label}{n}", n + 1
        used.add(unique)
        items.append((unique, source))
    return items


# -- folder browser ---------------------------------------------------------
def browse(path: str, files: bool = False) -> dict[str, Any]:
    """Sub-folders of ``path`` (drives when empty), for the folder picker; with
    ``files``, also its png/jpg/pdf files.

    Only names are returned, never file contents.
    """
    if not path.strip():
        if os.name == "nt":
            drives = [f"{d}:\\" for d in string.ascii_uppercase if Path(f"{d}:\\").exists()]
        else:
            drives = ["/"]
        return {"path": "", "parent": None, "dirs": drives, "files": []}
    folder = Path(path.strip())
    if not folder.is_absolute() or not folder.is_dir():
        raise ValueError(f"不是文件夹：{path}")
    try:
        entries = sorted(
            (c for c in folder.iterdir() if not c.name.startswith(".")),
            key=lambda c: c.name.lower(),
        )
        children = [c for c in entries if c.is_dir()]
        matched = [
            c for c in entries if files and c.is_file() and c.suffix.lower() in MATERIAL_SUFFIXES
        ]
    except OSError as exc:
        raise ValueError(f"打不开文件夹：{exc}") from exc
    parent = folder.parent
    return {
        "path": str(folder),
        "parent": "" if parent == folder else str(parent),
        "dirs": [str(c) for c in children],
        "files": [str(c) for c in matched],
    }
