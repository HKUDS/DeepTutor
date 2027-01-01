"""What an issue says, where it goes and what a failure means."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
from urllib.parse import parse_qs, urlsplit

import httpx
from pydantic import ValidationError
import pytest
import yaml

from deeptutor.services.app_update import Installation
from deeptutor.services.feedback import (
    FeedbackDraft,
    build_report,
    file_issue,
    report,
)
from deeptutor.services.feedback.account import FeedbackError

ROOT = Path(__file__).resolve().parents[3]
ISSUES = "/repos/HKUDS/DeepTutor/issues"


@pytest.fixture(autouse=True)
def _desktop_on_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        report,
        "detect_installation",
        lambda: Installation("desktop", "1.8.0", False, "", ""),
    )
    monkeypatch.setattr(report.platform, "system", lambda: "Windows")
    monkeypatch.setattr(report.platform, "platform", lambda **_kwargs: "Windows-11")


class _Account:
    def __init__(self) -> None:
        self.rejected = ""

    async def access_token(self) -> str:
        return "ghu_token"

    def reject(self, access: str) -> None:
        self.rejected = access


def _draft(**fields) -> FeedbackDraft:
    return FeedbackDraft(**{"kind": "bug", "content": "It spins forever.", **fields})


def test_the_report_carries_the_facts_a_maintainer_asks_for() -> None:
    preview = build_report(_draft(page="/settings/llm", language="zh"))
    assert preview.title == "It spins forever"
    for line in (
        "### Describe the bug",
        "It spins forever.",
        "- DeepTutor Version: 1.8.0",
        "- Installed as: Desktop app",
        "- Operating System: Windows-11",
        "- Page: `/settings/llm`",
        "- Interface language: zh",
    ):
        assert line in preview.body.splitlines()


@pytest.mark.parametrize(
    "content,title",
    [
        ("# 一直转圈。换了浏览器也一样。", "一直转圈"),
        ("Support v1.2 exports. It would help.", "Support v1.2 exports"),
        ("\n\n- Why does it stop? I waited.", "Why does it stop?"),
        ("x" * 200, "x" * 79 + "…"),
    ],
)
def test_a_title_is_suggested_from_the_first_sentence(content: str, title: str) -> None:
    assert build_report(_draft(content=content)).title == title


@pytest.mark.parametrize(
    "secret",
    [
        "sk-proj-abcdefghijklmnop1234",
        "ghp_abcdefghijklmnop1234",
        "AIzaSyA1234567890abcdefghij",
        "tvly-abcdefghijklmnop1234",
    ],
)
def test_pasted_keys_never_become_public(secret: str) -> None:
    preview = build_report(_draft(content=f"key={secret} fails", title=f"{secret} fails"))
    assert secret not in preview.model_dump_json()
    assert "key=[removed key] fails" in preview.body


def test_ordinary_long_words_are_left_alone() -> None:
    text = "See web/components/settings/QuickModelSetupWorkspace.tsx and risk-assessment-of-tasks"
    assert text in build_report(_draft(content=text)).body


@pytest.mark.parametrize("page", ["/chat/a b", "/chat?x=1", "javascript:x", "/A"])
def test_only_plain_page_paths_are_accepted(page: str) -> None:
    with pytest.raises(ValidationError):
        _draft(page=page)


@pytest.mark.parametrize("kind", ["bug", "idea", "question", "docs"])
def test_the_web_form_matches_the_repository_templates(kind: str) -> None:
    form = report._FORMS[kind]
    template = yaml.safe_load(
        (ROOT / ".github" / "ISSUE_TEMPLATE" / form.template).read_text(encoding="utf-8")
    )
    field = next(item for item in template["body"] if item.get("id") == form.field)
    assert field["type"] == "textarea"
    assert field["attributes"]["label"] == form.heading
    assert template["title"].strip() == form.prefix.strip()

    preview = build_report(_draft(kind=kind))
    query = parse_qs(urlsplit(preview.web_url).query)
    assert query["template"] == [form.template]
    assert query["title"] == [f"{form.prefix}It spins forever"]
    assert query[form.field][0].startswith("It spins forever.\n\n- DeepTutor Version")
    assert preview.web_url_filled is True


def test_text_too_long_for_a_link_is_left_to_the_clipboard() -> None:
    preview = build_report(_draft(content="很长" * 2000))
    assert preview.web_url_filled is False
    assert len(preview.web_url) < 2000


@pytest.mark.asyncio
async def test_the_issue_is_filed_under_the_connected_name(github) -> None:
    url = "https://github.com/HKUDS/DeepTutor/issues/42"
    github.answer(ISSUES, (201, {"number": 42, "html_url": url}))
    draft = _draft(kind="idea", title="Dark\nmode")
    filed = await file_issue(draft, _Account())
    assert (filed.number, filed.url) == (42, url)
    [(path, body, authorization)] = github.calls
    assert (path, authorization) == (ISSUES, "Bearer ghu_token")
    # What was previewed is what is sent, plus the prefix the templates use.
    assert body == {"title": "[Feature Request]: Dark mode", "body": build_report(draft).body}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "answer,code",
    [
        ((401, {}), "github_reconnect"),
        ((403, {}), "github_refused"),
        ((404, {}), "github_refused"),
        ((422, {}), "github_refused"),
        ((502, {}), "github_unconfirmed"),
        (httpx.ConnectError("offline"), "github_unreachable"),
        (httpx.ReadTimeout("slow"), "github_unconfirmed"),
    ],
)
async def test_failures_say_whether_the_issue_may_exist(github, answer, code: str) -> None:
    github.answer(ISSUES, *[answer] * 3)
    account = _Account()
    with pytest.raises(FeedbackError) as failed:
        await file_issue(_draft(), account)
    assert failed.value.code == code
    assert account.rejected == ("ghu_token" if code == "github_reconnect" else "")
    # Only a request that never left is repeated.
    assert len(github.calls) == (3 if code == "github_unreachable" else 1)


@pytest.mark.asyncio
async def test_a_dropped_connection_is_tried_again(github) -> None:
    filed = (201, {"number": 42, "html_url": "https://github.com/HKUDS/DeepTutor/issues/42"})
    github.answer(ISSUES, httpx.ConnectError("reset"), httpx.ConnectTimeout("slow"), filed)
    assert (await file_issue(_draft(), _Account())).number == 42


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node.js")
def test_the_repository_reads_the_labels_from_the_report() -> None:
    script = (ROOT / ".github" / "scripts" / "issue-labeler.mjs").as_uri()
    bodies = [build_report(_draft(kind=kind)).body for kind in ("bug", "idea", "question", "docs")]
    result = subprocess.run(
        [
            "node",
            "--input-type=module",
            "-e",
            f"import {{ labelsFor }} from {json.dumps(script)};"
            "console.log(JSON.stringify(JSON.parse(process.argv[1]).map(labelsFor)))",
            json.dumps(bodies),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    assert json.loads(result.stdout) == [
        [kind, "desktop", "windows"] for kind in ("bug", "enhancement", "question", "documentation")
    ]
