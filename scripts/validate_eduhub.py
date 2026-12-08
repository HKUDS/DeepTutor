#!/usr/bin/env python3
"""Validate EduHub static catalog files and enforce PR author ownership.

Modes:
  1. Schema check (always runs):
       python3 scripts/validate_eduhub.py
  2. PR ownership check (runs in GitHub Actions on pull_request):
       python3 scripts/validate_eduhub.py --check-pr-ownership
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EDUHUB_DIR = ROOT / "eduhub"
SKILLS_DIR = EDUHUB_DIR / "skills"
MAINTAINERS_FILE = EDUHUB_DIR / "MAINTAINERS.json"

ALLOWED_CATEGORIES = {
    "study",
    "research",
    "writing",
    "math",
    "coding",
    "languages",
    "workflow",
    "other",
}
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,63}$")
OWNER_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$")


def load_maintainers() -> set[str]:
    if not MAINTAINERS_FILE.exists():
        return set()
    data = json.loads(MAINTAINERS_FILE.read_text(encoding="utf-8"))
    raw = data.get("maintainers", [])
    if not isinstance(raw, list):
        raise ValueError("eduhub/MAINTAINERS.json: 'maintainers' must be a list")
    return {str(item).strip().lower() for item in raw if str(item).strip()}


def validate_skill_file(path: Path) -> list[str]:
    errors: list[str] = []
    rel = path.relative_to(ROOT).as_posix()

    try:
        rel_parts = path.relative_to(SKILLS_DIR).parts
    except ValueError:
        return [f"{rel}: skill file must live under eduhub/skills/<owner>/<slug>.json"]

    if len(rel_parts) != 2 or not rel_parts[1].endswith(".json"):
        return [f"{rel}: expected path format eduhub/skills/<owner>/<slug>.json"]

    dir_owner, filename = rel_parts
    file_slug = filename[:-5]

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        return [f"{rel}: invalid JSON ({exc})"]

    if not isinstance(data, dict):
        return [f"{rel}: root JSON value must be an object"]

    slug = data.get("slug")
    owner = data.get("owner")
    owner_id = data.get("owner_id")
    collaborators = data.get("collaborators", [])
    name = data.get("name")
    summary = data.get("summary")
    category = data.get("category")
    tags = data.get("tags", [])
    version = data.get("version")
    license_name = data.get("license")
    repo_url = data.get("repo_url", "")
    skill_md = data.get("skill_markdown")

    if not isinstance(slug, str) or not SLUG_RE.match(slug):
        errors.append(f"{rel}: 'slug' must match {SLUG_RE.pattern}")
    elif slug != file_slug:
        errors.append(f"{rel}: 'slug' ({slug}) must match filename ({file_slug})")

    if not isinstance(owner, str) or not OWNER_RE.match(owner):
        errors.append(f"{rel}: 'owner' must be a valid GitHub username")
    elif owner != dir_owner:
        errors.append(f"{rel}: 'owner' ({owner}) must match parent directory ({dir_owner})")

    if not isinstance(owner_id, int) or isinstance(owner_id, bool) or owner_id < 0:
        errors.append(f"{rel}: 'owner_id' must be a non-negative integer")

    if not isinstance(collaborators, list) or not all(
        isinstance(c, str) and OWNER_RE.match(c) for c in collaborators
    ):
        errors.append(f"{rel}: 'collaborators' must be a list of GitHub usernames")

    if not isinstance(name, str) or not name.strip():
        errors.append(f"{rel}: 'name' must be a non-empty string")
    if not isinstance(summary, str) or not summary.strip():
        errors.append(f"{rel}: 'summary' must be a non-empty string")

    if category not in ALLOWED_CATEGORIES:
        errors.append(
            f"{rel}: 'category' ({category!r}) must be one of {sorted(ALLOWED_CATEGORIES)}"
        )

    if not isinstance(tags, list) or not all(isinstance(t, str) and t.strip() for t in tags):
        errors.append(f"{rel}: 'tags' must be a list of non-empty strings")

    if not isinstance(version, str) or not VERSION_RE.match(version):
        errors.append(f"{rel}: 'version' ({version!r}) must be semantic version (e.g. 1.0.0)")

    if not isinstance(license_name, str) or not license_name.strip():
        errors.append(f"{rel}: 'license' must be a non-empty string")

    if repo_url and (not isinstance(repo_url, str) or not repo_url.startswith("https://")):
        errors.append(f"{rel}: 'repo_url' must start with https://")

    if not isinstance(skill_md, str) or not skill_md.strip():
        errors.append(f"{rel}: 'skill_markdown' must be a non-empty string")

    return errors


def validate_all_schemas() -> list[str]:
    errors: list[str] = []
    if not SKILLS_DIR.exists():
        return errors
    load_maintainers()
    seen: set[str] = set()
    for path in sorted(SKILLS_DIR.rglob("*.json")):
        key = path.relative_to(SKILLS_DIR).as_posix().lower()
        if key in seen:
            errors.append(f"{path.relative_to(ROOT).as_posix()}: duplicate skill identifier")
        seen.add(key)
        errors.extend(validate_skill_file(path))
    return errors


def git_show_json(base_ref: str, rel_path: str) -> dict | None:
    proc = subprocess.run(
        ["git", "show", f"{base_ref}:{rel_path}"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return None
    return json.loads(proc.stdout)


def check_pr_ownership(base_ref: str, author_login: str, author_id: int) -> list[str]:
    errors: list[str] = []
    maintainers = load_maintainers()
    author_lower = author_login.strip().lower()
    if author_lower in maintainers:
        print(f"PR author @{author_login} is in eduhub/MAINTAINERS.json; moderation override enabled.")
        return errors

    proc = subprocess.run(
        ["git", "diff", "--name-status", f"{base_ref}...HEAD", "--", "eduhub/"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    if not lines:
        return errors

    for line in lines:
        parts = line.split("\t")
        status = parts[0]
        if status.startswith("R"):
            old_path, new_path = parts[1], parts[2]
        else:
            old_path, new_path = parts[1], parts[1]

        if old_path == "eduhub/MAINTAINERS.json" or new_path == "eduhub/MAINTAINERS.json":
            errors.append("Only repository maintainers may edit eduhub/MAINTAINERS.json.")
            continue

        if not (old_path.startswith("eduhub/skills/") or new_path.startswith("eduhub/skills/")):
            continue

        if status == "A":
            new_data = json.loads((ROOT / new_path).read_text(encoding="utf-8"))
            if str(new_data.get("owner", "")).lower() != author_lower:
                errors.append(
                    f"{new_path}: new skill 'owner' ({new_data.get('owner')}) must match PR author @{author_login}."
                )
            if new_data.get("owner_id") != author_id:
                errors.append(
                    f"{new_path}: new skill 'owner_id' ({new_data.get('owner_id')}) must match PR author ID ({author_id})."
                )
            continue

        base_data = git_show_json(base_ref, old_path)
        if base_data is None:
            errors.append(f"{old_path}: unable to read base revision for ownership verification.")
            continue

        base_owner = str(base_data.get("owner", ""))
        base_owner_id = base_data.get("owner_id")
        base_collabs = {str(c).lower() for c in base_data.get("collaborators", [])}

        is_owner = (
            (isinstance(base_owner_id, int) and base_owner_id > 0 and base_owner_id == author_id)
            or (base_owner_id == 0 and base_owner.lower() == author_lower)
        )
        is_collab = author_lower in base_collabs

        if not is_owner and not is_collab:
            errors.append(
                f"{old_path}: owned by @{base_owner} (id={base_owner_id}); "
                f"@{author_login} (id={author_id}) is not the owner or an authorized collaborator."
            )
            continue

        if status == "D":
            if not is_owner:
                errors.append(f"{old_path}: only the owner @{base_owner} may delete this skill.")
            continue

        new_data = json.loads((ROOT / new_path).read_text(encoding="utf-8"))
        if not is_owner:
            if (
                new_data.get("owner") != base_owner
                or new_data.get("owner_id") != base_owner_id
                or new_data.get("collaborators", []) != base_data.get("collaborators", [])
            ):
                errors.append(
                    f"{new_path}: collaborators cannot modify 'owner', 'owner_id', or 'collaborators'."
                )
            if old_path != new_path:
                errors.append(f"{old_path}: collaborators cannot rename or move this skill.")
        else:
            if new_data.get("owner_id") != author_id:
                errors.append(
                    f"{new_path}: owner_id must remain your GitHub user ID ({author_id})."
                )

    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate EduHub catalog and PR ownership.")
    parser.add_argument(
        "--check-pr-ownership",
        action="store_true",
        help="Enforce per-author ownership for changed files under eduhub/.",
    )
    parser.add_argument("--base-ref", default=os.environ.get("BASE_SHA", "origin/dev"))
    parser.add_argument("--author-login", default=os.environ.get("PR_AUTHOR_LOGIN", ""))
    parser.add_argument("--author-id", default=os.environ.get("PR_AUTHOR_ID", ""))
    args = parser.parse_args()

    errors = validate_all_schemas()

    if args.check_pr_ownership:
        if not args.author_login or not args.author_id:
            errors.append("Missing PR_AUTHOR_LOGIN or PR_AUTHOR_ID for ownership verification.")
        else:
            errors.extend(
                check_pr_ownership(args.base_ref, args.author_login, int(args.author_id))
            )

    if errors:
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1

    print("EduHub validation passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
