"""A skill shared from the app becomes a pull request in its author's own folder."""

from __future__ import annotations

import base64
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import zlib

import pytest

from deeptutor.services.skill import share, share_format
from deeptutor.services.skill.service import SkillService

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = "scripts/receive_skill_share.py"
POLICY = (
    SCRIPT,
    "scripts/validate_eduhub.py",
    "scripts/catalog_summaries.py",
    "deeptutor/services/skill/spec.py",
    "deeptutor/services/skill/share_format.py",
    "eduhub/MAINTAINERS.json",
    "eduhub/legacy-summaries.json",
)
OCTOCAT = {"login": "octocat", "id": 583231}

pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or shutil.which("git") is None,
    reason="runs the way the Linux workflow does",
)

# Answers like GitHub from a file, and writes down what it was asked.
FAKE_GH = """\
#!{python}
import json, pathlib, sys
state = pathlib.Path({state!r})
data = json.loads(state.read_text())
method, path = sys.argv[3], sys.argv[4].removeprefix("repos/HKUDS/DeepTutor/")
fields = json.loads(sys.stdin.read()) if "--input" in sys.argv else {{}}
if method == "GET":
    answer = data["pulls"] if path.endswith("&page=1") else []
else:
    data["calls"].append([method, path, fields])
    answer = {{"html_url": "https://github.com/HKUDS/DeepTutor/pull/7"}}
state.write_text(json.dumps(data))
print(json.dumps(answer))
"""


class Repository:
    """A checkout of ``dev`` with the real policy, a remote and a stand-in for ``gh``."""

    def __init__(self, tmp_path: Path) -> None:
        self.path = tmp_path / "checkout"
        self.state = tmp_path / "github.json"
        self.state.write_text(json.dumps({"pulls": [], "calls": []}))
        self.event = tmp_path / "event.json"
        self.result = tmp_path / "result.json"
        for name in POLICY:
            target = self.path / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, target)
        (self.path / "eduhub" / "skills").mkdir()
        (self.path / "eduhub" / "skills" / ".gitkeep").touch()
        (self.path / ".gitignore").write_text("data/\n__pycache__/\n")
        self.git("init", "--quiet", "--initial-branch=dev")
        self.commit("catalog")
        remote = tmp_path / "remote.git"
        self.git("init", "--quiet", "--bare", str(remote))
        self.git("remote", "add", "origin", str(remote))
        self.git("push", "--quiet", "origin", "dev")
        self.remote = remote
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        gh = bin_dir / "gh"
        gh.write_text(FAKE_GH.format(python=sys.executable, state=str(self.state)))
        gh.chmod(0o755)
        self.env = {
            **os.environ,
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            "GITHUB_EVENT_PATH": str(self.event),
            "GITHUB_REPOSITORY": "HKUDS/DeepTutor",
            "GITHUB_SERVER_URL": "https://github.com",
            "GITHUB_RUN_ID": "99",
        }

    def git(self, *args: str, cwd: Path | None = None) -> str:
        return subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
            cwd=cwd or self.path,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    def commit(self, message: str) -> None:
        self.git("add", "-A")
        self.git("commit", "--quiet", "--no-verify", "-m", message)

    def receive(self, body: str, user: dict = OCTOCAT) -> dict:
        """Run both steps on a new issue; returns what the first one found."""
        issue = {"number": 42, "body": body, "user": user}
        self.event.write_text(json.dumps({"issue": issue}))
        for step in ("prepare", "publish"):
            done = subprocess.run(
                [sys.executable, "-I", "-X", "utf8", SCRIPT, step, str(self.result)],
                cwd=self.path,
                env=self.env,
                capture_output=True,
                text=True,
            )
            assert done.returncode == 0, done.stderr
        return json.loads(self.result.read_text())

    def calls(self) -> list[tuple[str, str, dict]]:
        return [tuple(call) for call in json.loads(self.state.read_text())["calls"]]

    def branches(self) -> list[str]:
        refs = self.git("for-each-ref", "--format=%(refname:short)", cwd=self.remote)
        return sorted(ref for ref in refs.splitlines() if ref != "dev")

    def shared(self, path: str, branch: str = "eduhub-share/583231/note-quiz") -> str:
        return self.git("show", f"{branch}:eduhub/skills/octocat/note-quiz/{path}", cwd=self.remote)

    def merge(self) -> None:
        """The checkout already sits on the shared commit; make it the new ``dev``."""
        self.state.write_text(json.dumps({"pulls": [], "calls": []}))


