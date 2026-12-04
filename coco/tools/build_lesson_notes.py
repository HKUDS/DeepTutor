"""Build tutoring notes ("教学版") for one douYinGZ lesson.

The douYinGZ production sheets (讲解总表) mix teaching content with render,
audio and coordinate details. For AI tutoring we only want what the child
heard and saw, so this script combines:

* the voice ``timing.json`` of each episode (dialogue + per-clip times),
* the shot table rows of the 讲解总表 (what appeared on screen),
* the teaching-method and math-check sections of the 讲解总表,

and writes one Markdown note per episode (for the knowledge base) plus a
``timeline/*.json`` per episode with absolute video times for later
video-pause features. Each run fully regenerates the lesson's output folder.

Usage (from any directory)::

    python -X utf8 coco/tools/build_lesson_notes.py \
        --lesson-dir "D:/Peter2025/myCursor/douYinGZ/剧情主题/四年级-Q11平均数II"
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass, replace
import difflib
import json
import math
from pathlib import Path
import re
import sys
from typing import Callable

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUT_ROOT = REPO_ROOT / "data" / "coco" / "lessons"

FPS = 30
FADE_FRAMES = 10  # cross-fade overlap between clips (remotion l10/anim FADE)
PROMO_COVER_SECONDS = 2.5  # series/promo PROMO_COVER
PROMO_END_SECONDS = 4.0  # series/promo PROMO_END
FADE_COVER_SECONDS = 1.5  # l910/kit COVER_FRAMES

KEEP_HEADING_WORDS = (
    "讲法",
    "题目",
    "复核",
    "教学目标",
    "七集安排",
    "统一画法",
    "怎么讲",
    # Q10 template: 原题、答案、老师方法 / 线段图 / 算式链; summary 全讲主线 / 母题要点 / 分集
    "原题",
    "答案",
    "线段图",
    "算式链",
    "主线",
    "母题",
    "分集",
)
SPEAKER_NAMES = {"dad": "爸爸", "daughter": "女儿", "daughter_v2": "女儿", "mom": "妈妈"}
MATCH_THRESHOLD = 0.6
MIN_SUBSTRING_LEN = 4  # shorter lines ("对！") must match a cell exactly

_PUNCT_RE = re.compile(r"[\s，。！？、；：,.!?;:“”\"'「」『』（）()《》…—\-·*]+")
_LINK_RE = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
_ANIM_CODE_RE = re.compile(r"[ \t]*(?<![A-Za-z])(?:R|MP)#\d+(?:/(?:R|MP)#\d+)*")
# Pause cues sit anywhere in a line ("先暂停，画三列"), but "不用暂停" is not one.
_PAUSE_RE = re.compile(r"(?<!不用)(?<!不要)(?<!别)(?<!不)暂停")


@dataclass(frozen=True)
class Episode:
    number: int
    title: str
    sheet: Path
    timing: Path
    tsx: Path | None
    video: Path | None
    # Extra videos (额外视频.json) carry no 第N集 number: they are named by
    # title and listed before the numbered episodes, in manifest order.
    extra: bool = False
    order: int = 0

    @property
    def tag(self) -> str:
        """How notes refer to it: 第3集, or the title of an extra video."""
        return self.title if self.extra else f"第{self.number}集"

    @property
    def heading(self) -> str:
        return self.title if self.extra else f"第{self.number}集 · {self.title}"

    @property
    def stem(self) -> str:
        return self.title if self.extra else f"第{self.number}集-{self.title}"


@dataclass(frozen=True)
class Line:
    clip: str
    line: int
    speaker: str
    text: str
    start: float
    end: float
    visual: str


# ---------------------------------------------------------------- text utils


def read_text(path: Path) -> str:
    """Read UTF-8 text, tolerating a BOM written by Windows editors."""
    return path.read_text(encoding="utf-8-sig")


def normalize(text: str) -> str:
    """Strip punctuation, spaces and a leading ``爸爸：``-style speaker tag."""
    text = re.sub(r"^\s*(爸爸|女儿|妈妈)\s*[：:]", "", text)
    return _PUNCT_RE.sub("", text)


def clean_markdown(text: str) -> str:
    """Drop links to production files and animation codes like ``R#61``."""
    return _ANIM_CODE_RE.sub("", _LINK_RE.sub(r"\1", text)).strip()


