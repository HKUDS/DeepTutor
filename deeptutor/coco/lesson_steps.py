"""Which import steps of a lesson are done, for the icons on the page.

Two sources, so steps done earlier on the command line still show as done:

* the last run of each step from the page (``lesson_import_runs.json``), and
* the files the steps leave behind (教学版, 整理稿, the knowledge-base folder,
  the practice csv).

States: ``done``, ``failed``, ``stale`` (done before, but its input changed
since, so it should run again) and ``pending``. The page shows ``running``
itself from the live job.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import json
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)
RUNS_NAME = "lesson_import_runs.json"
VIDEO_STEPS = ("notes", "videos", "grant")


def runs_path() -> Path:
    from deeptutor.coco.lesson_options import settings_path

    return settings_path().parent / RUNS_NAME


def load_runs(path: Path | None = None) -> dict[str, dict[str, dict[str, Any]]]:
    try:
        raw = json.loads((path or runs_path()).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def record_run(lesson_key: str, step: str, ok: bool, at: float, path: Path | None = None) -> None:
    """Remember a finished step; never lets a bookkeeping error fail the job."""
    path = path or runs_path()
    try:
        runs = load_runs(path)
        runs.setdefault(lesson_key, {})[step] = {"state": "done" if ok else "failed", "at": at}
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(runs, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError as exc:
        logger.warning("Could not record lesson step %s/%s: %s", lesson_key, step, exc)


def _newest(paths: list[Path]) -> float:
    return max((p.stat().st_mtime for p in paths if p.is_file()), default=0.0)


def _kb_state(documents: list[Path], kb_folder: Path) -> str:
    """done when the KB folder holds exactly the lesson's current documents."""
    if not kb_folder.is_dir() or not any(kb_folder.iterdir()):
        return "pending"
    for doc in documents:
        copy = kb_folder / doc.name
        if not copy.is_file() or copy.read_bytes() != doc.read_bytes():
            return "stale"
    lesson_names = {d.name for d in documents}
    prefix = f"{kb_folder.name}-"
    extra = [
        p
        for p in kb_folder.glob("*.md")
        if p.name.startswith(prefix) and p.name not in lesson_names
    ]
    return "stale" if extra else "done"


@dataclass(frozen=True)
class Library:
    """What the reading library holds: admin folders and each learner's grant.

    ``None`` when it could not be read; the video steps then fall back to
    the recorded runs.
    """

    folders: dict[str, list[str]] | None = None  # admin folder title -> material ids
    granted: dict[str, set[str]] | None = None  # learner username -> granted ids


def read_library(learners: list[str]) -> Library:
    try:
        from deeptutor.reading import ReadingCatalogStore

        folders: dict[str, list[str]] | None = {
            w.title: [t.material.material_id for t in w.tabs]
            for w in ReadingCatalogStore().list_workspaces()
        }
    except Exception as exc:  # the page still works, just with fewer icons
        logger.warning("Could not read the reading library: %s", exc)
        folders = None
    granted: dict[str, set[str]] | None = {}
    try:
        from deeptutor.multi_user.grants import load_grant
        from deeptutor.multi_user.identity import get_user

        for name in learners:
            record = get_user(name)
            if record is None:
                continue
            reading = (load_grant(record["id"]).get("learning_policy") or {}).get("reading") or {}
            granted[name] = set(reading.get("material_ids") or [])
    except Exception as exc:
        logger.warning("Could not read learner grants: %s", exc)
        granted = None
    return Library(folders, granted)


def _materials_state(materials: list[Path], expected: list[str] | None) -> str:
    """done when every source in the options has its 整理稿; stale when some
    new source (e.g. a PDF added later) is still waiting."""
    have = {p.name for p in materials}
    if not expected:
        return "done" if have else "pending"
    found = sum(1 for name in expected if name in have)
    return "done" if found == len(expected) else "stale" if found or have else "pending"


def _videos_state(ids: list[str] | None, rendered: int) -> str:
    if not ids:
        return "pending"
    return "done" if len(ids) >= rendered else "stale"


def _grant_state(ids: list[str] | None, granted: set[str] | None) -> str:
    if not ids or granted is None:
        return "pending"
    have = sum(1 for i in ids if i in granted)
    return "done" if have == len(ids) else "stale" if have else "pending"


def step_states(
    lesson_key: str,
    notes_dir: Path,
    kb_folder: Path,
    practice_csv: Path,
    runs: dict[str, dict[str, dict[str, Any]]],
    *,
    folder: str = "",
    learner: str = "",
    rendered: int = 0,
    library: Library = Library(),
    has_video: bool = True,
    expected_materials: list[str] | None = None,
) -> dict[str, dict[str, Any]]:
    from deeptutor.coco.kb_lessons import lesson_documents

    recorded = runs.get(lesson_key, {})
    notes = list((notes_dir / "notes").glob("*.md"))
    timelines = list((notes_dir / "timeline").glob("*.json"))
    materials = list((notes_dir / "materials").glob("*.md"))
    ids = library.folders.get(folder) if library.folders is not None else None
    granted = library.granted.get(learner) if library.granted is not None else None

    found = {
        "notes": "done" if notes else "pending",
        "teacher": _materials_state(materials, expected_materials),
        "kb": _kb_state(lesson_documents(notes_dir), kb_folder),
        "videos": _videos_state(ids, rendered),
        "grant": _grant_state(ids, granted),
        "practice": "done" if practice_csv.is_file() else "pending",
    }
    unknown = {"videos": library.folders is None, "grant": library.granted is None}
    states: dict[str, dict[str, Any]] = {}
    for step, state in found.items():
        last = recorded.get(step) or {}
        at = last.get("at")
        if last.get("state") == "failed":
            state = "failed"
        elif last.get("state") == "done" and unknown.get(step):
            state = "done"
        states[step] = {"state": state, "at": at}

    # Videos go stale when the notes (their timelines) were rebuilt after import.
    videos = states["videos"]
    if videos["state"] == "done" and videos["at"] and _newest(timelines) > float(videos["at"]):
        videos["state"] = "stale"
    if states["practice"]["state"] == "done":
        if _newest(materials) > practice_csv.stat().st_mtime:
            states["practice"]["state"] = "stale"
    if not has_video:
        # A lesson made only from 教师版/教材: nothing to build notes from, no videos.
        for step in VIDEO_STEPS:
            states[step] = {"state": "skip", "at": None}
    for entry in states.values():
        if entry["at"]:
            entry["at"] = datetime.fromtimestamp(float(entry["at"])).strftime("%m-%d %H:%M")
    return states
