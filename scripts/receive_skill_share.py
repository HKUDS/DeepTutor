#!/usr/bin/env python3
"""Turn a skill shared from DeepTutor into a pull request against ``dev``.

``.github/workflows/eduhub-share.yml`` runs this when an issue written by
``deeptutor/services/skill/share.py`` is opened:

    receive_skill_share.py prepare <result.json>   # unpack, check, commit; no token
    receive_skill_share.py publish <result.json>   # open the pull request, answer

The issue is untrusted. Its author's GitHub account is not: the skill is only
ever written to that account's own folder. The files are data and are never run.
"""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import time
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
BASE_BRANCH = "dev"
BRANCH_PREFIX = "eduhub-share"
MAX_OPEN_SHARES = 3
STATUS_NAME = "EduHub share"
BOT = "github-actions[bot]"
BOT_EMAIL = "41898282+github-actions[bot]@users.noreply.github.com"
SCRIPT_SUFFIXES = {".py", ".js", ".mjs", ".ts", ".sh", ".rb", ".lua", ".r", ".html", ".htm"}
CARD_KEYS = ("name", "name_zh", "summary", "summaries", "category", "tags", "license")
# What an update keeps from the published entry.
KEPT_KEYS = ("collaborators", "repo_url", "registry_release")


class Rejected(Exception):
    """The sharer has to change something first."""


