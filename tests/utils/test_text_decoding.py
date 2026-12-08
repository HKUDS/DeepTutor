"""Legacy single-byte encodings decode to the text the author wrote."""

from __future__ import annotations

import asyncio

import pytest

from deeptutor.utils.file_types import FileTypeRouter

TURKISH_PARAGRAPH = (
    "Öğrenciler sınav haftasında kütüphanede çalışıyor. Şirketin İstanbul'daki "
    "eğitim merkezi, ağaç gölgesinde ders işlemeyi seviyor. Ilık bir sabahta "
    "öğretmen, sorulara cevap verirken öğrencilerin dikkatini çekti. "
)

CHINESE = "这是一个中文测试文件，用于检查编码识别是否正确。用Python编程很有趣。"

# ISO-8859-1 Icelandic. Bytes 0xD0 0xDE 0xF0 0xFE are the same bytes cp1254 uses
# for Ğ Ş ğ ş, so this is the text a cp1254-first chain silently rewrites.
ICELANDIC = "Góðan daginn! Þór borðar brauð."


@pytest.mark.parametrize("repeat", [1, 2, 4])
def test_explicit_windows_1254_turkish_keeps_its_letters(repeat: int) -> None:
    text = TURKISH_PARAGRAPH * repeat
    assert FileTypeRouter.decode_bytes(text.encode("cp1254"), encoding="cp1254") == text


@pytest.mark.parametrize("text", ["Çiçek", "İyi günler"])
def test_short_explicit_windows_1254_turkish(text: str) -> None:
    # Short Turkish text is also valid GBK, so it can only be resolved by the
    # caller stating the codec; explicit selection stays deterministic.
    assert FileTypeRouter.decode_bytes(text.encode("cp1254"), encoding="cp1254") == text


@pytest.mark.parametrize("encoding", ["latin-1", "cp1252"])
def test_icelandic_western_european_text_is_unchanged(encoding: str) -> None:
    assert FileTypeRouter.decode_bytes(ICELANDIC.encode(encoding)) == ICELANDIC


def test_default_chain_does_not_guess_turkish() -> None:
    # 0xD0/0xDE/0xF0/0xFE are Ğ Ş ğ ş in cp1254 but Ð Þ ð þ in latin-1/cp1252.
    # Guessing cp1254 by default would rewrite Icelandic, so it is opt-in only.
    guessed = FileTypeRouter.decode_bytes(ICELANDIC.encode("latin-1"))
    assert guessed == ICELANDIC
    assert "Ğ" not in guessed and "Ş" not in guessed


@pytest.mark.parametrize("encoding", ["gbk", "gb18030"])
def test_chinese_encodings_are_unchanged(encoding: str) -> None:
    assert FileTypeRouter.decode_bytes(CHINESE.encode(encoding)) == CHINESE


@pytest.mark.parametrize(
    "text",
    [
        "Les élèves révisent à la bibliothèque, « c’est l’été ».",
        "Die Schüler lernen für die Prüfung – „schön“ und groß.",
    ],
)
def test_windows_1252_text_and_smart_quotes(text: str) -> None:
    assert FileTypeRouter.decode_bytes(text.encode("cp1252")) == text


def test_utf8_with_bom() -> None:
    assert FileTypeRouter.decode_bytes("﻿Çalışma notu".encode("utf-8")) == "﻿Çalışma notu"


@pytest.mark.parametrize("encoding", ["not-a-codec", "ascii"])
def test_unusable_explicit_encoding_falls_back_to_the_chain(encoding: str) -> None:
    # A wrong or unknown preference must never make decoding fail.
    payload = TURKISH_PARAGRAPH.encode("cp1254")
    assert FileTypeRouter.decode_bytes(payload, encoding=encoding) == (
        FileTypeRouter.decode_bytes(payload)
    )


@pytest.mark.parametrize("encoding", [None, "cp1254"])
def test_read_text_file_uses_the_same_chain(tmp_path, encoding) -> None:
    path = tmp_path / "notes.txt"
    path.write_bytes((TURKISH_PARAGRAPH * 2).encode("cp1254"))
    expected = TURKISH_PARAGRAPH * 2 if encoding else FileTypeRouter.decode_bytes(
        path.read_bytes()
    )
    assert asyncio.run(FileTypeRouter.read_text_file(str(path), encoding=encoding)) == expected
