"""Publish checked Docs artifacts and reclaim named Cloudflare Worker Previews."""

import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import time
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import Request, urlopen

MARKER = "<!-- deeptutor-worker-preview -->"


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
    prs = run["pull_requests"]
    if not prs:
        head = run["head_repository"]
        query = urlencode(
            {"state": "open", "head": f"{head['owner']['login']}:{run['head_branch']}"}
        )
        prs = pages(f"pulls?{query}")
    matches = [
        p
        for p in prs
        if p["head"]["repo"]["id"] == run["head_repository"]["id"]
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


def comment(number, message, create=True):
    body = f"{MARKER}\n{message}"
    for item in pages(f"issues/{number}/comments"):
        if item["user"]["login"] == "github-actions[bot]" and item["body"].startswith(MARKER):
            if item["body"] != body:
                repo_api(f"issues/comments/{item['id']}", "-X", "PATCH", "-f", f"body={body}")
            return
    if create:
        repo_api(f"issues/{number}/comments", "-X", "POST", "-f", f"body={body}")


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


def publish(number, run, directory):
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
        for line in output:
            record = json.loads(line)
            if record["type"] == "preview":
                urls = record["preview_urls"]
                break
        else:
            raise RuntimeError("Wrangler did not report a preview deployment")
    if not urls:
        raise RuntimeError("Wrangler did not report a preview URL")
    url = urls[0]
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or not parsed.hostname.endswith(".workers.dev")
    ):
        raise ValueError("Expected a Cloudflare workers.dev preview URL")
    return url.rstrip("/")


def reconcile(number, run=None):
    if not re.fullmatch(r"[1-9][0-9]*", str(number)):
        raise ValueError("Expected a positive PR number")
    current = pull(number)
    if current["state"] == "closed":
        cleanup(number)
    elif run and current["head"]["sha"] == run["head_sha"]:
        with tempfile.TemporaryDirectory() as tmp:
            url = publish(number, run, Path(tmp))
        current = pull(number)
        if current["state"] == "closed":
            cleanup(number)
        elif current["head"]["sha"] == run["head_sha"]:
            comment(
                number,
                f"Docs preview · [English]({url}/) · [简体中文]({url}/zh-cn/)\n\n"
                f"PR head `{run['head_sha']}` · [Docs build]({run['html_url']})",
            )


def main():
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    if "workflow_run" in event:
        run = event["workflow_run"]
        number = matching_pr(run)
        if number:
            reconcile(number, run)
    elif "pull_request" in event:
        reconcile(event["pull_request"]["number"])
    elif event.get("inputs", {}).get("pr"):
        reconcile(event["inputs"]["pr"])
    else:
        for name in sorted(previews()):
            if re.fullmatch(r"pr-[1-9][0-9]*", name):
                reconcile(int(name[3:]))


if __name__ == "__main__":
    main()