def fmt_time(seconds: float) -> str:
    total = int(seconds)
    return f"{total // 60}:{total % 60:02d}"


def js_round(value: float) -> int:
    """JavaScript ``Math.round`` (halves round up), as Remotion uses."""
    return math.floor(value + 0.5)


def version_of(label: str) -> int:
    m = re.search(r"-v(\d+)$", label)
    return int(m.group(1)) if m else 0


def latest_version(
    paths: list[Path], label: Callable[[Path], str] = lambda p: p.stem
) -> Path | None:
    """Pick the path whose ``label`` ends with the highest ``-vN``."""
    return max(paths, key=lambda p: version_of(label(p))) if paths else None


def clip_sort_key(clip: str) -> tuple[int, str]:
    digits = re.sub(r"\D", "", clip)
    return (int(digits) if digits else 0, clip)


# ---------------------------------------------------------- video timeline


@dataclass(frozen=True)
class Wrapper:
    """How a remotion episode component lays out its cover and clips."""

    jsx: str  # the component tag rendered in EpN.tsx
    cover_seconds: float
    overlap_frames: int  # frames each clip overlaps its neighbour (cross-fade)
    end_seconds: float  # closing card after the last clip
    label: str  # shown in the run report


WRAPPERS = {
    "promo": Wrapper(
        "PromoEpisode", PROMO_COVER_SECONDS, FADE_FRAMES, PROMO_END_SECONDS, "片头2.5秒"
    ),
    "fade": Wrapper("FadeEpisode", FADE_COVER_SECONDS, FADE_FRAMES, 0.0, "片头1.5秒"),
    # l910/kit <Episode>: a plain <Series>, clips back to back (Q10 第1集).
    "series": Wrapper("Episode", FADE_COVER_SECONDS, 0, 0.0, "片头1.5秒·无过渡"),
}
NO_WRAPPER_LABEL = "无动画工程·相对时间"
# Older episodes (第8讲 基础篇…) render a bare <Series>: an optional cover of
# ``COVER_FRAMES = Math.round(N * G_FPS)``, then the clips back to back.
_PLAIN_SERIES_RE = re.compile(r"<\s*Series\b")
_COVER_FRAMES_RE = re.compile(r"COVER_FRAMES\s*=\s*Math\.round\(\s*([\d.]+)\s*\*")

Layout = str | Wrapper


def layout_spec(layout: Layout) -> Wrapper:
    return layout if isinstance(layout, Wrapper) else WRAPPERS[layout]


def plain_series(source: str) -> Wrapper:
    m = _COVER_FRAMES_RE.search(source)
    cover = float(m.group(1)) if m else 0.0
    label = f"片头{cover:g}秒·无过渡" if cover else "无片头·无过渡"
    return Wrapper("Series", cover, 0, 0.0, label)


def clip_offsets(durations: list[float], wrapper: Layout) -> list[float]:
    """Absolute start (seconds) of each clip in the rendered episode.

    Mirrors remotion ``PromoEpisode`` / ``FadeEpisode``: the first clip starts
    ``FADE`` frames before the cover ends and every clip overlaps the next by
    ``FADE`` frames. ``Episode`` (series) has no overlap.
    """
    spec = layout_spec(wrapper)
    start = js_round(spec.cover_seconds * FPS) - spec.overlap_frames
    offsets = []
    for duration in durations:
        offsets.append(start / FPS)
        start += js_round(duration * FPS) - spec.overlap_frames
    return offsets


def episode_frames(durations: list[float], wrapper: Layout) -> int:
    spec = layout_spec(wrapper)
    body = sum(js_round(d * FPS) for d in durations) - spec.overlap_frames * len(durations)
    return js_round(spec.cover_seconds * FPS) + body + js_round(spec.end_seconds * FPS)


def episode_wrapper(tsx: Path | None) -> Layout | None:
    """Detect the episode wrapper actually rendered (its JSX tag, not imports)."""
    if tsx is None or not tsx.exists():
        return None
    source = read_text(tsx)
    for name, spec in WRAPPERS.items():
        if re.search(rf"<\s*{spec.jsx}\b", source):
            return name
    if _PLAIN_SERIES_RE.search(source):
        return plain_series(source)
    return None


# ------------------------------------------------------- shot table parsing


