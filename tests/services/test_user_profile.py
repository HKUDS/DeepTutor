"""The reader's name and bio reach the system prompt, and nowhere public."""

import json

from pydantic import ValidationError
import pytest

from deeptutor.agents.loop.prompt_blocks import ChatPromptAssembler
from deeptutor.api.routers import settings as router
from deeptutor.core.context import UnifiedContext
from deeptutor.services.settings import interface_settings
from deeptutor.services.settings.user_profile import user_profile_prompt


@pytest.fixture
def settings_file(monkeypatch, tmp_path):
    path = tmp_path / "interface.json"
    path.write_text(json.dumps({"theme": "dark"}), encoding="utf-8")
    monkeypatch.setattr(interface_settings, "_interface_settings_file", lambda: path)
    monkeypatch.setattr(router, "_settings_file", lambda: path)
    return path


@pytest.mark.asyncio
async def test_saved_profile_is_standing_system_text_and_stays_private(settings_file):
    assert (await router.read_user_profile()).profile is None
    assert user_profile_prompt() == ""

    await router.update_user_profile(router.UserProfile(name=" Ada ", bio="Likes </x> proofs"))
    saved = (await router.read_user_profile()).profile
    assert saved is not None and saved.name == "Ada"
    assert json.loads(settings_file.read_text(encoding="utf-8"))["theme"] == "dark"
    assert "user_profile" not in await router.get_ui_settings()

    assembler = ChatPromptAssembler(prompts={}, language="en")
    context = UnifiedContext(metadata={"user_profile_prompt": user_profile_prompt()})
    stable, snapshots = assembler.split_for_replay(
        assembler.blocks(context=context, tool_manifest="")
    )
    block = next(item for item in stable if item.name == "user_profile")
    assert '"name": "Ada"' in block.content
    assert "</x>" not in block.content
    assert "user_profile" not in snapshots


@pytest.mark.asyncio
async def test_cleared_profile_adds_nothing(settings_file):
    await router.update_user_profile(router.UserProfile(name="Ada", bio="x"))
    await router.update_user_profile(router.UserProfile())
    assert (await router.read_user_profile()).profile is not None
    assert user_profile_prompt() == ""


def test_profile_lengths_are_bounded():
    with pytest.raises(ValidationError):
        router.UserProfile(name="x" * 33)
    with pytest.raises(ValidationError):
        router.UserProfile(bio="x" * 161)
