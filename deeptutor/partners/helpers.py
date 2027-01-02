"""Utility functions shared by the partner channel layer."""

from datetime import datetime
from pathlib import Path
import re

from deeptutor.utils.filenames import safe_filename as safe_filename

_TABLE_PIPE_RE = re.compile(r"(?<!\\)(\\*)\|")
FENCE_OPEN_RE = re.compile(r"^[ \t]*(`{3,}|~{3,})(.*)$")


def detect_image_mime(data: bytes) -> str | None:
    """Detect image MIME type from magic bytes, ignoring file extension."""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def ensure_dir(path: Path) -> Path:
    """Ensure directory exists, return it."""
    path.mkdir(parents=True, exist_ok=True)
    return path


def timestamp() -> str:
    """Current ISO timestamp."""
    return datetime.now().isoformat()


def _closes_fence(line: str, fence: str) -> bool:
    """True if *line* is a closing line for the ``` or ~~~ run in *fence*."""
    line, fence = line.strip(), fence.strip()
    return len(line) >= len(fence) and line == fence[0] * len(line)


def _open_fence(text: str, pos: int) -> tuple[int, str] | None:
    """Find the fenced code block that is still open at *pos*, if any.

    Returns the offset of its opening line and the line that would close it.
    """
    start, fence, offset = 0, "", 0
    for line in text.split("\n"):
        if offset >= pos:
            break
        if fence:
            if _closes_fence(line, fence):
                fence = ""
        elif (match := FENCE_OPEN_RE.match(line)) and not (match[1][0] == "`" and "`" in match[2]):
            start, fence = offset, line[: match.end(1)]
        offset += len(line) + 1
    return (start, fence) if fence else None


def _split_in_code(content: str, start: int, fence: str, max_len: int) -> tuple[str, str] | None:
    """Cut *content* inside the code block opened at *start*.

    The first part gets a closing fence and the rest starts with the block's
    opening line again, so both show as code. Returns None when the two fence
    lines would take up more than half of *max_len*.
    """
    if not content[:start].strip():
        content, start = content[start:], 0
    opening, _, code = content[start:].partition("\n")
    if not code or len(opening) + len(fence) + 2 > max_len // 2:
        return None
    code_start = start + len(opening) + 1
    limit = max_len - len(fence) - 1  # room for "\n" and the closing fence

    pos = content.rfind("\n", code_start, limit + 1)
    if pos < 0 or not content[code_start:pos].strip():
        if start:
            # No line of code fits here: move the whole block to the next part.
            return content[: start - 1], content[start:]
        pos = content.rfind(" ", code_start, limit + 1)
        if pos < 0 or not content[code_start:pos].strip():
            pos = limit

    # Drop only the line break, the indentation after it belongs to the code.
    head, rest = content[:pos], content[pos:].removeprefix("\n")
    if not rest.strip():
        return head, ""
    next_line, _, after = rest.lstrip().partition("\n")
    if _closes_fence(next_line, fence):
        return f"{head}\n{fence}", after.lstrip()
    return f"{head}\n{fence}", f"{opening}\n{rest}"


def split_message(content: str, max_len: int = 2000, *, markdown: bool = True) -> list[str]:
    """
    Split content into chunks within max_len, preferring line breaks.

    A fenced code block that has to be cut is closed at the end of one chunk
    and opened again in the next, because each chunk is rendered on its own.

    Args:
        content: The text content to split.
        max_len: Maximum length per chunk (default 2000 for Discord compatibility).
        markdown: Set to False for text that is not Markdown, such as HTML.

    Returns:
        List of message chunks, each within max_len.
    """
    if not content:
        return []
    # Non-positive max_len cannot advance the cut pointer; return unsplit.
    if max_len <= 0:
        return [content]
    if len(content) <= max_len:
        return [content]
    chunks: list[str] = []
    while content:
        if len(content) <= max_len:
            chunks.append(content)
            break
        cut = content[:max_len]
        # Try to break at newline first, then space, then hard break
        pos = cut.rfind("\n")
        if pos <= 0:
            pos = cut.rfind(" ")
        if pos <= 0:
            pos = max_len
        open_fence = _open_fence(content, pos) if markdown else None
        parts = _split_in_code(content, *open_fence, max_len) if open_fence else None
        if parts is None:
            parts = content[:pos], content[pos:].lstrip()
        chunks.append(parts[0])
        content = parts[1]
    return chunks


def split_markdown_table_row(line: str) -> list[str]:
    """Split one Markdown pipe-table row into stripped cells.

    Strips exactly one leading and one trailing pipe so leading/trailing empty
    cells (``|| a |`` / ``| a ||``) survive — ``str.strip("|")`` would collapse
    them and shift every column.
    """
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    cells: list[str] = []
    parts: list[str] = []
    start = 0
    for pipe in _TABLE_PIPE_RE.finditer(line):
        backslashes = len(pipe[1])
        parts.append(line[start : pipe.start()])
        parts.append("\\" * (backslashes // 2))
        start = pipe.end()
        if backslashes % 2:
            parts.append("|")
        else:
            cells.append("".join(parts).strip())
            parts.clear()
    if parts or start < len(line) or not cells:
        parts.append(line[start:])
        cells.append("".join(parts).strip())
    return cells


def is_markdown_table_separator_row(cells: list[str]) -> bool:
    """True if *cells* look like a markdown table separator row.

    An all-empty row is not a separator (`all([])` would otherwise be True).
    """
    return bool(any(c for c in cells)) and all(re.match(r"^:?-+:?$", c) for c in cells if c)


def convert_markdown_table_to_labeled_rows(table_text: str) -> str:
    """Convert a Markdown pipe table to labeled rows (for Slack-style text).

    Empty cells are kept so blank columns are not dropped.
    """
    lines = [ln.strip() for ln in table_text.strip().splitlines() if ln.strip()]
    if len(lines) < 2:
        return table_text
    headers = split_markdown_table_row(lines[0])
    start = 2 if is_markdown_table_separator_row(split_markdown_table_row(lines[1])) else 1
    rows: list[str] = []
    for line in lines[start:]:
        cells = split_markdown_table_row(line)
        cells = (cells + [""] * len(headers))[: len(headers)]
        parts = [f"**{headers[i]}**: {cells[i]}" for i in range(len(headers))]
        if parts:
            rows.append(" · ".join(parts))
    return "\n".join(rows)
