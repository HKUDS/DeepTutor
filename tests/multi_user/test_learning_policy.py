"""Server-side policy resolution for learning accounts."""

from __future__ import annotations

import pytest

from deeptutor.multi_user.grants import load_grant, normalize_grant, save_grant, validate_grant
from deeptutor.multi_user.identity import set_preset
from deeptutor.multi_user.learning_access import (
    allowed_reading_extensions,
    apply_learning_policy,
    assert_learning_material,
    assert_learning_surface,
    learning_policy_for_user,
)


def _policy_grant(material_ids: list[str] | None = None, extensions: list[str] | None = None):
    return {
        "enabled_tools": [],
        "mcp_tools": [],
        "cli_apps": [],
        "exec_enabled": False,
        "learning_policy": {
            "age_band": "9-12",
            "locked_persona": "teacher",
            "allowed_capabilities": ["chat", "immersive_reading"],
            "default_capability": "immersive_reading",
            "allowed_surfaces": ["chat", "reading"],
            "reading": {
                "allow_upload": False,
                "material_ids": material_ids or [],
                "extensions": extensions or [],
            },
        },
    }


def _seed_learner(seed_user, name: str):
    seed_user("admin", role="admin")
    return seed_user(name)


def test_legacy_grants_remain_unrestricted(mu_isolated_root):
    grant = normalize_grant("u_legacy", {"version": 1})
    assert grant["learning_policy"] is None
    validate_grant(grant)


def test_learning_policy_validation_rejects_unsafe_values(mu_isolated_root):
    grant = normalize_grant(
        "u_student",
        _policy_grant(extensions=["not valid"]),
    )
    grant["learning_policy"]["allowed_capabilities"] = ["deep_research"]

    with pytest.raises(ValueError, match="unsupported values"):
        validate_grant(grant)


def test_apply_policy_keeps_allowed_modes_and_strips_the_turn_surface(
    mu_isolated_root, seed_user, as_user
):
    learner = _seed_learner(seed_user, "student")
    save_grant(learner["id"], _policy_grant())

    with as_user(learner["id"], username="student"):
        result = apply_learning_policy(
            {
                "capability": "immersive_reading",
                "persona": "friend",
                "tools": [{"name": "web_search"}],
                "enabled_tools": ["web_search"],
                "knowledge_bases": ["admin:kb:private"],
                "kb_name": "private",
                "enable_rag": True,
                "enable_web_search": True,
                "partner_id": "partner",
                "bot_id": "bot",
            }
        )

    assert result["persona"] == "teacher"
    assert result["tools"] == []
    assert result["enabled_tools"] == []
    assert result["knowledge_bases"] == []
    assert result["kb_name"] == ""
    assert result["enable_rag"] is False
    assert result["enable_web_search"] is False
    assert result["partner_id"] is None
    assert result["bot_id"] is None


def test_apply_policy_rejects_unallowed_capabilities(mu_isolated_root, seed_user, as_user):
    learner = _seed_learner(seed_user, "student")
    save_grant(learner["id"], _policy_grant())

    with as_user(learner["id"], username="student"):
        with pytest.raises(PermissionError, match="cannot use this mode"):
            apply_learning_policy({"capability": "deep_research"})


def test_surface_material_upload_and_extension_guards(mu_isolated_root, seed_user, as_user):
    learner = _seed_learner(seed_user, "student")
    grant = save_grant(
        learner["id"],
        _policy_grant(
            material_ids=["rm_allowed"],
            extensions=["read_aloud"],
        ),
    )

    with as_user(learner["id"], username="student"):
        assert_learning_surface("chat")
        assert_learning_surface("reading")
        with pytest.raises(PermissionError, match="books surface"):
            assert_learning_surface("books")
        with pytest.raises(PermissionError, match="knowledge surface"):
            assert_learning_surface("knowledge")

        assert_learning_material("rm_allowed")
        with pytest.raises(PermissionError, match="not assigned"):
            assert_learning_material("rm_private")
        with pytest.raises(PermissionError, match="cannot upload"):
            assert_learning_material("", upload=True)

        assert allowed_reading_extensions() == {"read_aloud"}


def test_policy_without_explicit_reading_keeps_legacy_access(mu_isolated_root, seed_user, as_user):
    learner = _seed_learner(seed_user, "legacy-learner")
    grant = save_grant(
        learner["id"],
        {
            "learning_policy": {
                "age_band": "9-12",
                "locked_persona": "teacher",
                "allowed_capabilities": ["chat", "immersive_reading"],
                "default_capability": "immersive_reading",
            }
        },
    )

    assert grant["learning_policy"]["reading"] == {
        "allow_upload": True,
        "material_ids": ["*"],
        "extensions": [
            "read_aloud",
            "guided_learning",
            "vocabulary",
            "quiz",
            "translation",
        ],
    }
    with as_user(learner["id"], username="legacy-learner"):
        assert_learning_material("rm_anything")
        assert_learning_material("", upload=True)
        assert_learning_surface("reading")
        assert allowed_reading_extensions() == {
            "read_aloud",
            "guided_learning",
            "vocabulary",
            "quiz",
            "translation",
        }


