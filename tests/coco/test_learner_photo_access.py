"""Chat photos embedded in imported practice questions must load for the learner."""

from __future__ import annotations

from deeptutor.api.routers.auth import _learning_surface_for_path


def test_her_chat_photos_belong_to_the_chat_surface() -> None:
    url = "/files/attachments/unified_1_abc/d9cb0c2d31d2/image.png"
    assert _learning_surface_for_path(url) == "chat"


def test_other_file_routes_stay_closed() -> None:
    assert _learning_surface_for_path("/files/attachments-x/a") == ""
    assert _learning_surface_for_path("/files/outputs/a.png") == ""
    assert _learning_surface_for_path("/files/library/") == ""
