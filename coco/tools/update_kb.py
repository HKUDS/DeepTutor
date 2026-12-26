"""Update a knowledge base one lesson at a time, each lesson in its own folder.

Replaces the old "delete the knowledge base and create it again" step. The
lesson's documents are mirrored into ``raw/<lesson>/`` and the knowledge base
is re-indexed in place; thanks to the embedding cache only new or edited text
is embedded, so other lessons cost (almost) nothing.

Usage (from the DeepTutor-CoCo root, deeptutor conda env)::

    # one lesson (normal case, after build_lesson_notes / digitize_materials)
    python -X utf8 coco/tools/update_kb.py --kb 四年级数学思维 ^
        --lessons-root data/coco/lessons/四年级 --lesson Q11平均数II

    # every lesson of the grade (first move into folders, or after a big change)
    python -X utf8 coco/tools/update_kb.py --kb 四年级数学思维 ^
        --lessons-root data/coco/lessons/四年级 --all
"""

from __future__ import annotations

import argparse
import asyncio
import os
from pathlib import Path
import sys
import time

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def kb_base_dir() -> Path:
    from deeptutor.services.path_service import get_path_service

    return get_path_service().project_root / "data" / "knowledge_bases"


async def reindex(kb_name: str, base_dir: Path) -> None:
    """Rebuild ``kb_name`` from its raw/ files, the same job as the web 「重新索引」.

    Lives in this script, not in ``deeptutor.coco``: it drives the knowledge
    router's task, and domain code must not import the API layer
    (scripts/check_architecture.py).
    """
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


def pick_lessons(lessons_root: Path, names: list[str], every: bool) -> list[Path]:
    from deeptutor.coco.kb_lessons import lesson_dirs, lesson_documents

    if every:
        found = lesson_dirs(lessons_root)
        if not found:
            raise FileNotFoundError(f"{lessons_root} 下没有任何一讲的教学版或整理稿")
        return found
    if not names:
        raise ValueError("请用 --lesson 指定讲次，或用 --all 更新全部")
    picked = []
    for name in names:
        lesson = lessons_root / name
        if not lesson_documents(lesson):
            raise FileNotFoundError(
                f"{lesson} 里没有 notes/*.md 或 materials/*.md，先运行第 1、2 步"
            )
        picked.append(lesson)
    return picked


def run(kb: str, lessons_root: Path, names: list[str], every: bool, force: bool) -> int:
    from deeptutor.coco.kb_lessons import (
        lesson_documents,
        prune_versions,
        report_line,
        sync_folder,
    )

    base = kb_base_dir()
    raw_dir = base / kb / "raw"
    if not raw_dir.is_dir():
        raise FileNotFoundError(
            f"找不到知识库「{kb}」（{raw_dir}）；新知识库先用网页或 deeptutor kb create 建一次"
        )

    touched = False
    for lesson in pick_lessons(lessons_root, names, every):
        change = sync_folder(raw_dir, lesson.name, lesson_documents(lesson))
        print(report_line(change))
        touched = touched or change.touched
    if not touched and not force:
        print("文件都没有变化，知识库已是最新，不用重建（要强制重建加 --force）")
        return 0

    print("重建索引中（没变的内容直接用缓存）……")
    started = time.monotonic()
    asyncio.run(reindex(kb, base))
    print(f"✓ 知识库「{kb}」已更新，用时 {time.monotonic() - started:.0f} 秒")
    removed = prune_versions(kb, base)
    if removed:
        print(f"清理了旧的索引版本：{'、'.join(removed)}（保留最新 2 个）")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--kb", required=True, help="知识库名，如 四年级数学思维")
    parser.add_argument(
        "--lessons-root", type=Path, required=True, help="年级目录，如 data/coco/lessons/四年级"
    )
    parser.add_argument("--lesson", nargs="*", default=[], help="讲次目录名，可写多个")
    parser.add_argument("--all", action="store_true", help="更新这个年级的全部讲次")
    parser.add_argument("--force", action="store_true", help="文件没变也重建索引")
    args = parser.parse_args()
    os.environ.setdefault("DEEPTUTOR_HOME", str(REPO_ROOT))
    try:
        return run(args.kb, args.lessons_root.resolve(), args.lesson, args.all, args.force)
    except (ValueError, FileNotFoundError, RuntimeError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
