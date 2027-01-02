"""Acquire verified local tiktoken vocabularies without waiting on the caller.

A cache miss in tiktoken's public loader can trigger a network request with no
timeout. Read and verify the cache snapshot on a daemon worker, then build the
encoding directly from those bytes. A missing or corrupt cache can be retried
later, and callers use their estimates while the worker is pending.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
import hashlib
import json
import logging
import os
import sys
import tempfile
import threading
import time
from typing import Any

logger = logging.getLogger(__name__)

ENCODING_NAME = "cl100k_base"
_DEFAULT_CACHE_DIRNAME = "data-gym-cache"
_MAX_RANKS_BYTES = 4 * 1024 * 1024
_RETRY_INTERVAL_SECONDS = 30.0

# Vocabulary hashes, splitters and special tokens from tiktoken_ext.openai_public.
_CL100K_PATTERN = (
    r"""'(?i:[sdmt]|ll|ve|re)|[^\r\n\p{L}\p{N}]?+\p{L}++|\p{N}{1,3}+"""
    r"""| ?[^\s\p{L}\p{N}]++[\r\n]*+|\s++$|\s*[\r\n]|\s+(?!\S)|\s"""
)
_O200K_PATTERN = "|".join(
    (
        r"""[^\r\n\p{L}\p{N}]?[\p{Lu}\p{Lt}\p{Lm}\p{Lo}\p{M}]*[\p{Ll}\p{Lm}\p{Lo}\p{M}]+(?i:'s|'t|'re|'ve|'m|'ll|'d)?""",
        r"""[^\r\n\p{L}\p{N}]?[\p{Lu}\p{Lt}\p{Lm}\p{Lo}\p{M}]+[\p{Ll}\p{Lm}\p{Lo}\p{M}]*(?i:'s|'t|'re|'ve|'m|'ll|'d)?""",
        r"\p{N}{1,3}",
        r" ?[^\s\p{L}\p{N}]+[\r\n/]*",
        r"\s*[\r\n]+",
        r"\s+(?!\S)",
        r"\s+",
    )
)
_R50K_PATTERN = (
    r"""'(?:[sdmt]|ll|ve|re)| ?\p{L}++| ?\p{N}++| ?[^\s\p{L}\p{N}]++|\s++$|\s+(?!\S)|\s"""
)
_O200K_SPECIAL = {"<|endoftext|>": 199999, "<|endofprompt|>": 200018}
_R50K_SPECIAL = {"<|endoftext|>": 50256}
_BLOB_PREFIX = "https://openaipublic.blob.core.windows.net/"


@dataclass(frozen=True)
class _Vocabulary:
    path: str
    sha256: str
    pattern: str
    special_tokens: dict[str, int]

    @property
    def cache_key(self) -> str:
        return hashlib.sha1((_BLOB_PREFIX + self.path).encode(), usedforsecurity=False).hexdigest()


