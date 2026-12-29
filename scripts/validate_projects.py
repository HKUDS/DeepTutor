"""Validate public Projects submissions without accessing GitHub."""

import json
from pathlib import Path
import re

if __package__:
    from .catalog_summaries import validate_summary
else:
    from catalog_summaries import validate_summary

ROOT = Path(__file__).resolve().parents[1] / "projects"
CATEGORIES = {"learning", "teaching", "clients", "integrations", "deployment"}
RELATIONS = {"derivative", "companion", "inspired"}
REQUIRED = {"name", "repo", "category", "relation", "summary", "changes", "tags"}
OPTIONAL = {"summaryZh", "changesZh", "summaries"}


def validate(path: Path, repo: str) -> None:
    if path.is_symlink() or path.stat().st_size > 16384:
        raise ValueError("Expected a regular JSON file of at most 16 KiB")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not REQUIRED <= data.keys() <= REQUIRED | OPTIONAL:
        raise ValueError("Check required and optional fields against projects/README.md")
    validate_summary(data, "summaryZh")
    for key in data.keys() - {"tags", "summaries"}:
        if not isinstance(data[key], str) or not data[key].strip():
            raise ValueError(f"Expected a non-empty string for {key}")
    if data["repo"] != repo or not re.fullmatch(
        r"[a-zA-Z0-9][a-zA-Z0-9-]{0,38}/(?!\.{1,2}$)[a-zA-Z0-9_.-]{1,100}", repo
    ):
        raise ValueError("Use the GitHub owner/repository as the path and repo")
    if data["category"] not in CATEGORIES or data["relation"] not in RELATIONS:
        raise ValueError("Unknown category or relation")
    tags = data["tags"]
    if (
        not isinstance(tags, list)
        or not tags
        or not all(isinstance(tag, str) and tag.strip() for tag in tags)
    ):
        raise ValueError("Expected a list of non-empty tags")


def main() -> None:
    validate(ROOT / "TEMPLATE.json", "example-owner/study-client")
    entries = ROOT / "entries"
    seen = set()
    for path in sorted(entries.rglob("*")):
        relative = path.relative_to(entries)
        if path.is_dir() and not path.is_symlink() and len(relative.parts) == 1:
            continue
        if not path.is_file() or len(relative.parts) != 2 or path.suffix != ".json":
            raise SystemExit(f"Unexpected path: {path}")
        repo = relative.with_suffix("").as_posix()
        if repo.casefold() in seen:
            raise SystemExit(f"Duplicate repository: {repo}")
        seen.add(repo.casefold())
        try:
            validate(path, repo)
        except (ValueError, OSError) as exc:
            raise SystemExit(f"{path}: {exc}") from exc
    print(f"Validated the template and {len(seen)} project entries.")


if __name__ == "__main__":
    main()
