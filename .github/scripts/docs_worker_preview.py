"""Publish checked Docs artifacts and reclaim named Cloudflare Worker Previews."""

from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import time
from urllib.parse import quote, unquote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen

MARKER = "<!-- deeptutor-worker-preview -->"
STATE_PREFIX = "<!-- deeptutor-worker-preview-state "
SHA = re.compile(r"[a-f0-9]{40}")
DOCS_PATHS = {
    ".github/workflows/docs.yml",
    "deeptutor/api/router_index.json",
    "deeptutor/partners/config/schema.py",
    "scripts/export_docs_surface.py",
}
DOCS_DIRS = (
    "assets/figs/web-dev/",
    "deeptutor/modules/manifests/",
    "deeptutor/partners/channels/",
    "docs/",
)


def gh(*args):
    return subprocess.check_output(["gh", "api", *args], text=True)


def repo_api(path, *args):
    return gh(f"repos/{os.environ['GITHUB_REPOSITORY']}/{path}", *args)


def pages(path):
    return [item for page in json.loads(repo_api(path, "--paginate", "--slurp")) for item in page]


def pull(number):
    return json.loads(repo_api(f"pulls/{number}"))


def matching_pr(run):
    # GitHub may omit pull_requests on workflow_run events from forks.
    head = run.get("head_repository")
    if not head:
        return None
    prs = run["pull_requests"]
    if not prs:
        query = urlencode(
            {"state": "open", "head": f"{head['owner']['login']}:{run['head_branch']}"}
        )
        prs = pages(f"pulls?{query}")
    matches = [
        p
        for p in prs
        if (p["head"].get("repo") or {}).get("id") == head["id"]
        and p["head"]["sha"] == run["head_sha"]
        and p["head"]["ref"] == run["head_branch"]
    ]
    if len(matches) == 1:
        return matches[0]["number"]
    if len(matches) > 1:
        raise RuntimeError("Multiple PRs match this build")
    return None


def previews():
    account = quote(os.environ["CLOUDFLARE_ACCOUNT_ID"], safe="")
    worker = quote(os.environ["DOCS_PREVIEW_WORKER"], safe="")
    url = (
        f"https://api.cloudflare.com/client/v4/accounts/{account}/workers/workers/{worker}/previews"
    )
    names = set()
    page = 1
    while True:
        req = Request(
            f"{url}?page={page}&per_page=50",
            headers={"Authorization": "Bearer " + os.environ["CLOUDFLARE_API_TOKEN"]},
        )
        with urlopen(req, timeout=30) as response:
            data = json.load(response)
        if not data["success"]:
            raise RuntimeError("Could not list Worker Previews")
        names.update(item["name"] for item in data["result"])
        if page >= data["result_info"]["total_pages"]:
            return names
        page += 1


def find_comment(number):
    for item in pages(f"issues/{number}/comments"):
        if item["user"]["login"] == "github-actions[bot]" and item["body"].startswith(MARKER):
            return item
    return None


def comment(number, message, create=True, existing=None):
    body = f"{MARKER}\n{message}"
    existing = existing if existing is not None else find_comment(number)
    if existing:
        if existing["body"] != body:
            repo_api(f"issues/comments/{existing['id']}", "-X", "PATCH", "-f", f"body={body}")
    elif create:
        repo_api(f"issues/{number}/comments", "-X", "POST", "-f", f"body={body}")


def comment_state(existing):
    if existing:
        line = existing["body"].partition("\n")[2].partition("\n")[0]
        if line.startswith(STATE_PREFIX) and line.endswith(" -->"):
            return json.loads(line[len(STATE_PREFIX) : -4])
    return {}


def has_docs_changes(number):
    return any(
        name in DOCS_PATHS or name.startswith(DOCS_DIRS)
        for file in pages(f"pulls/{number}/files?per_page=100")
        for name in (file["filename"], file.get("previous_filename", ""))
    )


def safe_route(route):
    if not isinstance(route, str) or len(route) > 500:
        return False
    decoded = unquote(route)
    return (
        decoded.startswith("/")
        and "//" not in decoded
        and not set(decoded).intersection("\\?#\r\n\t\0")
        and not {".", ".."}.intersection(decoded.split("/"))
    )


def markdown_label(text):
    text = " ".join(text.split())[:120]
    return re.sub(r"([\\`*_{}\[\]()<>#+!|&~])", r"\\\1", text)