_P50K = _Vocabulary(
    "encodings/p50k_base.tiktoken",
    "94b5ca7dff4d00767bc256fdd1b27e5b17361d7b8a5f968547f9f23eb70d2069",
    _R50K_PATTERN,
    _R50K_SPECIAL,
)
_O200K = _Vocabulary(
    "encodings/o200k_base.tiktoken",
    "446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d",
    _O200K_PATTERN,
    _O200K_SPECIAL,
)
_VOCABULARIES = {
    ENCODING_NAME: _Vocabulary(
        "encodings/cl100k_base.tiktoken",
        "223921b76ee99bde995b7ff738513eef100fb51d18c93597a113bcffe865b2a7",
        _CL100K_PATTERN,
        {
            "<|endoftext|>": 100257,
            "<|fim_prefix|>": 100258,
            "<|fim_middle|>": 100259,
            "<|fim_suffix|>": 100260,
            "<|endofprompt|>": 100276,
        },
    ),
    "o200k_base": _O200K,
    "o200k_harmony": _Vocabulary(
        _O200K.path,
        _O200K.sha256,
        _O200K.pattern,
        _O200K.special_tokens
        | {
            "<|startoftext|>": 199998,
            "<|reserved_200000|>": 200000,
            "<|reserved_200001|>": 200001,
            "<|return|>": 200002,
            "<|constrain|>": 200003,
            "<|reserved_200004|>": 200004,
            "<|channel|>": 200005,
            "<|start|>": 200006,
            "<|end|>": 200007,
            "<|message|>": 200008,
            "<|reserved_200009|>": 200009,
            "<|reserved_200010|>": 200010,
            "<|reserved_200011|>": 200011,
            "<|call|>": 200012,
        }
        | {f"<|reserved_{i}|>": i for i in range(200013, 201088)},
    ),
    "r50k_base": _Vocabulary(
        "encodings/r50k_base.tiktoken",
        "306cd27f03c1a714eca7108e03d66b7dc042abe8c258b44c199a7ed9838dd930",
        _R50K_PATTERN,
        _R50K_SPECIAL,
    ),
    "p50k_base": _P50K,
    "p50k_edit": _Vocabulary(
        _P50K.path,
        _P50K.sha256,
        _P50K.pattern,
        _P50K.special_tokens
        | {"<|fim_prefix|>": 50281, "<|fim_middle|>": 50282, "<|fim_suffix|>": 50283},
    ),
    "gpt2": _Vocabulary(
        "gpt-2/encodings/main/encoder.json",
        "196139668be63f3b5d6574427317ae82f612a97c5d1cdaf36ed2256dbf636783",
        _R50K_PATTERN,
        _R50K_SPECIAL,
    ),
}


@dataclass
class _Acquisition:
    lock: Any = field(default_factory=threading.Lock)
    encoding: Any | None = None
    unusable: bool = False
    worker: threading.Thread | None = None
    acquiring: bool = False
    retry_at: float = 0.0


_states = {name: _Acquisition() for name in _VOCABULARIES}


def _import_tiktoken() -> Any:
    import tiktoken

    return tiktoken


def _cache_dir() -> str | None:
    for variable in ("TIKTOKEN_CACHE_DIR", "DATA_GYM_CACHE_DIR"):
        value = os.environ.get(variable)
        if value is not None:
            return value or None
    return os.path.join(tempfile.gettempdir(), _DEFAULT_CACHE_DIRNAME)


def _verified_ranks_bytes(cache_dir: str, name: str) -> bytes | None:
    spec = _VOCABULARIES[name]
    try:
        with open(os.path.join(cache_dir, spec.cache_key), "rb") as ranks:
            data = ranks.read(_MAX_RANKS_BYTES + 1)
    except OSError:
        return None
    if len(data) > _MAX_RANKS_BYTES:
        return None
    if hashlib.sha256(data).hexdigest() != spec.sha256:
        logger.warning("Cached %s ranks failed verification; using token estimates", name)
        return None
    return data


def _gpt2_ranks(data: bytes) -> dict[bytes, int]:
    # The verified encoder.json already contains the ranks that tiktoken
    # checks against its merge file. Undo the GPT-2 byte-to-Unicode mapping.
    printable = [byte for byte in range(256) if chr(byte).isprintable() and byte != 32]
    mapping = {chr(byte): byte for byte in printable}
    mapping.update(
        {chr(256 + i): byte for i, byte in enumerate(sorted(set(range(256)) - set(printable)))}
    )
    encoder = json.loads(data)
    encoder.pop("<|endoftext|>", None)
    encoder.pop("<|startoftext|>", None)
    return {bytes(mapping[char] for char in token): rank for token, rank in encoder.items()}


def _build_encoding(tiktoken_module: Any, ranks: bytes, name: str) -> Any:
    spec = _VOCABULARIES[name]
    if name == "gpt2":
        mergeable_ranks = _gpt2_ranks(ranks)
    else:
        mergeable_ranks = {}
        for line in ranks.splitlines():
            if line:
                token, rank = line.split()
                mergeable_ranks[base64.b64decode(token)] = int(rank)
    return tiktoken_module.Encoding(
        name=name,
        pat_str=spec.pattern,
        mergeable_ranks=mergeable_ranks,
        special_tokens=spec.special_tokens,
    )


