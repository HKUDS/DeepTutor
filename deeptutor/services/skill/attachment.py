"""Install a skill from a file the user attached to a conversation.

The chat model reads the attachment and decides whether the user wants a skill
installed and which one (``propose_skill_install``). This module does the parts
that must not depend on a model: finding the original file, unpacking it
safely, working out what an install would write, and writing it verbatim once
the user has pressed Install.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
import shutil
import tempfile
import zipfile

from deeptutor.utils.archive_digest import SKILL_FILE, member_path

from .hub import _extract_skill_zip
from .service import SkillImportError, SkillInstallResult, SkillService

_SCRIPT_SUFFIXES = frozenset({".py", ".js", ".mjs", ".ts", ".sh", ".rb", ".lua", ".r"})


@dataclass(frozen=True, slots=True)
class AttachedSkill:
    """What installing one skill out of an attachment would add."""

    folder: str
    name: str
    description: str
    files: tuple[str, ...]
    skipped: tuple[str, ...]

    @property
    def scripts(self) -> tuple[str, ...]:
        return tuple(
            path for path in self.files if PurePosixPath(path).suffix.lower() in _SCRIPT_SUFFIXES
        )


def may_hold_skill(filename: str) -> bool:
    """Whether a file of this type can be installed from: a ZIP, or a lone Markdown file."""
    return PurePosixPath(filename or "").suffix.lower() in {".zip", ".md"}


def _attachment(session_id: str, attachment_id: str) -> tuple[Path, str]:
    from deeptutor.services.storage import get_attachment_store

    found = get_attachment_store().find(session_id, attachment_id)
    if found is None:
        raise SkillImportError("This conversation has no such attachment, or it was deleted.")
    if not may_hold_skill(found[1]):
        raise SkillImportError(f"{found[1]} is not a ZIP archive or a Markdown file.")
    return found


def _skill_folders(source: Path) -> list[str]:
    try:
        with zipfile.ZipFile(source) as archive:
            paths = [path for info in archive.infolist() if (path := member_path(info))]
    except zipfile.BadZipFile as exc:
        raise SkillImportError(f"The attachment is not a readable ZIP archive: {exc}") from exc
    return sorted(str(path.parent) for path in paths if path.name == SKILL_FILE)


def _choose_folder(folders: list[str], requested: str) -> str:
    if not folders:
        raise SkillImportError(f"The archive has no {SKILL_FILE}, so it holds no skill.")
    folder = str(PurePosixPath(requested.strip() or "."))
    if folder in folders:
        return folder
    if len(folders) == 1:
        return folders[0]
    raise SkillImportError(
        "The archive holds several skills; name one of these folders: " + ", ".join(folders) + "."
    )


@contextmanager
def _unpacked(session_id: str, attachment_id: str, folder: str) -> Iterator[tuple[Path, str]]:
    """Yield the chosen skill as a directory, and its folder inside the attachment."""
    source, filename = _attachment(session_id, attachment_id)
    with tempfile.TemporaryDirectory(prefix="deeptutor-skill-") as tmp:
        # An unnamed skill takes its folder's name; at the top of the archive
        # that is the name of the file itself.
        root = Path(tmp) / (PurePosixPath(filename).stem or "skill")
        if filename.lower().endswith(".zip"):
            folder = _choose_folder(_skill_folders(source), folder)
            _extract_skill_zip(source, root, folder=folder)
            yield root / folder, folder
        else:
            root.mkdir()
            shutil.copyfile(source, root / SKILL_FILE)
            yield root, "."


def inspect_attached_skill(
    session_id: str,
    attachment_id: str,
    *,
    folder: str = "",
    name: str | None = None,
    description: str | None = None,
) -> AttachedSkill:
    """Say what an install would write, by doing it in a throwaway library."""
    with (
        _unpacked(session_id, attachment_id, folder) as (package, chosen),
        tempfile.TemporaryDirectory(prefix="deeptutor-skill-") as library,
    ):
        service = SkillService(root=Path(library), builtin_root=None)
        result = service.install_tree(package, rename_to=name, fallback_description=description)
        installed = service.root / result.info.name
        files = sorted(
            path.relative_to(installed).as_posix()
            for path in installed.rglob("*")
            if path.is_file()
        )
    return AttachedSkill(
        folder=chosen,
        name=result.info.name,
        description=result.info.description,
        files=tuple(files),
        skipped=tuple(path for path, _reason in result.skipped),
    )


def install_attached_skill(
    service: SkillService,
    session_id: str,
    attachment_id: str,
    *,
    folder: str = "",
    name: str | None = None,
    description: str | None = None,
    replace: bool = False,
) -> SkillInstallResult:
    """Copy the skill into ``service``. Raises ``SkillExistsError`` unless ``replace``."""
    with _unpacked(session_id, attachment_id, folder) as (package, _chosen):
        return service.install_tree(
            package, rename_to=name, fallback_description=description, force=replace
        )


__all__ = ["AttachedSkill", "inspect_attached_skill", "install_attached_skill", "may_hold_skill"]