@pytest.fixture
def repository(tmp_path: Path) -> Repository:
    return Repository(tmp_path)


@pytest.fixture
def library(tmp_path: Path) -> SkillService:
    service = SkillService(root=tmp_path / "library", builtin_root=None)
    service.create("note-quiz", "Turn notes into a quiz.", "# Quiz\n\nAsk five questions.")
    data = service.root / "note-quiz" / "data"
    data.mkdir()
    (data / "样例.csv").write_text("题目,答案\n", encoding="utf-8")
    (service.root / "note-quiz" / "score.py").write_text("print(1)\n", encoding="utf-8")
    return service


def _body(library: SkillService, **changes) -> str:
    card = {
        "name": "Note quiz",
        "summary": "Turns class notes into a short quiz for students.",
        "summaries": {"zh": "把课堂笔记变成小测验。"},
        "category": "academics",
        "tags": ["study"],
        "license": "MIT",
        **changes,
    }
    package = share._collect(library, "note-quiz")
    return share.build_issue(package, share.ShareCard(**card))[1]


def test_a_shared_skill_becomes_a_pull_request(repository, library) -> None:
    body = _body(library)
    result = repository.receive(body)
    assert result["version"] == "1.0.0"
    assert result["scripts"] == ["score.py"]
    assert repository.branches() == ["eduhub-share/583231/note-quiz"]

    card = json.loads(repository.shared("eduhub.json"))
    assert (card["owner"], card["owner_id"], card["version"]) == ("octocat", 583231, "1.0.0")
    assert card["summaries"] == {"zh": "把课堂笔记变成小测验。"}
    assert "license: MIT" in repository.shared("SKILL.md")
    # The repository ignores data/, and the skill still arrives whole.
    assert repository.shared("data/样例.csv") == "题目,答案"
    author = repository.git("log", "-1", "--format=%an <%ae>", result["commit"])
    assert author == "octocat <583231+octocat@users.noreply.github.com>"
    changed = repository.git("diff", "--name-only", "-z", f"{result['commit']}~1", result["commit"])
    assert all(
        path.startswith("eduhub/skills/octocat/note-quiz/") for path in changed.split("\0") if path
    )

    pull, status, comment, close = repository.calls()
    assert pull[:2] == ("POST", "pulls")
    assert (pull[2]["head"], pull[2]["base"]) == ("eduhub-share/583231/note-quiz", "dev")
    assert "@octocat" in pull[2]["body"] and "`score.py`" in pull[2]["body"]
    assert status[1] == f"statuses/{result['commit']}" and status[2]["state"] == "success"
    assert "https://github.com/HKUDS/DeepTutor/pull/7" in comment[2]["body"]
    assert close[:2] == ("PATCH", "issues/42")
    assert close[2]["state_reason"] == "completed"
    assert close[2]["body"] == share_format.detach(body)


def test_sharing_again_updates_the_entry_and_keeps_what_the_app_does_not_know(
    repository, library
) -> None:
    repository.receive(_body(library))
    record = repository.path / "eduhub/skills/octocat/note-quiz/eduhub.json"
    card = json.loads(record.read_text(encoding="utf-8"))
    record.write_text(json.dumps({**card, "collaborators": ["hubot"]}), encoding="utf-8")
    repository.commit("add a collaborator")
    repository.merge()

    assert "already has this version" in repository.receive(_body(library))["rejected"]

    (library.root / "note-quiz" / "score.py").unlink()
    result = repository.receive(_body(library, summary="Quizzes students on their own notes."))
    assert (result["previous"], result["version"], result["files"]) == ("1.0.0", "1.0.1", 2)
    updated = json.loads(repository.shared("eduhub.json"))
    assert updated["collaborators"] == ["hubot"]
    assert updated["summary"] == "Quizzes students on their own notes."
    with pytest.raises(subprocess.CalledProcessError):
        repository.shared("score.py")


