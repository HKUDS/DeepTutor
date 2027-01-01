"""Regression tests for partners.helpers.split_message."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from deeptutor.partners.bus.events import OutboundMessage
from deeptutor.partners.bus.queue import MessageBus
from deeptutor.partners.channels import discord, telegram
from deeptutor.partners.helpers import split_message


def _code(count: int, indent: str = "    ") -> str:
    return "\n".join(f"{indent}# step {n}\n{indent}total += {n}" for n in range(count))


def _code_lines(chunks: list[str], fence: str = "```") -> list[str]:
    """Lines inside the fenced blocks of *chunks*, each chunk read on its own."""
    lines: list[str] = []
    for chunk in chunks:
        inside = False
        for line in chunk.split("\n"):
            if not inside and line.strip().startswith(fence):
                inside = True
            elif inside and line.strip() == fence:
                inside = False
            elif inside:
                lines.append(line)
        assert not inside, f"code block left open in {chunk!r}"
    return lines


def test_split_message_nonpositive_max_len_returns_unsplit() -> None:
    content = "hello world"
    assert split_message(content, max_len=0) == [content]
    assert split_message(content, max_len=-1) == [content]


def test_split_message_normal_path() -> None:
    chunks = split_message("aaa\nbbb\nccc", max_len=5)
    assert chunks
    assert all(len(c) <= 5 for c in chunks)


@pytest.mark.parametrize("fence", ["```", "~~~", "````"])
def test_split_message_keeps_code_fenced_in_every_chunk(fence: str) -> None:
    # "```" inside a longer fence, or inside a ~~~ one, is part of the code.
    code = _code(20) + ("" if fence == "```" else "\n```\nexample\n```")
    content = f"Intro\n\n{fence}python\n{code}\n{fence}\n\nOutro"

    chunks = split_message(content, max_len=200)

    assert len(chunks) > 2
    assert all(len(chunk) <= 200 for chunk in chunks)
    assert all(chunk.startswith(f"{fence}python\n") for chunk in chunks[1:])
    assert _code_lines(chunks, fence) == code.split("\n")
    assert chunks[-1].endswith(f"{fence}\n\nOutro")


def test_split_message_moves_block_when_no_code_line_fits() -> None:
    block = f"```python\n{_code(3)}\n```"
    content = f"{'word ' * 18}\n{block}"

    assert split_message(content, max_len=103) == ["word " * 18, block]


@pytest.mark.parametrize("max_len", range(40, 60))
def test_split_message_adds_no_empty_block_when_closing_fence_hits_limit(max_len: int) -> None:
    content = f"```\n{'a' * 20}\n{'b' * 20}\n```\nAfter the code"

    chunks = split_message(content, max_len=max_len)

    assert all(len(chunk) <= max_len for chunk in chunks)
    assert _code_lines(chunks) == ["a" * 20, "b" * 20]
    assert chunks[-1].endswith("After the code")
    assert all("```\n```" not in chunk for chunk in chunks)


def test_split_message_cuts_code_line_longer_than_a_chunk() -> None:
    line = "x" * 500
    chunks = split_message(f"```js\n{line}\n```", max_len=200)

    assert all(len(chunk) <= 200 for chunk in chunks)
    assert "".join(_code_lines(chunks)) == line


def test_split_message_leaves_unclosed_last_chunk_open() -> None:
    # A reply that is still streaming continues the block in the last chunk.
    chunks = split_message(f"```python\n{_code(20)}", max_len=200)

    assert all(chunk.endswith("\n```") for chunk in chunks[:-1])
    assert chunks[-1].startswith("```python\n")
    assert not chunks[-1].endswith("```")


def test_split_message_ignores_fences_outside_markdown() -> None:
    content = f"```\n{_code(20)}\n```"
    chunks = split_message(content, max_len=200, markdown=False)

    assert "".join(chunks).count("```") == 2


REPLY_CODE = _code(200, indent="")
REPLY = f"Here is the script:\n\n```python\n{REPLY_CODE}\n```\n\nRun it once."


@pytest.mark.asyncio
async def test_discord_send_keeps_split_code_fenced() -> None:
    channel = discord.DiscordChannel({"enabled": True, "token": "t"}, MessageBus())
    response = MagicMock(status_code=200)
    channel._http = SimpleNamespace(post=AsyncMock(return_value=response))

    await channel.send(OutboundMessage(channel="discord", chat_id="1", content=REPLY))

    sent = [call.kwargs["json"]["content"] for call in channel._http.post.await_args_list]
    assert len(sent) > 1
    assert all(len(text) <= discord.MAX_MESSAGE_LEN for text in sent)
    assert _code_lines(sent) == REPLY_CODE.split("\n")


@pytest.mark.asyncio
async def test_telegram_send_renders_split_code_as_code() -> None:
    channel = telegram.TelegramChannel({"enabled": True, "token": "t"}, MessageBus())
    bot = SimpleNamespace(send_message=AsyncMock())
    channel._app = SimpleNamespace(bot=bot)
    message = OutboundMessage(
        channel="telegram", chat_id="1", content=REPLY, metadata={"_progress": True}
    )

    await channel.send(message)

    sent = [call.kwargs["text"] for call in bot.send_message.await_args_list]
    assert len(sent) > 1
    blocks = [text.split("<pre><code>")[1].split("</code></pre>")[0] for text in sent]
    # Outside a code block "# step" would be read as a heading and lose its "#".
    assert "".join(blocks) == REPLY_CODE + "\n"
