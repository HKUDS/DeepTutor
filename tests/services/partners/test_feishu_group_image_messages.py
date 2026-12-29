"""Feishu group image-only messages in mention mode (#1244 related).

A pure image message cannot @mention the bot, so in ``mention`` group
policy it was silently dropped before content parsing — exactly the
photographed-homework flow #1244 describes. ``group_image_messages``
opts a channel into treating image-only group messages as addressed
to the bot; the default keeps today's behaviour.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from deeptutor.partners.bus.queue import MessageBus
from deeptutor.partners.channels.feishu import FeishuChannel


def _channel(**overrides: Any) -> FeishuChannel:
    config: dict[str, Any] = {"enabled": True, "appId": "app", "appSecret": "secret"}
    config.update(overrides)
    return FeishuChannel(config, MessageBus())


def _message(message_type: str, content: str = "{}", mentions: Any = None) -> Any:
    return SimpleNamespace(
        message_type=message_type,
        content=content,
        mentions=mentions or [],
    )


def test_image_only_group_message_dropped_by_default_in_mention_mode() -> None:
    channel = _channel(groupPolicy="mention")
    assert channel._is_group_message_for_bot(_message("image")) is False


def test_image_only_group_message_accepted_when_opted_in() -> None:
    channel = _channel(groupPolicy="mention", groupImageMessages=True)
    assert channel._is_group_message_for_bot(_message("image")) is True


def test_opt_in_does_not_accept_other_unmentioned_group_messages() -> None:
    channel = _channel(groupPolicy="mention", groupImageMessages=True)
    assert channel._is_group_message_for_bot(_message("text", '{"text":"hi"}')) is False
    assert channel._is_group_message_for_bot(_message("file")) is False
    assert channel._is_group_message_for_bot(_message("audio")) is False


def test_mentioned_and_open_policy_unchanged() -> None:
    mention = SimpleNamespace(
        id=SimpleNamespace(user_id=None, open_id="ou_bot"),
    )
    channel = _channel(groupPolicy="mention")
    assert (
        channel._is_group_message_for_bot(
            _message("text", '{"text":"@_user_1 hi"}', mentions=[mention])
        )
        is True
    )
    open_channel = _channel(groupPolicy="open")
    assert open_channel._is_group_message_for_bot(_message("image")) is True
    assert open_channel._is_group_message_for_bot(_message("text")) is True
