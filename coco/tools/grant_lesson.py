"""Open one imported lesson to a learner account (grant + her own folder).

After import_videos.py has put a lesson's episodes into an admin library
folder (e.g. "四年级·Q10相遇问题II"), this script does what the admin pages
would do by hand:

1. adds the folder's videos to the learner's reading grant (videos already
   granted stay granted),
2. copies them into the learner's own library,
3. creates (or completes) a folder in her library named after the lesson
   ("Q10相遇问题II"), with the episodes in order.

Re-running is safe: nothing is granted or added twice.

Usage (from the DeepTutor-CoCo root, deeptutor conda env)::

    python -X utf8 coco/tools/grant_lesson.py --folder "四年级·Q10相遇问题II"
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys
from typing import Any, Iterable

sys.path.insert(0, str(Path(__file__).resolve().parent))

from import_videos import put_in_folder  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_USER = "coco"


def folder_material_ids(workspaces: Iterable[Any], folder: str) -> list[str]:
    """Material ids of the admin folder called ``folder``, in tab order."""
    matches = [w for w in workspaces if w.title == folder]
    if not matches:
        raise ValueError(f"资料库里没有文件夹「{folder}」，请先用 import_videos.py 导入视频")
    if len(matches) > 1:
        raise ValueError(f"资料库里有 {len(matches)} 个「{folder}」文件夹，请先删掉重复的")
    ids = [t.material.material_id for t in matches[0].tabs]
    if not ids:
        raise ValueError(f"文件夹「{folder}」是空的")
    return ids


def merged_ids(current: Iterable[str], added: Iterable[str]) -> list[str]:
    """Keep existing grants in order and append new ones once."""
    result = list(dict.fromkeys(current))
    return result + [m for m in dict.fromkeys(added) if m not in result]


def with_reading_ids(grant: dict[str, Any], material_ids: list[str]) -> dict[str, Any]:
    """Return a copy of ``grant`` whose reading policy lists ``material_ids``."""
    policy = dict(grant.get("learning_policy") or {})
    reading = dict(policy.get("reading") or {})
    current = reading.get("material_ids") or []
    policy["reading"] = {**reading, "material_ids": merged_ids(current, material_ids)}
    return {**grant, "learning_policy": policy}


def register_staged(catalog: Any, manifests: Iterable[Any]) -> int:
    """Put staged copies into the learner's catalog.

    The web app does this lazily when her library page loads; a folder can
    only hold registered materials, so we do it here first.
    """
    added = 0
    for manifest in manifests:
        if catalog.get_material(manifest.material_id) is None:
            catalog.register_manifest(manifest)
            added += 1
    return added


def lesson_title(folder: str) -> str:
    """Drop the grade: 四年级·Q10相遇问题II -> Q10相遇问题II."""
    return folder.split("·", 1)[-1].strip()


def grant_to_learner(username: str, material_ids: list[str]) -> str:
    """Update the learner's grant and stage the videos. Returns her user id."""
    from deeptutor.api.routers import multi_user as admin_api
    from deeptutor.multi_user.grants import (
        load_grant,
        normalize_grant,
        save_grant,
        validate_grant,
    )
    from deeptutor.multi_user.identity import get_user

    record = get_user(username)
    if record is None:
        raise ValueError(f"没有用户「{username}」")
    if record.get("preset") != "learner":
        raise ValueError(f"「{username}」不是学生账号")
    user_id = record["id"]
    updated = normalize_grant(user_id, with_reading_ids(load_grant(user_id), material_ids))
    validate_grant(updated)
    admin_api._validate_reading_policy(updated)
    admin_api._stage_assigned_materials(user_id, updated)
    save_grant(user_id, updated)
    total = len(updated["learning_policy"]["reading"]["material_ids"])
    print(f"✓ 已授权给 {username}，她现在共有 {total} 个视频")
    return user_id


def fill_learner_folder(username: str, user_id: str, title: str, material_ids: list[str]) -> None:
    from deeptutor.multi_user.learning_access import assert_learning_material
    from deeptutor.multi_user.models import CurrentUser
    from deeptutor.multi_user.paths import scope_for_user, user_context
    from deeptutor.reading import ReadingCatalogStore, ReadingStore

    scope = scope_for_user(user_id, is_admin=False)
    user = CurrentUser(id=user_id, username=username, role="user", scope=scope)
    with user_context(user):
        for material_id in material_ids:
            assert_learning_material(material_id)
        catalog = ReadingCatalogStore()
        register_staged(catalog, ReadingStore().list_materials())
        workspace_id = put_in_folder(catalog, title, material_ids)
        titles = [w.title for w in catalog.list_workspaces()]
    print(f"✓ 她的资料库文件夹「{title}」（{workspace_id}）共 {len(material_ids)} 集")
    print(f"  她现在的文件夹：{'、'.join(titles)}")


def run(folder: str, username: str) -> int:
    os.environ.setdefault("DEEPTUTOR_HOME", str(REPO_ROOT))
    from deeptutor.reading import ReadingCatalogStore

    material_ids = folder_material_ids(ReadingCatalogStore().list_workspaces(), folder)
    user_id = grant_to_learner(username, material_ids)
    fill_learner_folder(username, user_id, lesson_title(folder), material_ids)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--folder", required=True, help="管理员资料库里的文件夹名，如「四年级·Q10相遇问题II」"
    )
    parser.add_argument("--user", default=DEFAULT_USER, help=f"学生账号，默认 {DEFAULT_USER}")
    args = parser.parse_args()
    try:
        return run(args.folder.strip(), args.user.strip())
    except (ValueError, FileNotFoundError, PermissionError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