def changed_pages(number, changes, url):
    files_url = f"https://github.com/{os.environ['GITHUB_REPOSITORY']}/pull/{number}/files"
    languages = {"English": [], "简体中文": []}
    omitted = 0
    for page in changes.get("pages", []):
        if not isinstance(page, dict):
            continue
        route = page.get("route")
        status = page.get("status")
        if not safe_route(route) or status not in ("added", "modified", "deleted", "moved"):
            continue
        language = "简体中文" if route.startswith("/zh-cn/") else "English"
        lines = languages[language]
        if len(lines) == 5:
            omitted += 1
            continue
        title = page.get("title")
        label = markdown_label(title if isinstance(title, str) and title else route)
        if status == "deleted":
            source = page.get("source", "")
            target = files_url
            if isinstance(source, str) and source.startswith("docs/src/content/docs/"):
                target += "#diff-" + sha256(source.encode()).hexdigest()
            lines.append(f"- Deleted · [{label}]({target})")
            continue
        page_url = url + quote(unquote(route), safe="/-._~") + "?review=1"
        link = f"- {status.capitalize()} · [{label}]({page_url})"
        old_route = page.get("oldRoute")
        if status == "moved" and safe_route(old_route):
            link += f" (from {markdown_label(old_route)})"
        sections = []
        candidates = page.get("sections")
        for section in candidates[:4] if isinstance(candidates, list) else []:
            if not isinstance(section, dict):
                continue
            anchor, title = section.get("id"), section.get("title")
            if isinstance(anchor, str) and 0 < len(anchor) <= 250 and isinstance(title, str):
                target = f"{page_url}#{quote(anchor, safe='')}"
                sections.append(f"[{markdown_label(title) or 'Section'}]({target})")
        if sections:
            link += " · " + " · ".join(sections)
        lines.append(link)
    summary = []
    if any(languages.values()):
        summary.append("\n**Changed documentation**")
        for language, lines in languages.items():
            if lines:
                summary.extend((f"\n{language}", *lines))
    if omitted:
        summary.append(f"\n{omitted} more in [Changed pages]({url}/?review=1).")
    if changes.get("available") is False:
        summary.append("\nRendered comparison is unavailable for this build.")
    if changes.get("shared") is True:
        summary.append("\nShared documentation files changed. See the preview and source diff.")
    summary.append(f"\n[Files changed]({files_url})")
    return "\n".join(summary)


def report(number, existing, head, status, run=None, release=None, changes=None):
    old = comment_state(existing)
    state = {"head": head, "status": status}
    if run:
        state["run"] = [run["run_number"], run["run_attempt"]]
    last = release or old.get("published")
    if last:
        state["published"] = last
    lines = [f"{STATE_PREFIX}{json.dumps(state, separators=(',', ':'))} -->", "### Docs preview"]
    messages = {
        "pending": "Waiting for the docs build and preview deployment",
        "build-failed": "Docs build did not succeed",
        "publish-failed": "Preview deployment could not be verified",
        "ready": "Preview published",
        "no-docs": "No documentation changes detected",
    }
    status_line = f"{messages[status]} · PR head `{head}`"
    if run:
        status_line += f" · [Docs build]({run['html_url']})"
    publish_run = os.environ.get("GITHUB_RUN_ID")
    if status == "publish-failed" and publish_run:
        repo = os.environ["GITHUB_REPOSITORY"]
        workflow_url = f"https://github.com/{repo}/actions/runs/{publish_run}"
        status_line += f" · [Preview workflow]({workflow_url})"
    lines.extend(("", status_line))
    if release:
        url = release["url"]
        lines.extend(
            (
                "",
                f"[Latest preview]({release['latest']}/) · [English at this revision]({url}/)"
                f" · [简体中文]({url}/zh-cn/)",
            )
        )
        lines.append(changed_pages(number, changes, url))
    elif last:
        lines.extend(("", f"[Last verified preview]({last['url']}/) · `{last['head']}`"))
    comment(number, "\n".join(lines), existing=existing)


def wrangler(*args, cwd=None, env=None):
    subprocess.run(["npx", "--yes", "wrangler@4.135.0", *args], cwd=cwd, env=env, check=True)


def cleanup(number):
    name = f"pr-{number}"
    for delay in (1, 3, 8):
        if name not in previews():
            break
        wrangler(
            "preview",
            "delete",
            "--worker-name",
            os.environ["DOCS_PREVIEW_WORKER"],
            "--name",
            name,
            "--skip-confirmation",
        )
        time.sleep(delay)
    else:
        if name in previews():
            raise RuntimeError(f"Cloudflare still lists {name}")
    comment(number, "This PR is closed. Its Worker Preview has been removed.", create=False)


def download(number, run, directory, previous):
    site = directory / "site"
    subprocess.run(
        [
            "gh",
            "run",
            "download",
            str(run["id"]),
            "--repo",
            os.environ["GITHUB_REPOSITORY"],
            "--name",
            f"docs-preview-{run['run_attempt']}",
            "--dir",
            str(site),
        ],
        check=True,
    )
    for path in site.rglob("*"):
        mode = path.lstat().st_mode
        if not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
            raise ValueError("Expected static files only")
    if not (site / "index.html").is_file():
        raise ValueError("Artifact is missing the site entry point")
    metadata = site / "_preview"
    version = read_json_object(metadata / "version.json", 4_096)
    if (
        type(version.get("pr")) is not int
        or version["pr"] != number
        or version.get("head") != run["head_sha"]
        or any(not SHA.fullmatch(str(version.get(key, ""))) for key in ("head", "base", "merge"))
    ):
        raise ValueError("Artifact revision metadata does not match the pull request")
    changes_path = metadata / "diff.json"
    changes = read_json_object(changes_path, 1_048_576) if changes_path.exists() else {}
    if not isinstance(changes.get("pages", []), list):
        raise ValueError("Expected a list of changed docs pages")
    previous_file = metadata / "previous.json"
    previous_file.unlink(missing_ok=True)
    if previous:
        previous_file.write_text(
            json.dumps({key: previous[key] for key in ("url", "head", "merge") if key in previous}),
            encoding="utf-8",
        )
    return version, changes