def table_rows(markdown: str) -> list[list[str]]:
    rows = []
    for raw in markdown.splitlines():
        stripped = raw.strip()
        if not stripped.startswith("|") or re.match(r"^\|[\s\-|:]+\|?$", stripped):
            continue
        cells = re.split(r"(?<!\\)\|", stripped[1:-1] if stripped.endswith("|") else stripped[1:])
        rows.append([c.strip().replace("\\|", "|") for c in cells])
    return rows


def _match_score(target: str, cell: str) -> float:
    if not cell:
        return 0.0
    if target == cell:
        return 1.0
    # The contained side must be long too: a header cell "段" sits inside many lines.
    if min(len(target), len(cell)) >= MIN_SUBSTRING_LEN and (target in cell or cell in target):
        return 0.99
    return difflib.SequenceMatcher(None, target, cell).ratio()


def _best_visual(target: str, rows: list[list[str]]) -> tuple[float, str]:
    best_score, best_visual = 0.0, ""
    for row in rows:
        if len(row) < 3:
            continue
        score = max(_match_score(target, normalize(cell)) for cell in row[:-1])
        if score > best_score:
            best_score, best_visual = score, clean_markdown(row[-1])
    return best_score, best_visual


def find_visual(text: str, rows: list[list[str]], clip: str = "") -> str:
    """Return the 画面 cell of the shot-table row holding ``text``.

    Rows of the same clip (first cell ``C02`` / ``C02-03``) are preferred so
    lines repeated across clips ("对！") get their own clip's visual.
    """
    target = normalize(text)
    if not target:
        return ""
    if clip:
        same_clip = [r for r in rows if r and re.match(rf"^{re.escape(clip)}(\b|-)", r[0])]
        score, visual = _best_visual(target, same_clip)
        if score >= MATCH_THRESHOLD:
            return visual
    score, visual = _best_visual(target, rows)
    return visual if score >= MATCH_THRESHOLD else ""


SENTENCE_MARK = re.compile(r"第\s*(\d+)(?:\s*[–\-~～]\s*(\d+))?\s*句\s*[：:]")


def _split_by_sentence(cell: str) -> dict[int, str]:
    """``前置。第 3 句：甲。第 4–5 句：乙`` -> {1: 前置。, 3: 甲。, 4: 乙, 5: 乙}."""
    marks = list(SENTENCE_MARK.finditer(cell))
    out: dict[int, str] = {}
    preamble = cell[: marks[0].start()] if marks else cell
    if preamble.strip():
        out[1] = preamble.strip()
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(cell)
        text = cell[m.end() : end].strip()
        first = int(m.group(1))
        last = int(m.group(2) or first)
        for n in range(first, last + 1):
            if text:
                out.setdefault(n, text)
    return out


def line_visuals(markdown: str) -> dict[tuple[str, int], str]:
    """Visuals keyed by (clip, line) from storyboard (分镜) sections.

    Covers the two layouts the Q10 sheets use instead of one row per dialogue
    line: one row per clip whose 画面 cell says ``第 N 句：…``, and per-line
    tables (``| 行 | 画面 |``) under ``### C01 …`` headings.
    """
    visuals: dict[tuple[str, int], str] = {}
    in_storyboard, clip = False, ""
    for raw in markdown.splitlines():
        if raw.startswith("## "):
            in_storyboard, clip = "分镜" in raw, ""
            continue
        if not in_storyboard:
            continue
        heading = re.match(r"^#{3,}\s*(C\d+)", raw)
        if heading:
            clip = heading.group(1)
            continue
        rows = table_rows(raw)
        if not rows:
            continue
        cells = rows[0]
        visual = clean_markdown(cells[-1]).strip()
        head = re.match(r"^(C\d+)\b", cells[0])
        if head and len(cells) >= 3:
            for n, text in _split_by_sentence(visual).items():
                visuals.setdefault((head.group(1), n), text)
        elif clip and cells[0].isdigit() and visual not in ("", "—", "-"):
            visuals.setdefault((clip, int(cells[0])), visual)
    return visuals


def _drop_checklists(section: str) -> str:
    """Remove production self-check lines such as ``- 清单1–5：…``."""
    return "\n".join(ln for ln in section.splitlines() if not re.search(r"清单\s*1", ln))


