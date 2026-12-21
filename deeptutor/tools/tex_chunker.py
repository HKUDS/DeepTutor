"""Split LaTeX into token-bounded text passages with optional overlap."""

from collections.abc import Callable, Iterator
import re
from typing import Any

from deeptutor.services.config import resolve_llm_runtime_config
from deeptutor.services.session.token_encoding import get_local_encoding

_SECTION = re.compile(r"(?=\\(?:sub)*section\*?\{)")
_PARAGRAPH = re.compile(r"(?<=\n\n)(?!\n)")
_SENTENCE = re.compile(r"(?<=[.!?])(?=\s)|(?<=[。！？])")
_OVERLAP_START = re.compile(r"\\(?:[A-Za-z@]+|[^\n])|\s+|(?<!\S)\S")


def _counter(encoder: Any | None) -> Callable[[str], int]:
    encode = getattr(encoder, "encode_ordinary", None) or getattr(encoder, "encode", None)

    def count(text: str) -> int:
        if encode is not None:
            try:
                return len(encode(text))
            except Exception:
                pass
        # A byte-level tokenizer can spend one token per UTF-8 byte.
        return len(text.encode("utf-8", errors="replace"))

    return count


def _split_long(text: str, limit: int, count: Callable[[str], int]) -> Iterator[str]:
    start = 0
    while start < len(text):
        remaining = len(text) - start
        low, high = 0, 1
        while count(text[start : start + high]) <= limit:
            low = high
            if high == remaining:
                break
            high = min(high * 2, remaining)
        while low < high:
            middle = (low + high + 1) // 2
            if count(text[start : start + middle]) <= limit:
                low = middle
            else:
                high = middle - 1
        if low == 0:
            raise ValueError("max_tokens is too small to fit one character")
        yield text[start : start + low]
        start += low


def _bounded_parts(
    text: str,
    limit: int,
    count: Callable[[str], int],
    separators: tuple[re.Pattern[str], ...] = (_SECTION, _PARAGRAPH, _SENTENCE),
) -> Iterator[str]:
    if not text:
        return
    if count(text) <= limit:
        yield text
    elif separators:
        for part in separators[0].split(text):
            yield from _bounded_parts(part, limit, count, separators[1:])
    else:
        yield from _split_long(text, limit, count)


def _fit_overlap(
    previous: str,
    following: str,
    overlap: int,
    limit: int,
    count: Callable[[str], int],
) -> str:
    if overlap <= 0:
        return ""
    result = ""
    for boundary in reversed(list(_OVERLAP_START.finditer(previous))):
        suffix = previous[boundary.start() :]
        if count(suffix) > overlap:
            break
        if count(suffix + following) <= limit:
            result = suffix
    return result


class TexChunker:
    """Use the selected model's local tokenizer whenever it becomes ready."""

    def __init__(self, model: str | None = None):
        if model is None:
            try:
                model = resolve_llm_runtime_config().model
            except Exception:
                model = None
        self.model = model
        get_local_encoding(model)

    @property
    def encoder(self) -> Any | None:
        return get_local_encoding(self.model)

    def estimate_tokens(self, text: str) -> int:
        return _counter(self.encoder)(text)

    def split_tex_into_chunks(
        self, tex_content: str, max_tokens: int = 8000, overlap: int = 500
    ) -> list[str]:
        """Split by section, paragraph or sentence before cutting long text.

        Each split uses one tokenizer snapshot, so background acquisition
        cannot change the budget halfway through a document.
        """
        if max_tokens <= 0:
            raise ValueError("max_tokens must be positive")
        count = _counter(self.encoder)
        if count(tex_content) <= max_tokens:
            return [tex_content]

        chunks: list[str] = []
        current = ""
        for part in _bounded_parts(tex_content, max_tokens, count):
            if count(current + part) <= max_tokens:
                current += part
                continue
            chunks.append(current)
            current = _fit_overlap(current, part, overlap, max_tokens, count) + part
        if current:
            chunks.append(current)
        return chunks


if __name__ == "__main__":
    chunker = TexChunker(model="gpt-4o")
    test_tex = "\\section{Introduction}\nA brief introduction.\n\n\\section{Methods}\nStudy design."
    for chunk in chunker.split_tex_into_chunks(test_tex, max_tokens=55, overlap=5):
        print(chunk)