def test_a_waiting_share_is_replaced_in_place(repository, library) -> None:
    def waiting(number: int, slug: str, owner: str = "HKUDS/DeepTutor") -> dict:
        head = {"ref": f"eduhub-share/583231/{slug}", "repo": {"full_name": owner}}
        return {"number": number, "head": head}

    others = [waiting(1, "a"), waiting(2, "b"), waiting(9, "c", owner="someone/DeepTutor")]
    repository.state.write_text(
        json.dumps({"pulls": [*others, waiting(3, "note-quiz")], "calls": []})
    )
    repository.receive(_body(library))
    assert repository.calls()[0][:2] == ("PATCH", "pulls/3")

    # A fourth skill waits its turn; nothing is pushed for it.
    repository.state.write_text(json.dumps({"pulls": [*others, waiting(3, "d")], "calls": []}))
    repository.git("reset", "--quiet", "--hard", "HEAD~1")
    repository.git("push", "--quiet", "origin", ":eduhub-share/583231/note-quiz")
    repository.receive(_body(library))
    comment, close = repository.calls()
    assert "3 skills waiting for review (#1, #2, #3)" in comment[2]["body"]
    assert close[2]["state_reason"] == "not_planned"
    assert repository.branches() == []


def test_nobody_can_write_to_another_account(repository, library) -> None:
    repository.receive(_body(library))
    repository.merge()
    # The login was given up and somebody else registered it.
    (library.root / "note-quiz" / "score.py").write_text("print(2)\n", encoding="utf-8")
    result = repository.receive(_body(library), user={"login": "Octocat", "id": 1})
    assert "is not this resource's owner" in result["rejected"]


@pytest.mark.parametrize(
    "files,card,reason",
    [
        ({"../../escape.md": "x"}, {}, "File name not allowed"),
        ({"/etc/x.md": "x"}, {}, "File name not allowed"),
        ({".github/x.yml": "x"}, {}, "File name not allowed"),
        ({"EduHub.json": "{}"}, {}, "File name not allowed"),
        ({"eduhub.json/x.md": "x"}, {}, "File name not allowed"),
        ({"a.md": "x", "A.md": "y"}, {}, "Two files have the same name"),
        ({"a": "x", "a/b.md": "y"}, {}, "Two files have the same name"),
        ({"run.exe": "x"}, {}, "file type not installable"),
        ({}, {"category": "games"}, "'category'"),
        ({}, {"summary": "把笔记变成测验"}, "in English"),
        ({}, {"owner": "HKUDS", "owner_id": 1, "license": ""}, "'license'"),
    ],
)
def test_a_forged_issue_is_refused_with_the_reason(repository, files, card, reason) -> None:
    good = {"name": "x", "summary": "A quiz.", "category": "academics", "license": "MIT"}
    skill = "---\nname: forged\ndescription: A quiz.\n---\n\n# Quiz\n"
    body = share_format.attach(
        "Hi", name="forged", card={**good, **card}, files={"SKILL.md": skill, **files}
    )
    assert reason in repository.receive(body)["rejected"]
    comment, close = repository.calls()
    assert reason in comment[2]["body"]
    assert close[2]["body"] == "Hi"
    assert repository.branches() == []


@pytest.mark.parametrize("name", ["../x", "Forged", ""])
def test_the_folder_name_cannot_be_forged(repository, name: str) -> None:
    body = share_format.attach("Hi", name=name, card={}, files={"SKILL.md": "x"})
    assert "single hyphens" in repository.receive(body)["rejected"]


def test_a_damaged_package_is_refused_and_a_quoted_marker_is_ignored(repository) -> None:
    text = json.dumps({"name": "x", "card": {}, "files": {"SKILL.md": "\ud800"}}).encode()
    packed = base64.b64encode(zlib.compress(text)).decode()
    unwritable = f"<!-- deeptutor-skill-share v1 {packed} -->"
    assert "damaged" in repository.receive(unwritable)["rejected"]
    assert "damaged" in repository.receive("<!-- deeptutor-skill-share v1 AAAA -->")["rejected"]
    repository.merge()
    quoted = "Why does it write `<!-- deeptutor-skill-share v1 AAAA -->` there?"
    assert repository.receive(quoted) == {"ignored": True}
    assert repository.calls() == []


def test_the_app_and_the_catalog_agree_on_the_rules() -> None:
    def load(name: str):
        spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
        assert spec and spec.loader
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    summaries = load("catalog_summaries")
    assert load("validate_eduhub").TRACKS == share_format.TRACKS
    assert set(share_format.SUMMARY_LOCALES) == summaries.LOCALES
    for text in (
        "A quiz.",
        "把笔记变成测验",
        "Quiz 测验",
        "一个很长的中文说明 quiz",
        "https://a.bc",
        "42",
    ):
        try:
            summaries.validate_summary({"summary": text}, "summary_zh")
            accepted = True
        except ValueError:
            accepted = False
        assert share.reads_as_english(text) is accepted, text