def kept_sections(markdown: str, skip_words: tuple[str, ...] = ("进度",)) -> list[str]:
    """Return ``## `` sections whose heading names teaching content."""
    sections, current, keep = [], [], False
    for raw in markdown.splitlines():
        if raw.startswith("## "):
            if keep and current:
                sections.append("\n".join(current).strip())
            heading = raw[3:]
            keep = any(w in heading for w in KEEP_HEADING_WORDS) and not any(
                w in heading for w in skip_words
            )
            current = [raw]
        elif keep:
            current.append(raw)
    if keep and current:
        sections.append("\n".join(current).strip())
    return [clean_markdown(_drop_checklists(s)) + "\n" for s in sections]


# ---------------------------------------------------------------- discovery


def lesson_identity(lesson_dir: Path) -> tuple[str, str, str, int]:
    """``四年级-Q11平均数II`` -> (grade, code+name, name, lecture number).

    The lecture code may carry a letter or not: ``Q11``, ``X04``, ``08``.
    ``X0910`` (two lectures in one) reads as 910, matching its ``l910`` project.
    """
    m = re.match(r"(.+?)-([A-Z]?(\d+))(.+)$", lesson_dir.name)
    if not m:
        raise ValueError(
            f"课程目录名应形如「四年级-Q11平均数II」或「四年级-08加乘原理综合」：{lesson_dir.name}"
        )
    grade, code, lecture, name = m.group(1), m.group(2), int(m.group(3)), m.group(4)
    return grade, f"{code}{name}", name, lecture


@dataclass(frozen=True)
class Locations:
    """Where a lesson's voice, videos and animation code live.

    Each one defaults to the douYinGZ layout and can be pointed elsewhere.
    """

    voice_root: Path | None = None  # default: <douyin>/配音
    video_dir: Path | None = None  # default: <douyin>/remotion/out/<lesson folder>
    tsx_dir: Path | None = None  # default: <douyin>/remotion/src/l<lecture>
    skip_missing_voice: bool = False  # leave out episodes not voiced yet

    def voices(self, douyin_root: Path) -> Path:
        return self.voice_root or douyin_root / "配音"

    def videos(self, douyin_root: Path, lesson_dir: Path) -> Path:
        return self.video_dir or douyin_root / "remotion" / "out" / lesson_dir.name

    def animations(self, douyin_root: Path, lecture: int, digits: str = "") -> Path:
        """``l0203`` (the code as written) if it exists, else ``l203``/``l11``."""
        if self.tsx_dir:
            return self.tsx_dir
        src = douyin_root / "remotion" / "src"
        written = src / f"l{digits}"
        return written if digits and written.is_dir() else src / f"l{lecture}"


def episode_video(folder: Path, lecture: int, number: int) -> Path | None:
    """Newest render of an episode: ``第11讲-…-第2集-…mp4``; lectures named
    differently (``第2-3讲-…``) fall back to any ``…-第2集-…mp4`` there."""
    found = list(folder.glob(f"第{lecture}讲-*-第{number}集-*.mp4"))
    if not found:
        found = list(folder.glob(f"*-第{number}集-*.mp4"))
    return latest_version(found)


class MissingVoice(FileNotFoundError):
    pass


def find_timing(voice_root: Path, name: str, number: int) -> Path:
    dirs = [
        d for d in voice_root.glob(f"{name}-第{number}集-*") if (d / "timing.json").is_file()
    ]
    latest = latest_version(dirs, label=lambda d: d.name)
    if latest is None:
        raise MissingVoice(
            f"第{number}集缺少配音 timing.json（{voice_root / f'{name}-第{number}集-*'}）。"
            "配音名和讲名不同时请指定配音名；还没配音的集可以选择先跳过"
        )
    return latest / "timing.json"


def discover_episodes(
    lesson_dir: Path,
    douyin_root: Path,
    lecture: int,
    name: str,
    where: Locations = Locations(),
    skipped: list[str] | None = None,
) -> list[Episode]:
    code = re.match(r".+?-[A-Z]?(\d+)", lesson_dir.name)
    digits = code.group(1) if code else ""
    by_number: dict[int, list[Path]] = {}
    for sheet in lesson_dir.glob("讲解总表-第*集-*.md"):
        m = re.match(r"讲解总表-第(\d+)集-", sheet.name)
        if m:
            by_number.setdefault(int(m.group(1)), []).append(sheet)
    episodes = []
    for number in sorted(by_number):
        sheet = latest_version(by_number[number])
        title = re.sub(r"^讲解总表-第\d+集-|-v\d+$", "", sheet.stem)
        try:
            timing = find_timing(where.voices(douyin_root), name, number)
        except MissingVoice:
            if not where.skip_missing_voice:
                raise
            if skipped is not None:
                folder = where.voices(douyin_root) / f"{name}-第{number}集-*"
                skipped.append(f"跳过第{number}集-{title}：还没有配音（{folder}），配好后再生成一次")
            continue
        video = episode_video(where.videos(douyin_root, lesson_dir), lecture, number)
        tsx = where.animations(douyin_root, lecture, digits) / f"Ep{number}.tsx"
        episodes.append(
            Episode(
                number,
                title,
                sheet,
                timing,
                tsx if tsx.exists() else None,
                video,
            )
        )
    return episodes


