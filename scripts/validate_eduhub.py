#!/usr/bin/env python3
"""Validate EduHub static catalog files and enforce PR author ownership.

Each skill is an Agent Skills folder (https://agentskills.io/specification)::

    eduhub/skills/<owner>/<skill-name>/
        SKILL.md       # name == <skill-name>; spec frontmatter only
        eduhub.json    # catalog card: owner, category, version, license, ...
        references/ scripts/ assets/ ...   # optional support files

Requires PyYAML (the frontmatter is YAML).

Modes:
  1. Schema check (always runs):
       python3 scripts/validate_eduhub.py
  2. PR ownership check (run by the trusted base-branch workflow):
       python3 scripts/validate_eduhub.py --check-pr-ownership
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path, PureWindowsPath
import re
import stat
import subprocess
import sys
import zipfile

# The policy (this script and the Agent Skills rules it loads) always comes from
# the trusted checkout; EDUHUB_CATALOG_ROOT points only at the data to check.
TRUSTED_ROOT = Path(__file__).resolve().parent.parent
ROOT = Path(os.environ.get("EDUHUB_CATALOG_ROOT", TRUSTED_ROOT)).resolve()
EDUHUB_DIR = ROOT / "eduhub"
SKILLS_DIR = EDUHUB_DIR / "skills"
PACKAGES_DIR = EDUHUB_DIR / "packages"
MAINTAINERS_FILE = EDUHUB_DIR / "MAINTAINERS.json"

# The four first-level EduHub tracks, in display order. Finer topics such as
# research, math, coding, writing or study belong in the card's ``tags``.
TRACKS = ("academics", "skills-interests", "educators", "companions")
ALLOWED_CATEGORIES = set(TRACKS)
CARD_FILE = "eduhub.json"
RETIRED_CARD_FIELDS = {
    "slug": "the skill folder name is the slug",
    "skill_markdown": "write the instructions in the folder's SKILL.md",
    "install_hint": "every download is a standard Agent Skills folder",
}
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


def _load_skill_spec():
    """Load the Agent Skills rules from the trusted checkout, never the catalog root.

    ``spec.py`` imports only the standard library and PyYAML, so it is loaded
    by path without importing the ``deeptutor`` package.
    """
    path = TRUSTED_ROOT / "deeptutor" / "services" / "skill" / "spec.py"
    loader = importlib.util.spec_from_file_location("eduhub_skill_spec", path)
    if loader is None or loader.loader is None:
        raise SystemExit(f"Cannot load the Agent Skills rules from {path}")
    module = importlib.util.module_from_spec(loader)
    loader.loader.exec_module(module)
    return module


SKILL_SPEC = _load_skill_spec()


def validate_skill_files(skill_dir: Path, slug: str) -> list[str]:
    """Check ``SKILL.md`` and the support files of one skill directory."""
    rel = skill_dir.relative_to(ROOT).as_posix()
    errors: list[str] = []
    skill_md = skill_dir / SKILL_SPEC.SKILL_FILE
    try:
        meta, body = SKILL_SPEC.split_frontmatter(skill_md.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, SKILL_SPEC.FrontmatterError) as exc:
        return [f"{rel}/SKILL.md: {exc}"]
    errors.extend(
        f"{rel}/SKILL.md: {problem}"
        for problem in SKILL_SPEC.validate_frontmatter(meta, dir_name=slug)
    )
    if not body.strip():
        errors.append(f"{rel}/SKILL.md: the instructions after the frontmatter are empty")

    count = total = 0
    for path in sorted(skill_dir.rglob("*")):
        part_rel = path.relative_to(skill_dir)
        if path.is_symlink():
            errors.append(f"{rel}/{part_rel.as_posix()}: symbolic links are not allowed")
            continue
        if path.is_dir():
            continue
        if any(
            part.startswith(".") or part in {"__pycache__", "__MACOSX"} for part in part_rel.parts
        ):
            errors.append(f"{rel}/{part_rel.as_posix()}: hidden or cache files are not allowed")
            continue
        if part_rel.as_posix() == CARD_FILE:
            continue
        if path.suffix.lower() not in SKILL_SPEC.SUPPORT_FILE_SUFFIXES:
            errors.append(
                f"{rel}/{part_rel.as_posix()}: file type not installable by DeepTutor "
                "(text, Markdown, scripts and data files only)"
            )
        size = path.stat().st_size
        if size > SKILL_SPEC.MAX_FILE_BYTES:
            errors.append(
                f"{rel}/{part_rel.as_posix()}: larger than {SKILL_SPEC.MAX_FILE_BYTES} bytes"
            )
        count += 1
        total += size
    if count > SKILL_SPEC.MAX_FILES or total > SKILL_SPEC.MAX_TOTAL_BYTES:
        errors.append(
            f"{rel}: a skill may hold at most {SKILL_SPEC.MAX_FILES} files and "
            f"{SKILL_SPEC.MAX_TOTAL_BYTES} bytes"
        )
    return errors


def validate_skill_dir(
    skill_dir: Path, bundled_paths: set[Path] | None = None, seen_references: set[str] | None = None
) -> list[str]:
    errors: list[str] = []
    rel = skill_dir.relative_to(ROOT).as_posix()
    if skill_dir.is_symlink() or skill_dir.resolve() != skill_dir:
        return [f"{rel}: catalog entries cannot be symbolic links"]

    dir_owner, slug = skill_dir.relative_to(SKILLS_DIR).parts
    if not SKILL_SPEC.is_valid_name(slug):
        return [
            f"{rel}: the skill directory name must be a valid Agent Skills name "
            "(1-64 characters of a-z, 0-9 and single hyphens)"
        ]

    card_path = skill_dir / CARD_FILE
    if card_path.is_symlink() or not card_path.is_file():
        return [f"{rel}: missing {CARD_FILE} (the catalog card for this skill)"]
    try:
        data = json.loads(card_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return [f"{rel}/{CARD_FILE}: invalid JSON ({exc})"]
    if not isinstance(data, dict):
        return [f"{rel}/{CARD_FILE}: root JSON value must be an object"]
    rel = f"{rel}/{CARD_FILE}"

    for key, reason in RETIRED_CARD_FIELDS.items():
        if key in data:
            errors.append(f"{rel}: remove '{key}': {reason}")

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
    provider = data.get("owner_provider", "github")
    release = data.get("registry_release")
    imported_version = isinstance(release, dict) and release.get("version") == version

    if provider == "github":
        valid_owner = isinstance(owner, str) and OWNER_RE.fullmatch(owner)
        namespace = owner
        valid_id = type(owner_id) is int and owner_id >= 0
    else:
        valid_owner = (
            provider in ("official", "google")
            and isinstance(release, dict)
            and isinstance(owner, str)
            and re.fullmatch(r"[a-zA-Z0-9][\w.-]{0,63}", owner)
        )
        namespace = f"registry.{provider}.{owner}"
        valid_id = owner_id is None
    if not valid_owner or not valid_id:
        errors.append(f"{rel}: invalid owner or owner_id for provider {provider!r}")
    elif namespace != dir_owner:
        errors.append(f"{rel}: 'owner' ({owner}) must match the namespace directory ({dir_owner})")

    if not isinstance(collaborators, list) or not all(
        isinstance(c, str) and OWNER_RE.match(c) for c in collaborators
    ):
        errors.append(f"{rel}: 'collaborators' must be a list of GitHub usernames")

    if not isinstance(name, str) or not name.strip():
        errors.append(f"{rel}: 'name' (the display title) must be a non-empty string")
    if not isinstance(summary, str) or not summary.strip():
        errors.append(f"{rel}: 'summary' must be a non-empty string")

    if category not in ALLOWED_CATEGORIES:
        errors.append(
            f"{rel}: 'category' ({category!r}) is the skill's EduHub track and must be "
            f"one of: {', '.join(TRACKS)} (put finer topics in 'tags')"
        )

    if not isinstance(tags, list) or not all(isinstance(t, str) and t.strip() for t in tags):
        errors.append(f"{rel}: 'tags' must be a list of non-empty strings")

    if not isinstance(version, str) or not VERSION_RE.match(version):
        errors.append(f"{rel}: 'version' ({version!r}) must be semantic version (e.g. 1.0.0)")

    # A record without SKILL.md only links to an original release this catalog
    # may not redistribute. Every other record is a complete Agent Skills folder.
    link_only = imported_version and release.get("bundled") is False
    if not (link_only and license_name is None) and (
        not isinstance(license_name, str) or not license_name.strip()
    ):
        errors.append(f"{rel}: 'license' must be a non-empty string")

    if repo_url and (not isinstance(repo_url, str) or not repo_url.startswith("https://")):
        errors.append(f"{rel}: 'repo_url' must start with https://")

    has_skill = (skill_dir / SKILL_SPEC.SKILL_FILE).is_file()
    if link_only:
        extra = [p for p in skill_dir.rglob("*") if p != card_path]
        if extra:
            errors.append(
                f"{skill_dir.relative_to(ROOT).as_posix()}: a record linking to an "
                "unredistributable release holds only eduhub.json"
            )
    elif not has_skill:
        errors.append(
            f"{skill_dir.relative_to(ROOT).as_posix()}: missing SKILL.md "
            "(each skill is an Agent Skills folder: SKILL.md plus optional files)"
        )
    else:
        errors.extend(validate_skill_files(skill_dir, slug))

    if release is not None:
        release_errors = validate_registry_release(release, dir_owner, slug, rel)
        errors.extend(release_errors)
        if not release_errors and not imported_version and version in release["versions"]:
            errors.append(f"{rel}: choose a version not already published in the original registry")
        if not release_errors and imported_version and release["bundled"]:
            errors.append(
                f"{rel}: the skill folder is served as a new version; "
                "give it a version not published in the original registry"
            )
        if not release_errors and release["bundled"] and bundled_paths is not None:
            bundled_paths.add(PACKAGES_DIR / dir_owner / slug / (release["version"] + ".zip"))
    if not errors and seen_references is not None:
        references = {f"{owner}/{slug}".lower()}
        if release:
            references.add(f"{release['owner']}/{release['slug']}".lower())
        for reference in references & seen_references:
            errors.append(f"{rel}: duplicate public skill reference {reference!r}")
        seen_references.update(references)
    return errors


def validate_registry_release(release: object, namespace: str, slug: str, rel: str) -> list[str]:
    if not (
        isinstance(release, dict)
        and isinstance(release.get("slug"), str)
        and re.fullmatch(r"[a-z0-9][a-z0-9_-]{1,63}", release["slug"])
        and isinstance(release.get("owner"), str)
        and release["owner"].strip()
        and isinstance(release.get("sha256"), str)
        and re.fullmatch(r"[0-9a-f]{64}", release["sha256"])
        and isinstance(release.get("version"), str)
        and VERSION_RE.fullmatch(release["version"])
        and type(release.get("bundled")) is bool
    ):
        return [f"{rel}: invalid registry_release"]
    if release["bundled"]:
        archive = PACKAGES_DIR / namespace / slug / (release["version"] + ".zip")
        if (
            archive.resolve() != archive
            or not archive.is_file()
            or archive.stat().st_size > 40_000_000
            or hashlib.sha256(archive.read_bytes()).hexdigest() != release["sha256"]
        ):
            return [f"{rel}: missing or modified original package"]
        try:
            with zipfile.ZipFile(archive) as package:
                members = [member for member in package.infolist() if not member.is_dir()]
                # Match the application's extraction limits in deeptutor/services/skill/hub.py.
                if len(members) > 600 or sum(member.file_size for member in members) > 40_000_000:
                    return [f"{rel}: package exceeds the import limits"]
                paths: set[str] = set()
                for member in members:
                    name = member.filename
                    if (
                        name in paths
                        or ".." in Path(name).parts
                        or Path(name).is_absolute()
                        or PureWindowsPath(name).drive
                        or "\\" in name
                        or stat.S_ISLNK(member.external_attr >> 16)
                        or member.file_size > 4_000_000
                        or member.file_size > 200 * member.compress_size
                    ):
                        return [f"{rel}: invalid member in original package: {name}"]
                    paths.add(name)
                if package.testzip():
                    return [f"{rel}: checksum mismatch inside original package"]
                if not package.read("SKILL.md").decode("utf8").strip():
                    return [f"{rel}: empty SKILL.md in original package"]
        except (KeyError, UnicodeDecodeError, RuntimeError, zipfile.BadZipFile):
            return [f"{rel}: invalid original package"]
    versions = release.get("versions")
    tags = release.get("dist_tags")
    if not (
        isinstance(versions, list)
        and all(isinstance(item, str) and VERSION_RE.fullmatch(item) for item in versions)
        and release["version"] in versions
        and isinstance(tags, dict)
        and all(isinstance(item, str) and item in versions for item in tags.values())
    ):
        return [f"{rel}: inconsistent registry version history"]
    return []


def validate_all_schemas() -> list[str]:
    errors: list[str] = []
    load_maintainers()
    seen: set[str] = set()
    seen_references: set[str] = set()
    bundled_paths: set[Path] = set()
    layout = "expected eduhub/skills/<owner>/<skill-name>/ holding SKILL.md and eduhub.json"
    for namespace in sorted(SKILLS_DIR.iterdir()) if SKILLS_DIR.is_dir() else []:
        if namespace.name.startswith(".") and namespace.is_file():
            continue
        if namespace.is_symlink() or not namespace.is_dir():
            errors.append(f"{namespace.relative_to(ROOT).as_posix()}: {layout}")
            continue
        for skill_dir in sorted(namespace.iterdir()):
            rel = skill_dir.relative_to(ROOT).as_posix()
            if skill_dir.is_symlink() or not skill_dir.is_dir():
                errors.append(f"{rel}: {layout}")
                continue
            key = skill_dir.relative_to(SKILLS_DIR).as_posix().lower()
            if key in seen:
                errors.append(f"{rel}: duplicate skill identifier")
            seen.add(key)
            errors.extend(validate_skill_dir(skill_dir, bundled_paths, seen_references))
    for path in PACKAGES_DIR.rglob("*"):
        if path.is_symlink() or (path.is_file() and path not in bundled_paths):
            errors.append(f"{path.relative_to(ROOT)}: unexpected file in registry archives")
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
    if author_id <= 0:
        return ["A positive GitHub user ID is required for ownership verification."]
    base_policy = git_show_json(base_ref, "eduhub/MAINTAINERS.json") or {}
    maintainers = {str(user).lower() for user in base_policy.get("maintainers", [])}
    author = author_login.strip().lower()
    if author in maintainers:
        print(f"Using the base revision's maintainer permissions for @{author_login}.")
        return []

    protected = {
        "eduhub/MAINTAINERS.json",
        ".github/workflows/eduhub-ownership.yml",
        "scripts/validate_eduhub.py",
        "deeptutor/services/skill/spec.py",
    }
    # Authorize a move as two independent changes. Both the source record and
    # the destination namespace retain their own permission checks.
    output = subprocess.check_output(
        [
            "git",
            "diff",
            "--no-renames",
            "--name-status",
            "-z",
            f"{base_ref}...HEAD",
            "--",
            "eduhub",
            "docs/public/eduhub",
            *sorted(protected),
        ],
        cwd=ROOT,
    )
    fields = output.decode("utf-8", errors="surrogateescape").split("\0")[:-1]
    errors = []
    records: dict[str, list[str]] = {}
    for _status, path in zip(fields[::2], fields[1::2]):
        if (
            path in protected
            or path.startswith("eduhub/packages/")
            or path == "docs/public/eduhub"
            or path.startswith("docs/public/eduhub/")
        ):
            errors.append(f"{path}: only maintainers may change this protected catalog path.")
            continue
        if not path.startswith("eduhub/skills/"):
            continue
        parts = path.split("/")
        if len(parts) < 5:
            errors.append(f"{path}: files must live inside eduhub/skills/<owner>/<skill-name>/.")
            continue
        records.setdefault("/".join(parts[:4]), []).append(path)

    # Every file in a skill folder is governed by that folder's eduhub.json.
    for record, paths in sorted(records.items()):
        card = f"{record}/{CARD_FILE}"
        original = git_show_json(base_ref, card)
        proposed = git_show_json("HEAD", card)
        if original is None and proposed is None:
            errors.append(f"{record}: a skill folder needs an {CARD_FILE} catalog card.")
            continue
        if original is None:
            if (
                "registry_release" in proposed
                or proposed.get("owner_provider", "github") != "github"
            ):
                errors.append(f"{card}: only maintainers may import a registry release.")
            if (
                str(proposed.get("owner", "")).lower() != author
                or proposed.get("owner_id") != author_id
            ):
                errors.append(
                    f"{card}: the new skill must use the PR author's GitHub login and ID."
                )
            continue

        owner_id = original.get("owner_id")
        is_owner = original.get("owner_provider", "github") == "github" and (
            owner_id == author_id or (owner_id == 0 and str(original["owner"]).lower() == author)
        )
        is_collab = author in {str(c).lower() for c in original.get("collaborators", [])}
        if not is_owner and not is_collab:
            errors.append(f"{record}: @{author_login} is not this skill's owner or collaborator.")
            continue
        if proposed is None:
            if not is_owner:
                errors.append(f"{record}: only the owner may delete or move this skill.")
            continue
        if proposed.get("registry_release") != original.get("registry_release") or proposed.get(
            "owner_provider", "github"
        ) != original.get("owner_provider", "github"):
            errors.append(f"{card}: only maintainers may change registry provenance.")
        if is_owner:
            if proposed.get("owner_id") != author_id:
                errors.append(f"{card}: the owner ID must remain the submitting user's GitHub ID.")
        elif any(
            proposed.get(key) != original.get(key) for key in ("owner", "owner_id", "collaborators")
        ):
            errors.append(
                f"{card}: collaborators cannot modify publisher or collaborator permissions."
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
            errors.extend(check_pr_ownership(args.base_ref, args.author_login, int(args.author_id)))

    if errors:
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1

    print("EduHub validation passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
