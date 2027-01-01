"""What leaves this installation when a skill is shared to EduHub, and what never does."""

from __future__ import annotations

from pathlib import Path
import sys

from pydantic import ValidationError
import pytest

from deeptutor.services.feedback import AccountStatus, FeedbackError, FiledIssue
from deeptutor.services.skill import share, share_format
from deeptutor.services.skill.service import SkillNotFoundError, SkillService

KEY = "sk-proj-" + "abcdefgh12345678"
CARD = {
    "name": "Note quiz",
    "summary": "Turns notes into a quiz.",
    "category": "academics",
    "license": "MIT",
}


class _Account:
    def __init__(self, login: str = "octocat") -> None:
        self.login = login

    async def named_status(self) -> AccountStatus:
        return AccountStatus(available=True, state="connected", login=self.login)


@pytest.fixture
def library(tmp_path: Path) -> SkillService:
    builtin = tmp_path / "builtin" / "pdf"
    builtin.mkdir(parents=True)
    (builtin / "SKILL.md").write_text("---\nname: pdf\ndescription: x\n---\n\nx\n")
    service = SkillService(root=tmp_path / "library", builtin_root=tmp_path / "builtin")
    service.create("note-quiz", "Turn notes into a quiz.", "# Quiz\n\nAsk five questions.")
    return service


def _write(library: SkillService, path: str, content: str | bytes) -> None:
    target = library.root / "note-quiz" / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content.encode("utf-8") if isinstance(content, str) else content)


def test_only_readable_files_are_published_and_the_rest_is_named(library) -> None:
    _write(library, "references/样例.md", "示例")
    _write(library, "logo.png", b"\x89PNG")
    _write(library, "gbk.csv", "中文".encode("gbk"))
    _write(library, "eduhub.json", "{}")
    _write(library, ".env", "TOKEN=1")
    _write(library, ".git/config", "x")
    review = share.review_skill(library, "note-quiz", "")
    assert review.files == ["SKILL.md", "references/样例.md"]
    assert review.left_out == ["gbk.csv", "logo.png"]
    assert (review.fits, review.keys, review.origin) == (True, [], "")


@pytest.mark.skipif(sys.platform == "win32", reason="symbolic links need extra rights")
def test_a_link_never_carries_a_file_from_outside(library, tmp_path) -> None:
    (tmp_path / "outside").mkdir()
    (tmp_path / "outside" / "diary.md").write_text("private")
    (library.root / "note-quiz" / "diary.md").symlink_to(tmp_path / "outside" / "diary.md")
    (library.root / "note-quiz" / "folder").symlink_to(tmp_path / "outside")
    review = share.review_skill(library, "note-quiz", "")
    assert review.files == ["SKILL.md"]
    assert review.left_out == ["diary.md", "folder"]


@pytest.mark.parametrize("name", ["pdf", "missing"])
def test_only_the_users_own_skills_can_be_shared(library, name: str) -> None:
    with pytest.raises(SkillNotFoundError):
        share.review_skill(library, name, "octocat")


def test_a_key_is_located_and_stops_the_share(library) -> None:
    _write(library, "setup.md", f"Run it.\nexport KEY={KEY}\n")
    assert share.review_skill(library, "note-quiz", "").keys == ["setup.md:2"]
    with pytest.raises(FeedbackError) as refused:
        share.build_issue(share._collect(library, "note-quiz"), share.ShareCard(**CARD))
    assert refused.value.code == "skill_keys"
    assert KEY not in str(refused.value)


def test_a_skill_too_large_for_an_issue_is_refused(library) -> None:
    noise = "".join(chr(0x4E00 + (n * 7919) % 20000) for n in range(40_000))
    _write(library, "big.md", noise)
    assert share.review_skill(library, "note-quiz", "").fits is False
    with pytest.raises(FeedbackError) as refused:
        share.build_issue(share._collect(library, "note-quiz"), share.ShareCard(**CARD))
    assert refused.value.code == "skill_too_large"


def test_the_issue_holds_the_open_format_and_the_chosen_license(library) -> None:
    text = (
        "---\nname: Old Name\ndescription: Quiz.\ntags: [eduhub, study]\nlicense: X\n---\n\n# Go\n"
    )
    _write(library, "SKILL.md", text)
    card = share.ShareCard(**{**CARD, "name": " Note \n quiz ", "tags": ["study", " ", "study"]})
    title, body = share.build_issue(share._collect(library, "note-quiz"), card)
    assert title == "[EduHub]: Share note-quiz"
    name, entry, files = share_format.read(body)
    assert name == "note-quiz"
    assert entry == {**CARD, "tags": ["study"]}
    assert files["SKILL.md"] == (
        "---\nname: note-quiz\ndescription: Quiz.\nlicense: MIT\nmetadata:\n  tags: study\n"
        "---\n\n# Go\n"
    )
    # People see the entry; the package stays out of sight.
    assert share_format.detach(body).startswith("**Note quiz**\n\nTurns notes into a quiz.")