EXTRA_MANIFEST = "额外视频.json"
_EXTRA_FIELDS = ("标题", "讲解稿", "配音", "成片")
# Internal numbers for extra videos: unique, never shown (they have no 第N集).
EXTRA_NUMBER_BASE = 900


def extra_episodes(lesson_dir: Path, douyin_root: Path) -> list[Episode]:
    """Videos listed in ``额外视频.json``: made before the 第N集 series.

    Each entry names its own files, so nothing has to be renamed or moved::

        {"视频": [{"标题": "基础篇",
                  "讲解稿": "分镜脚本-基础篇（Remotion讲解）.md",   # in the lesson folder
                  "配音": "加乘原理综合-基础篇",                   # folder under 配音/
                  "成片": "08加乘原理/加乘原理综合-基础篇.mp4",     # under remotion/out/
                  "动画工程": "l8basic/L8Basic.tsx"}]}            # under remotion/src/
    """
    path = lesson_dir / EXTRA_MANIFEST
    if not path.is_file():
        return []
    try:
        items = json.loads(read_text(path)).get("视频")
    except (ValueError, AttributeError) as exc:
        raise ValueError(f"{EXTRA_MANIFEST} 不是有效的 JSON：{exc}") from exc
    if not isinstance(items, list) or not items:
        raise ValueError(f"{EXTRA_MANIFEST} 里要有「视频」列表")
    episodes: list[Episode] = []
    for i, item in enumerate(items, start=1):
        where = f"{EXTRA_MANIFEST} 第{i}项"
        if not isinstance(item, dict) or any(
            not str(item.get(k) or "").strip() for k in _EXTRA_FIELDS
        ):
            raise ValueError(f"{where}：{'、'.join(_EXTRA_FIELDS)} 都要填")
        title = str(item["标题"]).strip()
        if re.search(r'[\\/:*?"<>|]', title) or any(e.title == title for e in episodes):
            raise ValueError(f"{where}：标题「{title}」重复或含有文件名不能用的字符")
        sheet = lesson_dir / str(item["讲解稿"])
        timing = douyin_root / "配音" / str(item["配音"]) / "timing.json"
        video = douyin_root / "remotion" / "out" / str(item["成片"])
        tsx_name = str(item.get("动画工程") or "").strip()
        tsx = douyin_root / "remotion" / "src" / tsx_name if tsx_name else None
        for label, file in (("讲解稿", sheet), ("配音 timing.json", timing), ("成片", video)):
            if not file.is_file():
                raise FileNotFoundError(f"{where}「{title}」：找不到{label} {file}")
        if tsx is not None and not tsx.is_file():
            raise FileNotFoundError(f"{where}「{title}」：找不到动画工程 {tsx}")
        episodes.append(
            Episode(EXTRA_NUMBER_BASE + i, title, sheet, timing, tsx, video, extra=True, order=i)
        )
    return episodes


# ------------------------------------------------------------------ building


def load_clips(timing_path: Path) -> list[tuple[str, dict]]:
    timing = json.loads(read_text(timing_path))
    clips = [
        (k, v)
        for k, v in timing.items()
        if isinstance(v, dict) and "lines" in v and "duration" in v
    ]
    if not clips:
        raise ValueError(f"timing.json 里没有段落（C01…）：{timing_path}")
    return sorted(clips, key=lambda kv: clip_sort_key(kv[0]))