def test_learner_preset_falls_back_to_the_conservative_policy(mu_isolated_root, seed_user):
    learner = _seed_learner(seed_user, "student")
    assert set_preset("student", "learner")

    policy = learning_policy_for_user(learner["id"], is_admin=False)

    assert policy is not None
    assert policy["default_capability"] == "immersive_reading"
    assert policy["allowed_surfaces"] == ["chat", "reading"]
    assert policy["reading"] == {
        "allow_upload": False,
        "material_ids": [],
        "extensions": [],
    }


def test_mastery_vocabulary_is_grantable_and_admitted(mu_isolated_root, seed_user, as_user):
    """#2638: the mastery surface and capability must be expressible in a
    learner grant, and a granted mastery_path turn must pass admission."""
    learner = _seed_learner(seed_user, "student")
    save_grant(
        learner["id"],
        {
            "enabled_tools": [],
            "mcp_tools": [],
            "cli_apps": [],
            "exec_enabled": False,
            "learning_policy": {
                "age_band": "9-12",
                "locked_persona": "teacher",
                "allowed_capabilities": [
                    "chat",
                    "immersive_reading",
                    "mastery_path",
                ],
                "default_capability": "chat",
                "allowed_surfaces": ["chat", "reading", "learning"],
                "reading": {
                    "allow_upload": False,
                    "material_ids": [],
                    "extensions": [],
                },
            },
        },
    )

    with as_user(learner["id"], username="student"):
        assert_learning_surface("learning")
        payload = apply_learning_policy({"capability": "mastery_path"})
        assert payload["capability"] == "mastery_path"


def _seed_shared_book(book_id: str = "bk_shared") -> None:
    """Register a book in the admin catalogue, the way a real share sees it."""
    from deeptutor.book import engine as engine_module
    from deeptutor.book import storage as storage_module
    from deeptutor.book.models import Book
    from deeptutor.book.storage import BookStorage
    from deeptutor.multi_user.paths import get_admin_path_service

    storage_module._storages.clear()
    engine_module._engines.clear()
    BookStorage(path_service=get_admin_path_service()).save_book(Book(id=book_id, title="Shared"))


def _shared_book(permission):
    from deeptutor.multi_user.identity import set_book_permission

    assert set_book_permission("student", permission)


def test_shared_book_is_derived_for_a_policy_with_no_surface_list(
    mu_isolated_root, seed_user, as_user
):
    """Unconfigured surfaces mean the runtime default, plus the shared book.

    Sharing a book and enabling the policy are two different screens, so the
    common account has a share and no explicit surface list.
    """
    from deeptutor.multi_user.book_permission import BookPermission

    learner = _seed_learner(seed_user, "student")
    grant = _policy_grant()
    del grant["learning_policy"]["allowed_surfaces"]
    save_grant(learner["id"], grant)
    _shared_book(BookPermission(books=(("bk_shared", "read"),)))

    policy = learning_policy_for_user(learner["id"], is_admin=False)
    assert policy is not None
    assert policy["allowed_surfaces"] == ["chat", "reading", "books"]
    with as_user(learner["id"], username="student"):
        assert_learning_surface("books")


def test_an_explicit_surface_list_without_books_keeps_books_closed(
    mu_isolated_root, seed_user, as_user
):
    """A saved list is the admin's decision; a share never overrides it here.

    The control plane shows that list, so the runtime must enforce exactly it
    — otherwise the screen says "books off" for an account that can read one.
    """
    from deeptutor.multi_user.book_permission import BookPermission

    learner = _seed_learner(seed_user, "student")
    save_grant(learner["id"], _policy_grant())
    _shared_book(BookPermission(books=(("bk_shared", "read"),)))

    policy = learning_policy_for_user(learner["id"], is_admin=False)
    assert policy is not None
    # The stored list, unchanged: a share does not add books to it.
    assert policy["allowed_surfaces"] == ["chat", "reading"]
    with as_user(learner["id"], username="student"):
        with pytest.raises(PermissionError, match="books surface"):
            assert_learning_surface("books")


