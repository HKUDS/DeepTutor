"""CLI smoke tests for ``deeptutor notebook`` commands."""

from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from deeptutor_cli.main import app

runner = CliRunner()


class FakeNotebookManager:
    """Fake NotebookManager for CLI testing."""

    def __init__(self) -> None:
        self.notebooks: dict[str, dict] = {}

    def create_notebook(self, name: str, description: str = "") -> dict:
        import time
        import uuid

        nb = {
            "id": str(uuid.uuid4())[:8],
            "name": name,
            "description": description,
            "created_at": time.time(),
            "updated_at": time.time(),
            "records": [],
        }
        self.notebooks[nb["id"]] = nb
        return nb

    def get_notebook(self, notebook_id: str) -> dict | None:
        return self.notebooks.get(notebook_id)

    def add_record(
        self,
        notebook_ids: list[str],
        record_type: str,
        title: str,
        user_query: str,
        output: str,
        summary: str = "",
        metadata: dict | None = None,
        kb_name: str | None = None,
    ) -> dict:
        import time
        import uuid

        record = {
            "id": str(uuid.uuid4())[:8],
            "type": record_type,
            "title": title,
            "summary": summary,
            "user_query": user_query,
            "output": output,
            "metadata": metadata or {},
            "created_at": time.time(),
            "kb_name": kb_name,
        }
        # Like NotebookManager.add_record: a notebook that does not exist is
        # skipped and left out of added_to_notebooks.
        added_to = []
        for nb_id in notebook_ids:
            if nb_id in self.notebooks:
                self.notebooks[nb_id]["records"].append(record)
                added_to.append(nb_id)
        return {"record": record, "added_to_notebooks": added_to}

    def update_record(self, notebook_id: str, record_id: str, **kwargs) -> dict | None:
        nb = self.notebooks.get(notebook_id)
        if not nb:
            return None
        for rec in nb["records"]:
            if rec["id"] == record_id:
                rec.update(kwargs)
                return rec
        return None

    def remove_record(self, notebook_id: str, record_id: str) -> bool:
        nb = self.notebooks.get(notebook_id)
        if not nb:
            return False
        for i, rec in enumerate(nb["records"]):
            if rec["id"] == record_id:
                nb["records"].pop(i)
                return True
        return False


_fake_manager = FakeNotebookManager()


def _patch_facade(monkeypatch) -> None:
    """Patch DeepTutorApp methods to use the shared fake manager."""

    def _create_notebook(self, **kwargs):
        return _fake_manager.create_notebook(**kwargs)

    def _get_notebook(self, notebook_id):
        return _fake_manager.get_notebook(notebook_id)

    def _add_record(self, **kwargs):
        return _fake_manager.add_record(**kwargs)

    def _update_record(self, notebook_id, record_id, **kwargs):
        return _fake_manager.update_record(notebook_id, record_id, **kwargs)

    def _remove_record(self, notebook_id, record_id) -> bool:
        return _fake_manager.remove_record(notebook_id, record_id)

    from deeptutor.app import facade

    monkeypatch.setattr(facade.DeepTutorApp, "create_notebook", _create_notebook)
    monkeypatch.setattr(facade.DeepTutorApp, "get_notebook", _get_notebook)
    monkeypatch.setattr(facade.DeepTutorApp, "add_record", _add_record)
    monkeypatch.setattr(facade.DeepTutorApp, "update_record", _update_record)
    monkeypatch.setattr(facade.DeepTutorApp, "remove_record", _remove_record)


def test_notebook_add_md_creates_record(monkeypatch, tmp_path: Path) -> None:
    """add-md should read a markdown file and add it as a record to a notebook."""
    _patch_facade(monkeypatch)
    _fake_manager.notebooks.clear()

    notebook = _fake_manager.create_notebook("Test Notebook")

    md_file = tmp_path / "sample.md"
    md_file.write_text("# Hello\n\nThis is a test.", encoding="utf-8", newline="\n")

    result = runner.invoke(
        app,
        ["notebook", "add-md", notebook["id"], str(md_file)],
    )

    assert result.exit_code == 0, result.output
    assert "Added record" in result.output

    stored = _fake_manager.get_notebook(notebook["id"])
    assert stored is not None
    assert len(stored["records"]) == 1
    assert stored["records"][0]["title"] == "sample"
    assert stored["records"][0]["type"] == "chat"
    assert stored["records"][0]["output"] == "# Hello\n\nThis is a test."


def test_notebook_add_md_accepts_non_utf8_markdown(monkeypatch, tmp_path: Path) -> None:
    """add-md should decode a non-UTF-8 markdown file instead of crashing."""
    _patch_facade(monkeypatch)
    _fake_manager.notebooks.clear()

    notebook = _fake_manager.create_notebook("Test Notebook")

    md_file = tmp_path / "latin1.md"
    md_file.write_bytes(b"# Caf\xe9\n\nnote here")

    result = runner.invoke(
        app,
        ["notebook", "add-md", notebook["id"], str(md_file)],
    )

    assert result.exit_code == 0, result.output
    stored = _fake_manager.get_notebook(notebook["id"])
    assert stored is not None
    assert len(stored["records"]) == 1
    assert stored["records"][0]["output"] == "# Caf\u00e9\n\nnote here"