def build_lines(episode: Episode, wrapper: Layout | None) -> tuple[list[Line], list[float]]:
    clips = load_clips(episode.timing)
    durations = [float(c["duration"]) for _, c in clips]
    offsets = clip_offsets(durations, wrapper) if wrapper else [0.0] * len(clips)
    sheet = read_text(episode.sheet)
    rows = table_rows(sheet)
    by_line = line_visuals(sheet)
    lines = []
    for (clip, data), offset in zip(clips, offsets):
        for item in data["lines"]:
            speaker = item.get("name") or SPEAKER_NAMES.get(item["speaker"], item["speaker"])
            lines.append(
                Line(
                    clip,
                    int(item["line"]),
                    speaker,
                    item["text"],
                    round(offset + float(item["start"]), 2),
                    round(offset + float(item["end"]), 2),
                    find_visual(item["text"], rows, clip)
                    or by_line.get((clip, int(item["line"])), ""),
                )
            )
    return lines, durations


def render_dialogue(code_name: str, tag: str, lines: list[Line], absolute: bool) -> list[str]:
    out = ["## 逐段对白与画面", ""]
    if not absolute:
        out += ["> 注意：没有找到动画工程，时间为段内相对时间。", ""]
    clips = sorted({ln.clip for ln in lines}, key=clip_sort_key)
    for clip in clips:
        group = [ln for ln in lines if ln.clip == clip]
        out += [
            f"### {code_name} {tag} · {clip}（{fmt_time(group[0].start)}–{fmt_time(group[-1].end)}）",
            "",
        ]
        for ln in group:
            pause = "⏸ 停下来想 · " if _PAUSE_RE.search(ln.text) else ""
            out.append(f"- **{fmt_time(ln.start)}** {pause}{ln.speaker}：{ln.text}")
            if ln.visual:
                out.append(f"  - 画面：{ln.visual}")
        out.append("")
    return out


def render_episode(
    grade: str,
    code_name: str,
    episode: Episode,
    lines: list[Line],
    durations: list[float],
    wrapper: Layout | None,
) -> str:
    sections = kept_sections(read_text(episode.sheet))
    video = episode.video.name if episode.video else "（未找到成片）"
    length = fmt_time(episode_frames(durations, wrapper) / FPS) if wrapper else "未知"
    head = [
        f"# {code_name} · {episode.heading}（教学版）",
        "",
        f"> {grade}数学思维 · {code_name} · {episode.tag}。成片：{video}，时长约 {length}。",
        "> 由 coco/tools/build_lesson_notes.py 从讲解总表和配音 timing.json 生成，供 AI 辅导检索。",
        "> 讲解时请沿用视频里的画法和说法。",
        "",
    ]
    math_checks = [s for s in sections if "复核" in s.splitlines()[0]]
    method = [s for s in sections if s not in math_checks]
    body = (
        method
        + [""]
        + render_dialogue(code_name, episode.tag, lines, wrapper is not None)
        + math_checks
    )
    return "\n".join(head + body).rstrip() + "\n"


def render_summary(grade: str, code_name: str, sheet: Path) -> str:
    sections = kept_sections(read_text(sheet))
    head = [
        f"# {code_name} · 全讲总览（教学版）",
        "",
        f"> {grade}数学思维 · {code_name} 各集安排与统一讲法。",
        "",
    ]
    return "\n".join(head + sections).rstrip() + "\n"


@dataclass(frozen=True)
class Output:
    relpath: str
    content: str
    report: str


def build_episode(grade: str, code_name: str, episode: Episode) -> list[Output]:
    wrapper = episode_wrapper(episode.tsx)
    lines, durations = build_lines(episode, wrapper)
    stem = f"{code_name}-{episode.stem}"
    timeline = {
        "lesson": code_name,
        "episode": episode.number,
        "title": episode.title,
        # Extra videos live outside the lesson's video folder: keep their full path.
        "video": (str(episode.video) if episode.extra else episode.video.name)
        if episode.video
        else None,
        "absolute_times": wrapper is not None,
        "order": episode.order or episode.number,
        "display": f"{episode.stem}.mp4",
        "lines": [asdict(ln) for ln in lines],
    }
    matched = sum(1 for ln in lines if ln.visual) * 100 // max(len(lines), 1)
    layout = layout_spec(wrapper).label if wrapper else NO_WRAPPER_LABEL
    report = f"{episode.tag}  画面匹配 {matched:3d}%  {layout}  -> {stem}.md"
    return [
        Output(
            f"notes/{stem}.md",
            render_episode(grade, code_name, episode, lines, durations, wrapper),
            report,
        ),
        Output(f"timeline/{stem}.json", json.dumps(timeline, ensure_ascii=False, indent=1), ""),
    ]