def _acquire_encoding(tiktoken_module: Any, name: str) -> Any | None:
    resident = getattr(getattr(tiktoken_module, "registry", None), "ENCODINGS", None)
    if isinstance(resident, dict) and name in resident:
        return resident[name]
    cache_dir = _cache_dir()
    if cache_dir is None:
        return None
    ranks = _verified_ranks_bytes(cache_dir, name)
    return None if ranks is None else _build_encoding(tiktoken_module, ranks, name)


def _acquisition_worker(name: str, state: _Acquisition, requested_model: str | None) -> None:
    encoding = None
    unusable = False
    try:
        tiktoken_module = _import_tiktoken()
        if requested_model:
            # The first model request can bootstrap tiktoken here; dispatch its
            # own vocabulary before reading the default cache.
            get_local_encoding(requested_model)
        encoding = _acquire_encoding(tiktoken_module, name)
    except Exception as exc:
        unusable = True
        logger.info(
            "Could not load local %s ranks (%s); using token estimates", name, type(exc).__name__
        )
    finally:
        with state.lock:
            state.encoding = encoding
            state.unusable = unusable
            state.retry_at = time.monotonic() + _RETRY_INTERVAL_SECONDS
            state.acquiring = False
            state.worker = None


def _available_encoding(name: str, requested_model: str | None = None) -> Any | None:
    state = _states[name]
    if state.encoding is not None or state.unusable or state.acquiring:
        return state.encoding
    with state.lock:
        if state.encoding is not None or state.unusable or state.acquiring:
            return state.encoding
        if time.monotonic() < state.retry_at:
            return None
        state.acquiring = True
        worker = threading.Thread(
            target=_acquisition_worker,
            args=(name, state, requested_model),
            daemon=True,
            name="deeptutor-tiktoken-local-acquire",
        )
        state.worker = worker
    try:
        worker.start()
    except Exception:
        with state.lock:
            state.worker = None
            state.acquiring = False
            state.retry_at = time.monotonic() + _RETRY_INTERVAL_SECONDS
    return None


def get_local_encoding(model: str | None = None) -> Any | None:
    """Return a ready local tokenizer for the model, or schedule its acquisition.

    Model lookup only reads tiktoken's published in-memory model table. The
    caller never imports tiktoken, reads its cache, or waits for a worker.
    """
    if model:
        resolver = getattr(sys.modules.get("tiktoken.model"), "encoding_name_for_model", None)
        if resolver is None:
            _available_encoding(ENCODING_NAME, requested_model=model)
            return None
        try:
            name = resolver(model)
        except KeyError:
            name = ENCODING_NAME
        if name in _states:
            return _available_encoding(name)
    return _available_encoding(ENCODING_NAME)


def estimate_text(text: str) -> int:
    """Cold-cache estimate. ASCII averages four characters per token; CJK
    and emoji can take several tokens per character. Count UTF-8 bytes beyond
    the first at a higher rate without walking each character in Python.
    """
    if not text:
        return 0
    extra = 0 if text.isascii() else len(text.encode("utf-8", "replace")) - len(text)
    return max(1, len(text) // 4 + (extra * 5 + 7) // 8)


def model_encoding(model: str) -> Any | None:
    """Prefer a verified local o200k for newer model families, then cl100k."""
    name = model.lower().rsplit("/", 1)[-1]
    if name.startswith(("gpt-4o", "gpt-4.1", "gpt-5", "o1", "o3", "o4")):
        encoding = _available_encoding("o200k_base")
        if encoding is not None:
            return encoding
    return get_local_encoding()


__all__ = ["ENCODING_NAME", "get_local_encoding", "model_encoding", "estimate_text"]