def test_a_new_share_writes_books_into_an_explicit_surface_list(
    mu_isolated_root, seed_user, as_user
):
    """The share is the newer instruction: the stored list follows it."""
    from deeptutor.multi_user.book_permission import BookPermission, access_grew
    from deeptutor.multi_user.learning_access import grant_books_surface

    learner = _seed_learner(seed_user, "student")
    save_grant(learner["id"], _policy_grant())
    permission = BookPermission(books=(("bk_shared", "read"),))
    _shared_book(permission)
    assert access_grew(BookPermission(), permission)

    assert grant_books_surface(learner["id"]) is True

    stored = load_grant(learner["id"])["learning_policy"]["allowed_surfaces"]
    assert stored == ["chat", "reading", "books"]
    policy = learning_policy_for_user(learner["id"], is_admin=False)
    assert policy is not None and "books" in policy["allowed_surfaces"]
    with as_user(learner["id"], username="student"):
        assert_learning_surface("books")


def test_sharing_again_does_not_duplicate_the_books_surface(mu_isolated_root, seed_user):
    from deeptutor.multi_user.book_permission import BookPermission
    from deeptutor.multi_user.learning_access import grant_books_surface

    learner = _seed_learner(seed_user, "student")
    save_grant(learner["id"], _policy_grant())
    _shared_book(BookPermission(books=(("bk_shared", "read"),)))

    assert grant_books_surface(learner["id"]) is True
    assert grant_books_surface(learner["id"]) is True
    stored = load_grant(learner["id"])["learning_policy"]["allowed_surfaces"]
    assert stored == ["chat", "reading", "books"]


def test_a_disabled_books_surface_survives_while_the_share_still_exists(
    mu_isolated_root, seed_user, as_user
):
    """Admin disables books, the share stays: the explicit list still wins.

    Reproduces the review case — re-deriving books from the share here would
    make the control plane and the runtime disagree.
    """
    from deeptutor.multi_user.book_permission import BookPermission

    learner = _seed_learner(seed_user, "student")
    save_grant(learner["id"], _policy_grant())
    _shared_book(BookPermission(books=(("bk_shared", "read"),)))

    policy = learning_policy_for_user(learner["id"], is_admin=False)
    assert policy is not None and "books" not in policy["allowed_surfaces"]
    with as_user(learner["id"], username="student"):
        with pytest.raises(PermissionError, match="books surface"):
            assert_learning_surface("books")

    # The restrictions screen reports the same list the guard enforces.
    from deeptutor.multi_user.learning_access import effective_allowed_surfaces

    assert effective_allowed_surfaces(learner["id"], policy) == ["chat", "reading"]


def test_a_default_read_permission_also_derives_the_books_surface(mu_isolated_root, seed_user):
    from deeptutor.multi_user.book_permission import BookPermission

    learner = _seed_learner(seed_user, "student")
    grant = _policy_grant()
    del grant["learning_policy"]["allowed_surfaces"]
    save_grant(learner["id"], grant)
    _shared_book(BookPermission(default="read"))

    policy = learning_policy_for_user(learner["id"], is_admin=False)
    assert policy is not None
    assert "books" in policy["allowed_surfaces"]


def test_policy_without_a_shared_book_keeps_books_denied(mu_isolated_root, seed_user, as_user):
    """Sharing is the only thing that derives the surface."""
    learner = _seed_learner(seed_user, "student")
    grant = _policy_grant()
    del grant["learning_policy"]["allowed_surfaces"]
    save_grant(learner["id"], grant)

    policy = learning_policy_for_user(learner["id"], is_admin=False)
    assert policy is not None
    # Still unconfigured: nothing to derive, and nothing invented for display.
    assert "allowed_surfaces" not in policy
    with as_user(learner["id"], username="student"):
        with pytest.raises(PermissionError, match="books surface"):
            assert_learning_surface("books")


def test_a_book_with_no_access_is_not_shared_access(mu_isolated_root, seed_user):
    """An explicit "none" level is not a share."""
    from deeptutor.multi_user.book_permission import (
        BookPermission,
        access_grew,
        public_permission_dict,
    )
    from deeptutor.multi_user.learning_access import _has_shared_book_access

    learner = _seed_learner(seed_user, "student")
    grant = _policy_grant()
    del grant["learning_policy"]["allowed_surfaces"]
    save_grant(learner["id"], grant)
    _shared_book(BookPermission(books=(("bk_shared", "none"),)))

    assert _has_shared_book_access(learner["id"]) is False
    policy = learning_policy_for_user(learner["id"], is_admin=False)
    assert policy is not None and "allowed_surfaces" not in policy
    # Narrowing (or saving the same permission again) never counts as growth.
    closed = BookPermission(books=(("bk_shared", "none"),))
    assert access_grew(closed, closed) is False
    assert public_permission_dict(closed)["books"] == {"bk_shared": "none"}