def build_lesson(
    lesson_dir: Path,
    douyin_root: Path,
    voice_name: str = "",
    where: Locations = Locations(),
    skipped: list[str] | None = None,
    grade: str = "",
) -> tuple[str, str, list[Output]]:
    """Build every output in memory so a bad file never leaves half a lesson.

    ``voice_name`` is the name used in the 配音 folders when it differs from
    the lesson folder (四年级-Q10相遇问题II is voiced as 行程问题II-第N集-…).
    """
    folder_grade, code_name, name, lecture = lesson_identity(lesson_dir)
    # A folder named with the wrong grade can be imported under the right one.
    grade = grade.strip() or folder_grade
    extras = extra_episodes(lesson_dir, douyin_root)
    numbered = discover_episodes(
        lesson_dir, douyin_root, lecture, voice_name.strip() or name, where, skipped
    )
    if not numbered and not extras:
        raise FileNotFoundError(f"课程目录里没有「讲解总表-第N集-*.md」：{lesson_dir}")
    # Extra videos first (manifest order), then 第1集, 第2集, …
    episodes = extras + [replace(ep, order=len(extras) + ep.number) for ep in numbered]
    outputs = [o for ep in episodes for o in build_episode(grade, code_name, ep)]
    summary = latest_version(list(lesson_dir.glob("讲解总表-*复习合集*.md")))
    if summary:
        name_md = f"{code_name}-全讲总览.md"
        outputs.append(
            Output(
                f"notes/{name_md}",
                render_summary(grade, code_name, summary),
                f"全讲总览          -> {name_md}",
            )
        )
    return grade, code_name, outputs


def write_outputs(out_dir: Path, outputs: list[Output]) -> None:
    """Replace the lesson's generated files, removing stale ones from renames."""
    for sub, pattern in (("notes", "*.md"), ("timeline", "*.json")):
        folder = out_dir / sub
        folder.mkdir(parents=True, exist_ok=True)
        for old in folder.glob(pattern):
            old.unlink()
    for out in outputs:
        (out_dir / out.relpath).write_text(out.content, encoding="utf-8", newline="\n")


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="生成某一讲的 AI 辅导教学版")
    parser.add_argument("--lesson-dir", required=True, type=Path, help="剧情主题下的课程目录")
    parser.add_argument(
        "--douyin-root", type=Path, default=None, help="douYinGZ 根目录（默认由课程目录推出）"
    )
    parser.add_argument("--out-root", type=Path, default=DEFAULT_OUT_ROOT, help="输出根目录")
    parser.add_argument(
        "--voice-name",
        default="",
        help="配音文件夹里的讲名，和课程目录名不同时填写（如 行程问题II）",
    )
    parser.add_argument("--voice-root", type=Path, default=None, help="配音根目录（默认 douYinGZ/配音）")
    parser.add_argument(
        "--video-dir", type=Path, default=None, help="成片目录（默认 remotion/out/<课程目录名>）"
    )
    parser.add_argument(
        "--tsx-dir", type=Path, default=None, help="动画工程目录（默认 remotion/src/l<讲次>）"
    )
    parser.add_argument(
        "--skip-missing-voice", action="store_true", help="还没配音的集先跳过，不报错"
    )
    parser.add_argument(
        "--grade", default="", help="按这个年级导入（课程目录名里的年级写错时用，如 四年级）"
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    lesson_dir = args.lesson_dir.resolve()
    if not lesson_dir.is_dir():
        print(f"找不到课程目录：{lesson_dir}", file=sys.stderr)
        return 2
    douyin_root = (args.douyin_root or lesson_dir.parent.parent).resolve()
    try:
        where = Locations(
            args.voice_root.resolve() if args.voice_root else None,
            args.video_dir.resolve() if args.video_dir else None,
            args.tsx_dir.resolve() if args.tsx_dir else None,
            args.skip_missing_voice,
        )
        skipped: list[str] = []
        grade, code_name, outputs = build_lesson(
            lesson_dir, douyin_root, args.voice_name, where, skipped, args.grade
        )
    except (ValueError, FileNotFoundError, KeyError) as exc:
        print(f"生成失败，未写入任何文件：{exc}", file=sys.stderr)
        return 2
    out_dir = args.out_root / grade / code_name
    write_outputs(out_dir, outputs)
    for note in skipped:
        print(note)
    for out in outputs:
        if out.report:
            print(out.report)
    print(f"输出目录：{(out_dir / 'notes').resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
