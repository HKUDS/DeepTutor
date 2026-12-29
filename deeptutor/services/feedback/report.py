"""Write feedback up as an issue and file it under its author's name."""

from __future__ import annotations

from dataclasses import dataclass
import platform
import re
from typing import Literal
from urllib.parse import urlencode

import httpx
from pydantic import BaseModel, Field, field_validator

from deeptutor.services.app_update import detect_installation

from .account import FeedbackAccount, FeedbackError, github_client

REPOSITORY = "HKUDS/DeepTutor"
_ISSUES_API = f"https://api.github.com/repos/{REPOSITORY}/issues"
_NEW_ISSUE_PAGE = f"https://github.com/{REPOSITORY}/issues/new"

FeedbackKind = Literal["bug", "idea", "question", "docs"]

_TITLE_CHARS = 80
# Beyond this GitHub may answer 414, so the text has to be pasted instead.
_WEB_URL_CHARS = 7000


@dataclass(frozen=True)
class _Form:
    """How one kind of feedback maps to ``.github/ISSUE_TEMPLATE``."""

    template: str
    field: str
    prefix: str
    heading: str


_FORMS: dict[str, _Form] = {
    "bug": _Form("bug_report.yml", "description", "[Bug]: ", "Describe the bug"),
    "idea": _Form(
        "feature_request.yml",
        "feature_request_description",
        "[Feature Request]: ",
        "Feature Request Description",
    ),
    "question": _Form("question.yml", "question", "[Question]: ", "Your Question"),
    "docs": _Form("docs.yml", "problem", "[Docs]: ", "What's wrong?"),
}

_INSTALL_NAMES = {
    "desktop": "Desktop app",
    "docker": "Docker",
    "pypi": "pip",
    "source": "Source checkout",
}
_SYSTEM_NAMES = {"Darwin": "macos", "Windows": "windows", "Linux": "linux"}

# Issues are public, and people paste what they have on screen.
_SECRET = re.compile(
    r"\b(?:sk|pk|rk|xai|gsk|tvly|hf|gh[opusr]|github_pat|AKIA|AIza)[-_A-Za-z0-9]{16,}"
    r"|(?<=Bearer )[-._A-Za-z0-9]{16,}",
)


class FeedbackDraft(BaseModel):
    kind: FeedbackKind
    content: str = Field(min_length=1, max_length=20_000)
    title: str = Field(default="", max_length=200)
    page: str = Field(default="", max_length=120, pattern=r"^(?:/[a-z0-9/_-]*)?$")
    language: str = Field(default="", max_length=20, pattern=r"^[A-Za-z-]*$")

    @field_validator("content", "title")
    @classmethod
    def _without_secrets(cls, value: str) -> str:
        return _SECRET.sub("[removed key]", value.strip())


class FeedbackPreview(BaseModel):
    """Exactly what becomes public, plus the same report as a GitHub form."""

    title: str
    body: str
    web_url: str
    web_url_filled: bool


class FiledIssue(BaseModel):
    number: int
    url: str


def _suggested_title(content: str) -> str:
    line = next((line for line in content.splitlines() if line.strip()), "")
    line = re.sub(r"^[\s#>*-]+", "", line).strip()
    sentence = re.split(r"(?<=[。！？!?])|(?<=\.)\s", line, maxsplit=1)[0].strip()
    title = sentence.rstrip("。.") or line
    return title if len(title) <= _TITLE_CHARS else f"{title[: _TITLE_CHARS - 1].rstrip()}…"


def _environment(draft: FeedbackDraft) -> tuple[list[str], str]:
    installation = detect_installation()
    lines = [
        f"- DeepTutor Version: {installation.current_version}",
        f"- Installed as: {_INSTALL_NAMES.get(installation.mode, 'Unknown')}",
        f"- Operating System: {platform.platform(aliased=True, terse=True)}",
        f"- Python Version: {platform.python_version()}",
    ]
    if draft.page:
        lines.append(f"- Page: `{draft.page}`")
    if draft.language:
        lines.append(f"- Interface language: {draft.language}")
    system = _SYSTEM_NAMES.get(platform.system(), "other")
    return lines, f"kind={draft.kind} install={installation.mode} os={system}"


def build_report(draft: FeedbackDraft) -> FeedbackPreview:
    form = _FORMS[draft.kind]
    title = " ".join(draft.title.split()) or _suggested_title(draft.content)
    environment, facts = _environment(draft)
    details = "\n".join(environment)
    # `.github/scripts/issue-labeler.mjs` reads the last line: GitHub ignores
    # labels sent by people who cannot push to the repository.
    body = (
        f"### {form.heading}\n\n{draft.content}\n\n"
        f"### Environment\n\n{details}\n\n"
        "_Sent from the feedback form in DeepTutor._\n\n"
        f"<!-- deeptutor-feedback {facts} -->"
    )
    query = {"template": form.template, "title": form.prefix + title}
    filled = f"{_NEW_ISSUE_PAGE}?" + urlencode(
        {**query, form.field: f"{draft.content}\n\n{details}"}
    )
    fits = len(filled) <= _WEB_URL_CHARS
    return FeedbackPreview(
        title=title,
        body=body,
        web_url=filled if fits else f"{_NEW_ISSUE_PAGE}?{urlencode(query)}",
        web_url_filled=fits,
    )


async def file_issue(draft: FeedbackDraft, account: FeedbackAccount) -> FiledIssue:
    """Open the issue as the connected person."""
    report = build_report(draft)
    access = await account.access_token()
    try:
        async with github_client() as client:
            response = await client.post(
                _ISSUES_API,
                headers={
                    "Accept": "application/vnd.github+json",
                    "Authorization": f"Bearer {access}",
                    "X-GitHub-Api-Version": "2022-11-28",
                },
                json={"title": _FORMS[draft.kind].prefix + report.title, "body": report.body},
            )
    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.ProxyError) as exc:
        raise FeedbackError("github_unreachable", "GitHub did not answer.") from exc
    except httpx.HTTPError as exc:
        # The request left this machine, so the issue may exist already.
        raise FeedbackError("github_unconfirmed", "GitHub did not confirm the issue.") from exc

    if response.status_code == 401:
        account.reject(access)
        raise FeedbackError("github_reconnect", "Connect your GitHub account again.", 409)
    if response.status_code >= 500:
        raise FeedbackError("github_unconfirmed", "GitHub did not confirm the issue.")
    if response.status_code != 201:
        raise FeedbackError(
            "github_refused", f"GitHub refused the issue: HTTP {response.status_code}", 409
        )
    issue = response.json()
    return FiledIssue(number=int(issue["number"]), url=str(issue["html_url"]))