def _load(name: str, path: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    if spec is None or spec.loader is None:
        raise SystemExit(f"Cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _issue() -> dict[str, Any]:
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
    return event["issue"]


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=ROOT, check=True, stdout=subprocess.PIPE, text=True
    ).stdout.strip()


# ── prepare ─────────────────────────────────────────────────────────────────


def _record(skills: Path, login: str, slug: str) -> Path:
    """The skill's folder, reusing the account's folder whatever its letter case."""
    owner = next((d.name for d in skills.iterdir() if d.name.lower() == login.lower()), login)
    return skills / owner / slug


def _published(record: Path) -> tuple[dict[str, Any] | None, dict[str, str]]:
    if not record.is_dir():
        return None, {}
    files = {
        path.relative_to(record).as_posix(): path.read_text(encoding="utf-8")
        for path in record.rglob("*")
        if path.is_file()
    }
    return json.loads(files.pop("eduhub.json")), files


def next_version(card: dict[str, Any] | None) -> str:
    if card is None:
        return "1.0.0"
    match = re.match(r"(\d+)\.(\d+)\.(\d+)", str(card.get("version")))
    major, minor, patch = map(int, match.groups()) if match else (1, 0, 0)
    taken = (card.get("registry_release") or {}).get("versions", [])
    while True:
        patch += 1
        if (version := f"{major}.{minor}.{patch}") not in taken:
            return version


def _write(record: Path, card: dict[str, Any], files: dict[str, str]) -> None:
    if record.exists():
        shutil.rmtree(record)
    entry = json.dumps(card, ensure_ascii=False, indent=2) + "\n"
    for path, text in {**files, "eduhub.json": entry}.items():
        target = record / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")


def prepare_share(issue: dict[str, Any]) -> dict[str, Any]:
    """Commit the shared skill on top of the current branch, or raise ``Rejected``."""
    share_format = _load("eduhub_share_format", "deeptutor/services/skill/share_format.py")
    validator = _load("eduhub_validator", "scripts/validate_eduhub.py")
    login, user_id = issue["user"]["login"], int(issue["user"]["id"])
    try:
        slug, shared, files = share_format.read(issue["body"] or "")
    except share_format.ShareFormatError as exc:
        raise Rejected(str(exc)) from exc
    if not validator.SKILL_SPEC.is_valid_name(slug):
        raise Rejected("The skill's name may hold only a-z, 0-9 and single hyphens.")
    files.pop("eduhub.json", None)

    record = _record(validator.SKILLS_DIR, login, slug)
    old_card, old_files = _published(record)
    kept = {key: old_card[key] for key in KEPT_KEYS if key in old_card} if old_card else {}
    card = {
        "owner": record.parent.name,
        "owner_id": user_id,
        "collaborators": [],
        **{key: shared[key] for key in CARD_KEYS if key in shared},
        **kept,
    }
    if old_card and old_files == files and all(old_card.get(k) == v for k, v in card.items()):
        raise Rejected("EduHub already has this version of the skill.")
    card["updated_at"] = int(time.time() * 1000)
    card["version"] = next_version(old_card)

    # The rest of the catalog is not the sharer's to fix.
    known = set(validator.validate_all_schemas())
    _write(record, card, files)
    problems = [error for error in validator.validate_all_schemas() if error not in known]
    if problems:
        raise Rejected("\n".join(problems))

    folder = record.relative_to(ROOT).as_posix()
    base = _git("rev-parse", "HEAD")
    # -f: the repository ignores names such as data/ that a skill may use.
    _git("add", "-f", "-A", "--", folder)
    author = f"{login} <{user_id}+{login}@users.noreply.github.com>"
    message = f"feat(eduhub): share {slug} {card['version']}\n\nShared in #{issue['number']}."
    identity = ["-c", f"user.name={BOT}", "-c", f"user.email={BOT_EMAIL}"]
    _git(*identity, "commit", "--quiet", f"--author={author}", "-m", message)
    problems = validator.check_pr_ownership(base, login, user_id)
    if problems:
        raise Rejected("\n".join(problems))
    return {
        "slug": slug,
        "folder": folder,
        "version": card["version"],
        "previous": old_card["version"] if old_card else "",
        "files": len(files),
        "scripts": sorted(
            path for path in files if PurePosixPath(path).suffix.lower() in SCRIPT_SUFFIXES
        ),
        "commit": _git("rev-parse", "HEAD"),
    }


# ── publish ─────────────────────────────────────────────────────────────────


def _api(method: str, path: str, **fields: Any) -> Any:
    result = subprocess.run(
        ["gh", "api", "--method", method, f"repos/{os.environ['GITHUB_REPOSITORY']}/{path}"]
        + (["--input", "-"] if fields else []),
        input=json.dumps(fields) if fields else None,
        check=True,
        stdout=subprocess.PIPE,
        text=True,
    )
    return json.loads(result.stdout)


def _open_shares(user_id: int) -> dict[str, int]:
    """The open pull request of each branch this person's shares are waiting on."""
    repository = os.environ["GITHUB_REPOSITORY"]
    prefix = f"{BRANCH_PREFIX}/{user_id}/"
    found: dict[str, int] = {}
    page = 1
    while pulls := _api("GET", f"pulls?state=open&base={BASE_BRANCH}&per_page=100&page={page}"):
        for pull in pulls:
            source = pull["head"].get("repo") or {}
            if source.get("full_name") == repository and pull["head"]["ref"].startswith(prefix):
                found[pull["head"]["ref"]] = pull["number"]
        page += 1
    return found


def _answer(issue: dict[str, Any], comment: str, reason: str) -> None:
    """Reply, take the package out of the issue and close it."""
    share_format = _load("eduhub_share_format", "deeptutor/services/skill/share_format.py")
    number = issue["number"]
    _api("POST", f"issues/{number}/comments", body=comment)
    body = share_format.detach(issue["body"] or "")
    changes = {} if body is None else {"body": body}
    _api("PATCH", f"issues/{number}", state="closed", state_reason=reason, **changes)


def _pull_text(issue: dict[str, Any], share: dict[str, Any], run_url: str) -> str:
    change = (
        f"Update from {share['previous']} to {share['version']}"
        if share["previous"]
        else f"New skill, version {share['version']}"
    )
    scripts = ", ".join(f"`{path}`" for path in share["scripts"]) or "none"
    return (
        f"@{issue['user']['login']} shared this skill from DeepTutor in #{issue['number']}.\n\n"
        f"- {change}\n"
        f"- Folder: `{share['folder']}`\n"
        f"- Files: {share['files']}\n"
        f"- Scripts: {scripts}\n\n"
        "Before merging, read `SKILL.md` and every script: an agent follows them once they are "
        "installed.\n\n"
        f"[This run]({run_url}) checked the catalog rules and the author's ownership. GitHub "
        "starts no other checks for a pull request that a workflow opens. To run them, close it "
        "and open it again."
    )


def publish_share(issue: dict[str, Any], share: dict[str, Any]) -> str:
    """Push the prepared commit and return the pull request's address."""
    user_id = int(issue["user"]["id"])
    branch = f"{BRANCH_PREFIX}/{user_id}/{share['slug']}"
    waiting = _open_shares(user_id)
    if branch not in waiting and len(waiting) >= MAX_OPEN_SHARES:
        links = ", ".join(f"#{number}" for number in sorted(waiting.values()))
        raise Rejected(
            f"You already have {len(waiting)} skills waiting for review ({links}). "
            "Share this one again when one of them is done."
        )

    server, repository = os.environ["GITHUB_SERVER_URL"], os.environ["GITHUB_REPOSITORY"]
    run_url = f"{server}/{repository}/actions/runs/{os.environ['GITHUB_RUN_ID']}"
    text = _pull_text(issue, share, run_url)
    title = f"feat(eduhub): share {share['slug']} by @{issue['user']['login']}"
    _git("push", "--quiet", "--force", "origin", f"{share['commit']}:refs/heads/{branch}")
    if branch in waiting:
        pull = _api("PATCH", f"pulls/{waiting[branch]}", title=title, body=text)
    else:
        pull = _api("POST", "pulls", title=title, body=text, head=branch, base=BASE_BRANCH)
    _api(
        "POST",
        f"statuses/{share['commit']}",
        state="success",
        context=STATUS_NAME,
        description="Catalog rules and ownership checked",
        target_url=run_url,
    )
    return pull["html_url"]


def publish(issue: dict[str, Any], result: dict[str, Any]) -> None:
    if result.get("ignored"):
        return
    problem = result.get("rejected")
    if problem is None:
        try:
            url = publish_share(issue, result)
        except Rejected as exc:
            problem = str(exc)
        else:
            _answer(
                issue,
                f"Thank you for sharing! Your skill is waiting for review in {url}. After a "
                "maintainer merges it, it appears on EduHub with the next site update.\n\n"
                "To change something, edit the skill in DeepTutor and share it again.\n\n"
                f"谢谢分享！技能正在等待审核：{url}。维护者合并后，会在 EduHub 网站下次更新时上架。"
                "想修改的话，在 DeepTutor 里改好后再分享一次即可。",
                "completed",
            )
            return
    # Indented, so nothing in a file name is read as Markdown or notifies anyone.
    quoted = "\n".join(f"    {line[:300]}" for line in problem.splitlines()[:20])
    _answer(
        issue,
        "This skill cannot be added yet. Change the following in DeepTutor, then share it "
        f"again.\n\n技能暂时不能上架，请在 DeepTutor 里按下面的说明修改后再分享一次。\n\n{quoted}",
        "not_planned",
    )


def main() -> int:
    step, result_file = sys.argv[1], Path(sys.argv[2])
    issue = _issue()
    if step == "prepare":
        share_format = _load("eduhub_share_format", "deeptutor/services/skill/share_format.py")
        try:
            # An issue that only quotes the marker is an ordinary issue.
            shared = share_format.detach(issue["body"] or "") is not None
            result = prepare_share(issue) if shared else {"ignored": True}
        except Rejected as exc:
            result = {"rejected": str(exc)}
        result_file.write_text(json.dumps(result), encoding="utf-8")
        print(json.dumps(result, indent=2))
    elif step == "publish":
        publish(issue, json.loads(result_file.read_text(encoding="utf-8")))
    else:
        raise SystemExit(f"Unknown step: {step}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