def test_notebook_add_md_custom_title_and_type(monkeypatch, tmp_path: Path) -> None:
    """add-md should respect --title and --type options."""
    _patch_facade(monkeypatch)
    _fake_manager.notebooks.clear()

    notebook = _fake_manager.create_notebook("Test Notebook")

    md_file = tmp_path / "notes.md"
    md_file.write_text("## Notes", encoding="utf-8")

    result = runner.invoke(
        app,
        [
            "notebook",
            "add-md",
            notebook["id"],
            str(md_file),
            "--title",
            "My Custom Title",
            "--type",
            "research",
        ],
    )

    assert result.exit_code == 0, result.output

    stored = _fake_manager.get_notebook(notebook["id"])
    assert stored["records"][0]["title"] == "My Custom Title"
    assert stored["records"][0]["type"] == "research"


def test_notebook_add_md_file_not_found(monkeypatch) -> None:
    """add-md should exit with an error when the file does not exist."""
    _patch_facade(monkeypatch)

    result = runner.invoke(
        app,
        ["notebook", "add-md", "any-nb", "/path/to/missing.md"],
    )

    assert result.exit_code == 1
    assert "File not found" in result.output


def test_notebook_add_md_notebook_not_found(monkeypatch, tmp_path: Path) -> None:
    """add-md should exit with an error, not report success, for a missing notebook."""
    _patch_facade(monkeypatch)
    _fake_manager.notebooks.clear()

    md_file = tmp_path / "note.md"
    md_file.write_bytes(b"# Note\n")

    result = runner.invoke(app, ["notebook", "add-md", "nope1234", str(md_file)])

    assert result.exit_code == 1
    assert "Notebook not found" in result.output
    assert "Added record" not in result.output


def test_notebook_replace_md_updates_record(monkeypatch, tmp_path: Path) -> None:
    """replace-md should replace the output content of an existing record."""
    _patch_facade(monkeypatch)
    _fake_manager.notebooks.clear()

    notebook = _fake_manager.create_notebook("Test Notebook")
    add_result = _fake_manager.add_record(
        notebook_ids=[notebook["id"]],
        record_type="chat",
        title="Original",
        user_query="",
        output="Old content",
    )
    record_id = add_result["record"]["id"]

    new_md = tmp_path / "updated.md"
    new_md.write_text("# Updated\n\nNew content here.", encoding="utf-8", newline="\n")

    result = runner.invoke(
        app,
        ["notebook", "replace-md", notebook["id"], record_id, str(new_md)],
    )

    assert result.exit_code == 0, result.output
    assert "Updated record" in result.output

    stored = _fake_manager.get_notebook(notebook["id"])
    assert len(stored["records"]) == 1
    assert stored["records"][0]["output"] == "# Updated\n\nNew content here."


def test_notebook_replace_md_record_not_found(monkeypatch, tmp_path: Path) -> None:
    """replace-md should exit with an error when the record does not exist."""
    _patch_facade(monkeypatch)
    _fake_manager.notebooks.clear()

    notebook = _fake_manager.create_notebook("Test Notebook")

    md_file = tmp_path / "any.md"
    md_file.write_text("content", encoding="utf-8")

    result = runner.invoke(
        app,
        ["notebook", "replace-md", notebook["id"], "nonexistent-record", str(md_file)],
    )

    assert result.exit_code == 1
    assert "Record not found" in result.output


def test_notebook_show_json_prints_the_stored_notebook(monkeypatch) -> None:
    """show --format json should print the notebook exactly as stored."""
    _patch_facade(monkeypatch)
    _fake_manager.notebooks.clear()

    notebook = _fake_manager.create_notebook("Prompt formats")
    _fake_manager.add_record(
        notebook_ids=[notebook["id"]],
        record_type="chat",
        title="Llama 2",
        user_query="How does Llama 2 mark a user turn?",
        output="Each user turn is wrapped as [INST] question [/INST].",
    )

    result = runner.invoke(app, ["notebook", "show", notebook["id"], "--format", "json"])

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == _fake_manager.get_notebook(notebook["id"])


def test_notebook_create_prints_the_created_notebook(monkeypatch) -> None:
    """create should print the new notebook as JSON, name included."""
    _patch_facade(monkeypatch)
    _fake_manager.notebooks.clear()

    result = runner.invoke(app, ["notebook", "create", "Fourier [draft]"])

    assert result.exit_code == 0, result.output
    created = json.loads(result.stdout)
    assert created["name"] == "Fourier [draft]"
    assert created == _fake_manager.get_notebook(created["id"])


def test_notebook_show_and_list_print_stored_text_literally(monkeypatch) -> None:
    """Rich output must not parse notebook names or record titles as markup."""
    from deeptutor.app import facade

    _patch_facade(monkeypatch)
    monkeypatch.setattr(
        facade.DeepTutorApp,
        "list_notebooks",
        lambda self: [dict(nb, record_count=1) for nb in _fake_manager.notebooks.values()],
    )
    _fake_manager.notebooks.clear()

    notebook = _fake_manager.create_notebook("[b]x[/b]", description="tag [/b]")
    _fake_manager.add_record(
        notebook_ids=[notebook["id"]],
        record_type="chat",
        title="[INST] :tada:",
        user_query="",
        output="",
    )

    shown = runner.invoke(app, ["notebook", "show", notebook["id"]])
    assert shown.exit_code == 0, shown.output
    for text in ("[b]x[/b]", "tag [/b]", "[INST] :tada:"):
        assert text in shown.stdout

    listed = runner.invoke(app, ["notebook", "list"])
    assert listed.exit_code == 0, listed.output
    assert "[b]x[/b]" in listed.stdout
    assert "tag [/b]" in listed.stdout