def test_share_via_the_admin_endpoint_reconciles_an_explicit_list(
    mu_isolated_root, seed_user, as_user
):
    """The admin sharing a book updates the stored surface list.

    Ordering matters: this share is the newest instruction, so the control
    plane (which reads the stored list) must not keep saying "books off".
    """
    import asyncio
    from types import SimpleNamespace

    from deeptutor.api.routers.multi_user import (
        BookPermissionPayload,
        put_user_book_permission,
    )

    learner = _seed_learner(seed_user, "student")
    save_grant(learner["id"], _policy_grant())
    _seed_shared_book()
    admin = SimpleNamespace(user_id="u_admin", role="admin")

    asyncio.run(
        put_user_book_permission(
            learner["id"],
            BookPermissionPayload(create=False, default="none", books={"bk_shared": "read"}),
            admin,
        )
    )

    stored = load_grant(learner["id"])["learning_policy"]["allowed_surfaces"]
    assert stored == ["chat", "reading", "books"]
    with as_user(learner["id"], username="student"):
        assert_learning_surface("books")


def test_a_restriction_saved_after_the_share_wins(mu_isolated_root, seed_user, as_user):
    """Admin turns books off after sharing one: the runtime must obey.

    This is the ordering a read-time derivation would have broken.
    """
    import asyncio
    from types import SimpleNamespace

    from deeptutor.api.routers.multi_user import (
        BookPermissionPayload,
        GuardianRestrictionsPayload,
        put_guardian_restrictions,
        put_user_book_permission,
    )
    from deeptutor.multi_user.learning_access import effective_allowed_surfaces

    learner = _seed_learner(seed_user, "student")
    save_grant(learner["id"], _policy_grant())
    _seed_shared_book()
    admin = SimpleNamespace(user_id="u_admin", role="admin")
    asyncio.run(
        put_user_book_permission(
            learner["id"],
            BookPermissionPayload(create=False, default="none", books={"bk_shared": "read"}),
            admin,
        )
    )
    asyncio.run(
        put_guardian_restrictions(
            learner["id"],
            GuardianRestrictionsPayload(
                age_band="9-12",
                allow_upload=False,
                allowed_surfaces=["chat", "reading"],
                extensions=[],
            ),
            admin,
        )
    )

    policy = learning_policy_for_user(learner["id"], is_admin=False)
    assert policy is not None and policy["allowed_surfaces"] == ["chat", "reading"]
    assert effective_allowed_surfaces(learner["id"], policy) == ["chat", "reading"]
    with as_user(learner["id"], username="student"):
        with pytest.raises(PermissionError, match="books surface"):
            assert_learning_surface("books")


def test_unconfigured_policy_is_not_written_by_a_share(mu_isolated_root, seed_user):
    """A share must not freeze a default the admin never chose into a list."""
    import asyncio
    from types import SimpleNamespace

    from deeptutor.api.routers.multi_user import (
        BookPermissionPayload,
        put_user_book_permission,
    )

    learner = _seed_learner(seed_user, "student")
    grant = _policy_grant()
    del grant["learning_policy"]["allowed_surfaces"]
    save_grant(learner["id"], grant)
    _seed_shared_book()
    admin = SimpleNamespace(user_id="u_admin", role="admin")

    asyncio.run(
        put_user_book_permission(
            learner["id"],
            BookPermissionPayload(create=False, default="none", books={"bk_shared": "read"}),
            admin,
        )
    )

    stored = load_grant(learner["id"])["learning_policy"]
    assert "allowed_surfaces" not in stored
    policy = learning_policy_for_user(learner["id"], is_admin=False)
    assert policy is not None
    assert policy["allowed_surfaces"] == ["chat", "reading", "books"]


def test_clearing_a_none_override_via_the_endpoint_reopens_the_surface(
    mu_isolated_root, seed_user, as_user
):
    """Dropping the override inherits the default, so the share widened.

    The endpoint must notice: the previously blocked book is the only change
    between the two permissions, and the surface has to follow it.
    """
    import asyncio
    from types import SimpleNamespace

    from deeptutor.api.routers.multi_user import BookPermissionPayload, put_user_book_permission
    from deeptutor.multi_user.book_permission import BookPermission

    learner = _seed_learner(seed_user, "student")
    save_grant(learner["id"], _policy_grant())
    _seed_shared_book()
    # Default already opens books; this one book alone was explicitly closed.
    _shared_book(BookPermission(create=False, default="read", books=(("bk_shared", "none"),)))
    admin = SimpleNamespace(user_id="u_admin", role="admin")

    asyncio.run(
        put_user_book_permission(
            learner["id"],
            BookPermissionPayload(create=False, default="read", books={}),
            admin,
        )
    )

    stored = load_grant(learner["id"])["learning_policy"]["allowed_surfaces"]
    assert stored == ["chat", "reading", "books"]
    with as_user(learner["id"], username="student"):
        assert_learning_surface("books")
