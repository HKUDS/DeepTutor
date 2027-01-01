from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "check_architecture.py"


def _write(root: Path, relative: str, content: str = "") -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _create_repo(tmp_path: Path, files: dict[str, str]) -> Path:
    _write(tmp_path, "deeptutor/__init__.py", "")
    for relative, content in files.items():
        _write(tmp_path, relative, content)
    return tmp_path


def _run(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--root", str(root), *args],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )


def _baseline(root: Path) -> dict[str, object]:
    path = root / "scripts" / "architecture_baseline.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _empty_baseline(root: Path) -> None:
    _write(
        root,
        "scripts/architecture_baseline.json",
        json.dumps({"version": 1, "violations": [], "package_cycles": []}),
    )


def test_architecture_boundaries() -> None:
    root = ROOT
    result = subprocess.run(
        [sys.executable, str(root / "scripts" / "check_architecture.py"), "--root", str(root)],
        cwd=root,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


def _baseline_repo(tmp_path: Path) -> Path:
    return _create_repo(
        tmp_path,
        {
            "deeptutor/services/__init__.py": "",
            "deeptutor/services/legacy.py": "from deeptutor.multi_user import paths\n",
            "deeptutor/multi_user/__init__.py": "",
            "deeptutor/multi_user/paths.py": "",
        },
    )


def test_baseline_allows_recorded_violation_and_fails_on_new(tmp_path: Path) -> None:
    root = _baseline_repo(tmp_path)
    update = _run(root, "--update-baseline", "--allow-growth")
    assert update.returncode == 0, update.stderr
    assert _baseline(root)["violations"] == ["deeptutor.services.legacy -> multi_user"]
    assert _run(root).returncode == 0

    _write(root, "deeptutor/services/new_module.py", "from deeptutor.multi_user import paths\n")
    result = _run(root)
    assert result.returncode == 1
    assert "deeptutor.services.new_module -> multi_user" in result.stderr
    assert "not in baseline" in result.stderr


def test_fixing_violation_requires_baseline_shrink(tmp_path: Path) -> None:
    root = _baseline_repo(tmp_path)
    assert _run(root, "--update-baseline", "--allow-growth").returncode == 0
    _write(root, "deeptutor/services/legacy.py", "")

    result = _run(root)
    assert result.returncode == 1
    assert "no longer present" in result.stderr
    assert "--update-baseline" in result.stderr

    shrink = _run(root, "--update-baseline")
    assert shrink.returncode == 0, shrink.stderr
    assert _baseline(root)["violations"] == []
    assert _run(root).returncode == 0


def test_update_baseline_refuses_to_grow(tmp_path: Path) -> None:
    root = _baseline_repo(tmp_path)
    assert _run(root, "--update-baseline", "--allow-growth").returncode == 0
    _write(root, "deeptutor/services/new_module.py", "from deeptutor.multi_user import paths\n")

    refused = _run(root, "--update-baseline")
    assert refused.returncode == 1
    assert "Refusing to grow" in refused.stderr
    assert _baseline(root)["violations"] == ["deeptutor.services.legacy -> multi_user"]

    allowed = _run(root, "--update-baseline", "--allow-growth")
    assert allowed.returncode == 0, allowed.stderr
    assert "deeptutor.services.new_module -> multi_user" in _baseline(root)["violations"]


@pytest.mark.parametrize(
    ("files", "expected_key", "expected_rule"),
    [
        (
            {
                "deeptutor/utils/__init__.py": "",
                "deeptutor/utils/helper.py": "from deeptutor.services import config\n",
                "deeptutor/services/__init__.py": "",
                "deeptutor/services/config/__init__.py": "",
            },
            "deeptutor.utils.helper -> services",
            "special ban: utils must not import services",
        ),
        (
            {
                "deeptutor/notes/__init__.py": "",
                "deeptutor/notes/export.py": "from deeptutor.co_writer import storage\n",
                "deeptutor/co_writer/__init__.py": "",
                "deeptutor/co_writer/storage.py": "",
            },
            "deeptutor.notes.export -> co_writer",
            "special ban: notes and co_writer must not import each other",
        ),
        (
            {
                "deeptutor/co_writer/__init__.py": "",
                "deeptutor/co_writer/storage.py": "from deeptutor.notes import blocks\n",
                "deeptutor/notes/__init__.py": "",
                "deeptutor/notes/blocks.py": "",
            },
            "deeptutor.co_writer.storage -> notes",
            "special ban: notes and co_writer must not import each other",
        ),
        (
            {
                "deeptutor/services/config/__init__.py": "",
                "deeptutor/services/config/readiness.py": (
                    "from deeptutor.services.llm.config import ProviderConfig\n"
                ),
                "deeptutor/services/llm/__init__.py": "",
                "deeptutor/services/llm/config.py": "class ProviderConfig: ...\n",
            },
            "deeptutor.services.config.readiness -> services.llm",
            "special ban: services.config must not import services.llm",
        ),
        (
            {
                "deeptutor/logging/__init__.py": "",
                "deeptutor/logging/config.py": "from deeptutor.services import config\n",
                "deeptutor/services/__init__.py": "",
                "deeptutor/services/config/__init__.py": "",
            },
            "deeptutor.logging.config -> services",
            "infra reverse dependency: logging -> services",
        ),
        (
            {
                "deeptutor/i18n/__init__.py": "",
                "deeptutor/i18n/status_i18n.py": "from deeptutor.services import config\n",
                "deeptutor/services/__init__.py": "",
                "deeptutor/services/config/__init__.py": "",
            },
            "deeptutor.i18n.status_i18n -> services",
            "infra reverse dependency: i18n -> services",
        ),
    ],
)
def test_special_bans_fail_and_are_recorded_in_baseline(
    tmp_path: Path,
    files: dict[str, str],
    expected_key: str,
    expected_rule: str,
) -> None:
    root = _create_repo(tmp_path, files)
    _empty_baseline(root)

    result = _run(root)
    assert result.returncode == 1
    assert expected_key in result.stderr
    assert expected_rule in result.stderr

    assert _run(root, "--update-baseline", "--allow-growth").returncode == 0
    assert expected_key in _baseline(root)["violations"]
    assert _run(root).returncode == 0


def test_legacy_hard_rules_are_never_baselined(tmp_path: Path) -> None:
    root = _create_repo(
        tmp_path,
        {
            "deeptutor/app/__init__.py": "from deeptutor.api import main\n",
            "deeptutor/api/__init__.py": "",
            "deeptutor/api/main.py": "",
        },
    )
    _empty_baseline(root)

    result = _run(root, "--update-baseline", "--allow-growth")
    assert result.returncode == 1
    assert "application must not depend on API adapters" in result.stderr


def test_unregistered_top_level_package_fails(tmp_path: Path) -> None:
    root = _create_repo(
        tmp_path,
        {
            "deeptutor/services/__init__.py": "",
            "deeptutor/services/module.py": "from deeptutor.newpkg import thing\n",
            "deeptutor/newpkg/__init__.py": "",
            "deeptutor/newpkg/thing.py": "",
        },
    )
    _empty_baseline(root)

    result = _run(root)
    assert result.returncode == 1
    assert "unregistered top-level package `newpkg`" in result.stderr


def test_new_or_enlarged_package_cycle_fails(tmp_path: Path) -> None:
    root = _create_repo(
        tmp_path,
        {
            "deeptutor/book/__init__.py": "from deeptutor.reading import models\n",
            "deeptutor/book/models.py": "",
            "deeptutor/reading/__init__.py": "from deeptutor.book import models\n",
            "deeptutor/reading/models.py": "",
        },
    )
    update = _run(root, "--update-baseline", "--allow-growth")
    assert update.returncode == 0, update.stderr
    assert _baseline(root)["package_cycles"] == [["book", "reading"]]
    assert _run(root).returncode == 0

    _write(root, "deeptutor/notes/__init__.py", "from deeptutor.reading import models\n")
    _write(root, "deeptutor/notes/models.py", "")
    _write(root, "deeptutor/book/extra.py", "from deeptutor.notes import models\n")

    result = _run(root)
    assert result.returncode == 1
    assert "New or enlarged package dependency cycles" in result.stderr
    assert "notes" in result.stderr


def _write_named_baseline(
    root: Path, name: str, violations: list[str], cycles: list[list[str]]
) -> Path:
    path = root / "scripts" / name
    _write(
        root,
        f"scripts/{name}",
        json.dumps({"version": 1, "violations": violations, "package_cycles": cycles}),
    )
    return path


def test_baseline_comparison_allows_shrink_only(tmp_path: Path) -> None:
    root = tmp_path
    base = _write_named_baseline(
        root,
        "base_baseline.json",
        ["deeptutor.services.a -> multi_user", "deeptutor.services.b -> knowledge"],
        [["book", "reading"]],
    )
    _write_named_baseline(
        root,
        "architecture_baseline.json",
        ["deeptutor.services.a -> multi_user"],
        [],
    )

    shrunk = _run(root, "--compare-baseline", str(base))
    assert shrunk.returncode == 0, shrunk.stderr
    assert "did not grow" in shrunk.stdout

    _write_named_baseline(
        root,
        "architecture_baseline.json",
        ["deeptutor.services.a -> multi_user", "deeptutor.services.c -> knowledge"],
        [],
    )
    grown = _run(root, "--compare-baseline", str(base))
    assert grown.returncode == 1
    assert "grew relative to the base branch" in grown.stderr
    assert "deeptutor.services.c -> knowledge" in grown.stderr
    assert "architecture-baseline-growth" in grown.stderr


def test_baseline_comparison_rejects_cycle_growth(tmp_path: Path) -> None:
    root = tmp_path
    base = _write_named_baseline(root, "base_baseline.json", [], [["book", "reading"]])
    _write_named_baseline(
        root,
        "architecture_baseline.json",
        [],
        [["book", "reading", "notes"]],
    )

    result = _run(root, "--compare-baseline", str(base))
    assert result.returncode == 1
    assert "new/enlarged package cycle" in result.stderr


def test_baseline_comparison_allows_explicit_growth(tmp_path: Path) -> None:
    root = tmp_path
    base = _write_named_baseline(
        root,
        "base_baseline.json",
        ["deeptutor.services.a -> multi_user"],
        [],
    )
    _write_named_baseline(
        root,
        "architecture_baseline.json",
        ["deeptutor.services.a -> multi_user", "deeptutor.services.b -> knowledge"],
        [],
    )

    result = _run(root, "--compare-baseline", str(base), "--allow-growth")
    assert result.returncode == 0, result.stderr
    assert "allowed by --allow-growth" in result.stdout