def test_the_default_summary_has_to_be_english(library) -> None:
    card = share.ShareCard(**{**CARD, "summary": "把笔记变成小测验。"})
    with pytest.raises(FeedbackError) as refused:
        share.build_issue(share._collect(library, "note-quiz"), card)
    assert refused.value.code == "summary_english"


@pytest.mark.parametrize(
    "change",
    [
        {"name": "  "},
        {"category": "games"},
        {"summaries": {"de": "Ein Quiz."}},
        {"tags": ["x" * 40]},
        {"license": ""},
    ],
)
def test_an_incomplete_entry_is_not_accepted(change: dict) -> None:
    with pytest.raises(ValidationError):
        share.ShareCard(**{**CARD, **change})


def test_a_skill_without_a_description_is_refused(library) -> None:
    _write(library, "SKILL.md", "# Only a body\n")
    with pytest.raises(FeedbackError) as refused:
        share.review_skill(library, "note-quiz", "")
    assert refused.value.code == "skill_incomplete"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "origin,foreign",
    [
        ({"hub": "eduhub", "slug": "quiz", "owner_handle": "hubot"}, "hubot/quiz"),
        ({"hub": "clawhub", "slug": "quiz", "owner_handle": "octocat"}, "octocat/quiz"),
        ({"hub": "eduhub", "slug": "quiz"}, "quiz"),
        ({"hub": "eduhub", "slug": "quiz", "owner_handle": "Octocat"}, ""),
    ],
)
async def test_an_imported_skill_is_shared_only_by_its_publisher(
    library, monkeypatch, origin: dict, foreign: str
) -> None:
    sent: list[str] = []

    async def open_issue(title, _body, _account) -> FiledIssue:
        sent.append(title)
        return FiledIssue(number=42, url="https://github.com/HKUDS/DeepTutor/issues/42")

    monkeypatch.setattr(share, "open_issue", open_issue)
    library.record_hub_origin("note-quiz", origin)
    assert share.review_skill(library, "note-quiz", "octocat").origin == foreign
    # Before an account is connected nobody can tell whose skill it is.
    assert share.review_skill(library, "note-quiz", "").origin != ""
    card = share.ShareCard(**CARD)
    if foreign:
        with pytest.raises(FeedbackError) as refused:
            await share.share_skill(library, "note-quiz", card, _Account())
        assert refused.value.code == "skill_not_yours"
        assert sent == []
    else:
        filed = await share.share_skill(library, "note-quiz", card, _Account())
        assert filed.number == 42
        assert sent == ["[EduHub]: Share note-quiz"]


@pytest.mark.asyncio
async def test_the_model_reads_the_files_and_writes_a_first_entry(library, monkeypatch) -> None:
    from deeptutor.services import llm

    asked: list[dict] = []

    async def complete(**kwargs) -> str:
        asked.append(kwargs)
        return """{"name": "Note quiz", "local_name": "笔记测验", "summary": "Makes  a quiz.",
            "local_summary": "出测验。", "category": "games", "tags": ["study", 3, "study"],
            "notes": ["score.md 里有同学的名字。"]}"""

    monkeypatch.setattr(llm, "complete", complete)
    _write(library, "score.md", "张三 90")
    entry = await share.suggest_card(library, "note-quiz", "zh")
    assert "=== score.md ===\n张三 90" in asked[0]["prompt"]
    assert "中文" in asked[0]["system_prompt"]
    assert entry.model_dump() == {
        "name": "Note quiz",
        "name_zh": "笔记测验",
        "summary": "Makes a quiz.",
        "summaries": {"zh": "出测验。"},
        # Not a category EduHub has, so the person chooses.
        "category": "",
        "tags": ["study"],
        "notes": ["score.md 里有同学的名字。"],
    }
    # EduHub has no German summaries.
    german = await share.suggest_card(library, "note-quiz", "de")
    assert (german.name_zh, german.summaries) == ("", {})


@pytest.mark.asyncio
async def test_a_model_that_fails_leaves_the_entry_to_the_person(library, monkeypatch) -> None:
    from deeptutor.services import llm

    async def complete(**_kwargs) -> str:
        raise RuntimeError("no model configured")

    monkeypatch.setattr(llm, "complete", complete)
    with pytest.raises(FeedbackError) as failed:
        await share.suggest_card(library, "note-quiz", "en")
    assert failed.value.code == "draft_failed"
