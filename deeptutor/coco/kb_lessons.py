"""Keep each lesson's documents in its own folder of the knowledge base.

A lesson's documents (``notes/*.md`` and ``materials/*.md`` under
``data/coco/lessons/<grade>/<lesson>``) are mirrored into ``raw/<lesson>/`` of
the knowledge base. Mirroring one lesson only touches that folder: other
lessons, and anything uploaded on the web page, stay as they are.

After the files change, the knowledge base is re-indexed in place (no delete).
With the embedding cache (``embedding_cache.py``) only new or edited text is
sent to the embedding API, so updating one lesson stays fast however many
lessons the knowledge base holds.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

DOCUMENT_GLOBS = ("notes/*.md", "materials/*.md")


@dataclass(frozen=True)
class FolderChange:
    folder: str
    added: tuple[str, ...] = ()
    changed: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()
    unchanged: tuple[str, ...] = ()
    # Copies of these files that sat loose at the top of raw/ (the layout the
    # old "delete and create" import left behind) and were removed.
    moved_from_top: tuple[str, ...] = ()
    # Same-named files at the top of raw/ whose content differs: kept, because
    # they may be a hand-edited upload. They duplicate the lesson until removed.
    left_at_top: tuple[str, ...] = ()

    @property
    def touched(self) -> bool:
        return bool(self.added or self.changed or self.removed or self.moved_from_top)


def lesson_documents(lesson_dir: Path) -> list[Path]:
    """The md files of one lesson that belong in the knowledge base."""
    files = {p for pattern in DOCUMENT_GLOBS for p in lesson_dir.glob(pattern) if p.is_file()}
    return sorted(files, key=lambda p: p.name)


def lesson_dirs(lessons_root: Path) -> list[Path]:
    """Lesson folders under a grade folder that have at least one document."""
    return [d for d in sorted(lessons_root.iterdir()) if d.is_dir() and lesson_documents(d)]


def check_folder_name(name: str) -> str:
    cleaned = name.strip()
    if not cleaned or cleaned in {".", ".."} or any(c in '/\\:*?"<>|' or c < " " for c in cleaned):
        raise ValueError(f"文件夹名不合法：{name!r}")
    return cleaned


def sync_folder(raw_dir: Path, folder: str, sources: list[Path]) -> FolderChange:
    """Make ``raw/<folder>/`` hold exactly ``sources`` (compared by content)."""
    folder = check_folder_name(folder)
    names = [s.name for s in sources]
    if len(set(names)) != len(names):
        raise ValueError(f"{folder}：有重名文件 {sorted({n for n in names if names.count(n) > 1})}")
    target = raw_dir / folder
    target.mkdir(parents=True, exist_ok=True)

    added, changed, unchanged = [], [], []
    for source in sources:
        dest = target / source.name
        data = source.read_bytes()
        if dest.is_file() and dest.read_bytes() == data:
            unchanged.append(source.name)
            continue
        (changed if dest.exists() else added).append(source.name)
        dest.write_bytes(data)

    wanted = set(names)
    removed = []
    for stale in sorted(target.glob("*.md")):
        # Only our own generated documents (named "<lesson>-…"); anything else
        # in the folder was put there by hand and stays.
        if stale.is_file() and stale.name not in wanted and stale.name.startswith(f"{folder}-"):
            stale.unlink()
            removed.append(stale.name)

    moved, left = [], []
    for source in sources:
        loose = raw_dir / source.name
        if not loose.is_file():
            continue
        if loose.read_bytes() == source.read_bytes():
            loose.unlink()
            moved.append(source.name)
        else:
            left.append(source.name)

    return FolderChange(
        folder,
        tuple(added),
        tuple(changed),
        tuple(removed),
        tuple(unchanged),
        tuple(moved),
        tuple(left),
    )


def report_line(change: FolderChange) -> str:
    parts = [
        f"新增 {len(change.added)}",
        f"改动 {len(change.changed)}",
        f"删除 {len(change.removed)}",
        f"未变 {len(change.unchanged)}",
    ]
    if change.moved_from_top:
        parts.append(f"从根目录移入 {len(change.moved_from_top)}")
    line = f"{change.folder}：" + "，".join(parts)
    if change.left_at_top:
        names = "、".join(change.left_at_top)
        line += (
            f"\n  注意：知识库根目录还有同名但内容不同的文件（{names}），没有删，确认后在网页上删掉"
        )
    return line


async def reindex(kb_name: str, base_dir: Path) -> None:
    """Rebuild ``kb_name`` from its raw/ files, the same job as the web 「重新索引」."""
    from deeptutor.api.routers.knowledge import (
        _build_unique_task_id,
        get_task_stream_manager,
        run_reindex_task,
    )
    from deeptutor.knowledge.manager import KnowledgeBaseManager
    from deeptutor.services.rag.embedding_signature import signature_from_embedding_config

    signature = signature_from_embedding_config()
    if signature is None:
        raise RuntimeError("没有配置嵌入模型，无法重建索引")
    task_id = _build_unique_task_id("kb_reindex", kb_name)
    get_task_stream_manager().ensure_task(task_id)
    await run_reindex_task(
        kb_name=kb_name,
        base_dir=str(base_dir),
        task_id=task_id,
        signature_hash=signature.hash(),
    )
    # run_reindex_task records failures instead of raising them.
    config = KnowledgeBaseManager(base_dir=str(base_dir)).config
    entry = config.get("knowledge_bases", {}).get(kb_name, {})
    if str(entry.get("status") or "").lower() != "ready":
        detail = (entry.get("progress") or {}).get("error") or entry.get("status")
        raise RuntimeError(f"重建索引没有完成：{detail}")


KEEP_VERSIONS = 2


def old_versions(versions: list[dict], keep: int = KEEP_VERSIONS) -> list[Path]:
    """Published flat index versions beyond the newest ``keep`` per embedding model.

    ``versions`` is newest first (``list_kb_versions``). Every re-index
    publishes a new ``version-N`` (~12 MB here) and nothing removes the old
    ones. Unready or building versions are never returned.
    """
    seen: dict[str, int] = {}
    stale = []
    for entry in versions:
        if entry.get("layout") != "flat" or not entry.get("ready"):
            continue
        signature = str(entry.get("signature"))
        seen[signature] = seen.get(signature, 0) + 1
        if seen[signature] > keep:
            stale.append(Path(str(entry["storage_path"])))
    return stale


def prune_versions(kb_name: str, base_dir: Path, keep: int = KEEP_VERSIONS) -> list[str]:
    """Delete old index versions and refresh the version list the UI shows."""
    import shutil

    from deeptutor.knowledge.manager import KnowledgeBaseManager
    from deeptutor.services.rag.index_probe import inspect_kb_versions
    from deeptutor.services.rag.index_versioning import list_kb_versions

    kb_dir = base_dir / kb_name
    removed = []
    for path in old_versions(list_kb_versions(kb_dir), keep):
        if path.parent.resolve() != kb_dir.resolve() or not path.name.startswith("version-"):
            continue
        shutil.rmtree(path, ignore_errors=True)  # a version still open is retried next time
        if not path.exists():
            removed.append(path.name)
    if removed:
        manager = KnowledgeBaseManager(base_dir=str(base_dir))
        entry = manager.config.get("knowledge_bases", {}).get(kb_name)
        if entry is not None:
            entry["index_versions"] = inspect_kb_versions(kb_dir, entry.get("rag_provider"))
            manager._save_config()
    return removed