def read_json_object(path, limit):
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"Preview metadata exceeds the limit: {path.name}")
    value = json.loads(data)
    if not isinstance(value, dict):
        raise ValueError(f"Expected a preview metadata object: {path.name}")
    return value


def preview_url(value):
    parsed = urlsplit(value)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or not parsed.hostname.endswith(".workers.dev")
        or parsed.netloc != parsed.hostname
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Expected a Cloudflare workers.dev preview URL")
    return value.rstrip("/")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def verify_deployment(url, version):
    # A fork controls the content and can configure redirects in the deployed artifact.
    opener = build_opener(NoRedirect())
    endpoint = Request(
        f"{url}/_preview/version.json?merge={version['merge']}",
        headers={"Cache-Control": "no-cache"},
    )
    for delay in (0, 2, 5):
        if delay:
            time.sleep(delay)
        try:
            with opener.open(endpoint, timeout=10) as response:
                if json.loads(response.read(4_097)) == version:
                    return
        except (OSError, ValueError):
            continue
    raise RuntimeError("Deployed preview does not serve the expected revision")


def publish(number, directory, version):
    config = {
        "name": os.environ["DOCS_PREVIEW_WORKER"],
        "compatibility_date": os.environ["DOCS_COMPATIBILITY_DATE"],
        "assets": {"directory": "./site"},
        "previews": {},
    }
    (directory / "wrangler.json").write_text(json.dumps(config))
    # Static asset upload progress can share stdout with Wrangler's --json output.
    output_path = directory / "wrangler-output.jsonl"
    wrangler(
        "preview",
        "--name",
        f"pr-{number}",
        "--ignore-base-config",
        "--json",
        cwd=directory,
        env={**os.environ, "WRANGLER_OUTPUT_FILE_PATH": str(output_path)},
    )
    with output_path.open(encoding="utf-8") as output:
        records = (json.loads(line) for line in output)
        deployment = next((item for item in records if item["type"] == "preview"), {})
    latest = deployment.get("preview_urls")
    fixed = deployment.get("deployment_urls")
    if not latest or not fixed:
        raise RuntimeError("Wrangler did not report both preview and deployment URLs")
    latest_url, fixed_url = preview_url(latest[0]), preview_url(fixed[0])
    if latest_url == fixed_url:
        raise RuntimeError("Wrangler did not report a distinct deployment URL")
    verify_deployment(fixed_url, version)
    verify_deployment(latest_url, version)
    return {
        "url": fixed_url,
        "latest": latest_url,
        "head": version["head"],
        "merge": version["merge"],
    }


def reconcile(number, run=None, event_head=None):
    if not re.fullmatch(r"[1-9][0-9]*", str(number)):
        raise ValueError("Expected a positive PR number")
    current = pull(number)
    if current["state"] == "closed":
        cleanup(number)
        return
    head = current["head"]["sha"]
    if run:
        event_head = run["head_sha"]
    if head != event_head:
        return
    existing = find_comment(number)
    state = comment_state(existing)
    if not run:
        if state.get("head") != head:
            if has_docs_changes(number):
                report(number, existing, head, "pending")
            elif existing:
                report(number, existing, head, "no-docs")
        return
    if state.get("head") == head and state.get("run"):
        order = [run["run_number"], run["run_attempt"]]
        if order < state["run"]:
            return
        if order == state["run"] and (
            state["status"] == "ready" or run.get("status") == "in_progress"
        ):
            return
    if run.get("status") == "in_progress":
        report(number, existing, head, "pending", run)
        return
    if run.get("conclusion") != "success":
        report(number, existing, head, "build-failed", run)
        return
    try:
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            version, changes = download(number, run, directory, state.get("published"))
            current = pull(number)
            if current["state"] == "closed":
                cleanup(number)
                return
            if current["head"]["sha"] != head:
                return
            release = publish(number, directory, version)
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError):
        current = pull(number)
        if current["state"] == "open" and current["head"]["sha"] == head:
            report(number, existing, head, "publish-failed", run)
        raise
    current = pull(number)
    if current["state"] == "closed":
        cleanup(number)
    elif current["head"]["sha"] == head:
        report(number, existing, head, "ready", run, release, changes)


def main():
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    if "workflow_run" in event:
        run = event["workflow_run"]
        number = matching_pr(run)
        if number:
            reconcile(number, run)
    elif "pull_request" in event:
        pr = event["pull_request"]
        event_head = pr["head"]["sha"] if event["action"] != "closed" else None
        reconcile(pr["number"], event_head=event_head)
    elif event.get("inputs", {}).get("pr"):
        reconcile(event["inputs"]["pr"])
    else:
        for name in sorted(previews()):
            if re.fullmatch(r"pr-[1-9][0-9]*", name):
                reconcile(int(name[3:]))


if __name__ == "__main__":
    main()
