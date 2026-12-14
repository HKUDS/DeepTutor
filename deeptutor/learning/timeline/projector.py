"""Tool-agnostic plain Markdown + YAML frontmatter directory tree projection.

Projects the latest timeline tree onto disk under ``<projection_root>/`` using
standard GFM Markdown and relative links (no Obsidian-specific syntax or config).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path

from deeptutor.services.file_io import atomic_write_text

from .objects import LearningCommit


def _render_dashboard(
    files: Mapping[str, str],
    recent_commits: Sequence[LearningCommit],
) -> str:
    now_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    subjects: dict[str, dict[str, int]] = {}
    for rel_path in sorted(files):
        parts = Path(rel_path).parts
        if len(parts) >= 3 and parts[0] == "subjects":
            subj = parts[1]
            bucket = parts[2]
            subjects.setdefault(
                subj, {"sources": 0, "knowledge": 0, "models": 0, "knowledge-gaps": 0}
            )
            if bucket in subjects[subj]:
                subjects[subj][bucket] += 1

    lines = [
        "# Learning Dashboard",
        "",
        "> Generated projection from the native learning timeline. Never a second source of truth.",
        "",
        f"Updated: `{now_iso}`",
        "",
        "## Subject Overview",
        "",
        "| Subject | Sources | Knowledge Points | Reusable Models | Knowledge Gaps |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    if subjects:
        for subj, counts in sorted(subjects.items()):
            lines.append(
                f"| `{subj}` | {counts['sources']} | {counts['knowledge']} | "
                f"{counts['models']} | {counts['knowledge-gaps']} |"
            )
    else:
        lines.append("| _(none yet)_ | 0 | 0 | 0 | 0 |")

    lines.extend(
        [
            "",
            "## Recent Timeline Commits",
            "",
            "| Commit | Subject | Action | KP | Summary |",
            "| --- | --- | --- | --- | --- |",
        ]
    )
    if recent_commits:
        for item in recent_commits[:15]:
            summary = item.summary.replace("|", "\\|")
            lines.append(
                f"| `{item.commit_id[:8]}` | `{item.subject}` | `{item.action}` | "
                f"`{item.kp_id or '-'}` | {summary} |"
            )
    else:
        lines.append("| - | - | - | - | No commits yet |")

    return "\n".join(lines) + "\n"


def project_tree_to_directory(
    projection_root: Path,
    files: Mapping[str, str],
    *,
    recent_commits: Sequence[LearningCommit] = (),
) -> list[str]:
    """Idempotently mirror ``files`` and ``dashboard.md`` onto ``projection_root``."""
    root = Path(projection_root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    written: list[str] = []

    expected_rel_paths = set(files.keys()) | {"dashboard.md"}
    for rel_path, content in sorted(files.items()):
        target = (root / rel_path).resolve()
        if root not in target.parents:
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists() or target.read_text(encoding="utf-8", errors="replace") != content:
            atomic_write_text(target, content)
            written.append(rel_path)

    dashboard_text = _render_dashboard(files, recent_commits)
    dashboard_path = root / "dashboard.md"
    if not dashboard_path.exists() or dashboard_path.read_text(encoding="utf-8") != dashboard_text:
        atomic_write_text(dashboard_path, dashboard_text)
        written.append("dashboard.md")

    # Remove stale projected Markdown files that were deleted or reverted in the timeline.
    for existing in sorted(root.rglob("*.md")):
        rel = existing.relative_to(root).as_posix()
        if rel not in expected_rel_paths:
            existing.unlink(missing_ok=True)

    return written
