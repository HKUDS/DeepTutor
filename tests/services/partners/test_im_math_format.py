"""Unit tests for IM LaTeX-to-Unicode conversion and complex formula card PNG rendering."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from deeptutor.partners.bus.events import OutboundMessage
from deeptutor.partners.bus.queue import MessageBus
from deeptutor.partners.channels import math_format
from deeptutor.partners.channels.feishu import FeishuChannel, FeishuConfig
from deeptutor.partners.channels.math_format import (
    cleanup_temp_files,
    is_complex_latex,
    latex_to_unicode,
    prepare_im_math_message,
)
from deeptutor.partners.channels.weixin import WeixinChannel, WeixinConfig


def test_latex_to_unicode_converts_common_math_cleanly():
    src = r"当 $\lambda_1 = \frac{-b \pm \sqrt{b^2 - 4ac}}{2a}$ 且 $x \in \mathbb{R}$ 时，$x^2 + y^2 \le r^2$。"
    out = latex_to_unicode(src)
    assert "$" not in out
    assert "λ₁" in out
    assert "±" in out
    assert "√(b² - 4ac)" in out
    assert "∈ ℝ" in out
    assert "x² + y² ≤ r²" in out


def test_latex_to_unicode_preserves_code_and_currency():
    src = (
        "价格是 $5 到 $100.50，行内代码 `$x^2$` 不动，代码块也原样保留：\n"
        "```tex\n$$\\alpha + \\beta$$\n```\n"
        "但正文公式 $\\alpha + \\beta$ 会转换。"
    )
    out = latex_to_unicode(src)
    assert "$5 到 $100.50" in out
    assert "`$x^2$`" in out
    assert "```tex\n$$\\alpha + \\beta$$\n```" in out
    assert "但正文公式 α + β 会转换。" in out


def test_latex_to_unicode_handles_paren_bracket_delimiters_and_environments():
    src = r"行内 \(a_{n+1} = 2 a_n\)，以及 \[ \begin{bmatrix} 1 & 2 \\ 3 & 4 \end{bmatrix} \]"
    out = latex_to_unicode(src)
    assert "aₙ₊₁ = 2 aₙ" in out
    assert "[ 1, 2 ]" in out
    assert "[ 3, 4 ]" in out


def test_complexity_classifier_separates_simple_and_complex_formulas():
    assert is_complex_latex(r"E = mc^2") is False
    assert is_complex_latex(r"\lambda_1 = 2") is False
    assert is_complex_latex(r"\begin{bmatrix} 1 & 2 \\ 3 & 4 \end{bmatrix}") is True
    assert is_complex_latex(r"\int_{-\infty}^{\infty} e^{-x^2} dx = \sqrt{\pi}") is True
    assert is_complex_latex(r"\sum_{i=1}^n \frac{1}{i^2} = \frac{\pi^2}{6}") is True
    assert is_complex_latex(r"\begin{aligned} x + y &= 1 \\ x - y &= 3 \end{aligned}") is True


@pytest.mark.asyncio
async def test_prepare_im_math_message_merges_complex_blocks_into_single_png(tmp_path):
    content = (
        "特征值复习：行内 $\\lambda_1 = 3$。\n\n"
        "$$A = \\begin{bmatrix} 2 & 1 \\\\ 1 & 2 \\end{bmatrix}$$\n\n"
        "$$\\int_0^\\infty e^{-x^2} \\, dx = \\frac{\\sqrt{\\pi}}{2}$$"
    )
    res = await prepare_im_math_message(content, temp_dir=tmp_path)
    try:
        assert "λ₁ = 3" in res.content
        assert "[见公式图 (1)]" in res.content
        assert "[见公式图 (2)]" in res.content
        assert res.rendered_formula_count == 2
        assert len(res.media) == 1
        png_path = Path(res.media[0])
        assert png_path.is_file()
        assert png_path.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    finally:
        cleanup_temp_files(res.temp_files)


@pytest.mark.asyncio
async def test_prepare_im_math_message_falls_back_gracefully_when_renderer_fails(
    tmp_path, monkeypatch
):
    async def _fail(*args, **kwargs):
        return False

    monkeypatch.setattr(math_format, "render_formulas_card_png", _fail)
    content = "矩阵：$$\\begin{bmatrix} 1 & 2 \\\\ 3 & 4 \\end{bmatrix}$$"
    res = await prepare_im_math_message(content, temp_dir=tmp_path)
    assert res.media == []
    assert res.rendered_formula_count == 0
    assert "[ 1, 2 ]" in res.content
    assert "[ 3, 4 ]" in res.content
    assert "$$" not in res.content


@pytest.mark.asyncio
async def test_weixin_and_feishu_channels_format_math_and_clean_up_temp_files(
    tmp_path, monkeypatch
):
    # Test WeixinChannel.send
    wx = WeixinChannel(WeixinConfig(enabled=True, token="tok"), MessageBus())
    wx._client = object()
    wx._token = "tok"
    wx._context_tokens["wx-u1"] = "ctx-1"

    sent_wx_texts: list[str] = []
    sent_wx_media: list[str] = []

    async def _fake_wx_text(to_user_id: str, text: str, ctx: str) -> None:
        sent_wx_texts.append(text)

    async def _fake_wx_media(to_user_id: str, path: str, ctx: str) -> None:
        assert Path(path).is_file()
        sent_wx_media.append(path)

    wx._send_text = _fake_wx_text  # type: ignore[method-assign]
    wx._send_media_file = _fake_wx_media  # type: ignore[method-assign]

    msg = OutboundMessage(
        channel="weixin",
        chat_id="wx-u1",
        content="结果是 $\\alpha^2 + \\beta^2 = 1$：\n$$\\begin{bmatrix} 1 & 0 \\\\ 0 & 1 \\end{bmatrix}$$",
    )
    await wx.send(msg)
    assert len(sent_wx_texts) == 1
    assert "α² + β² = 1" in sent_wx_texts[0]
    assert "[见公式图]" in sent_wx_texts[0]
    assert len(sent_wx_media) == 1
    # Temp file cleaned up after send
    assert not Path(sent_wx_media[0]).exists()

    # Test FeishuChannel.send
    fs = FeishuChannel(
        FeishuConfig(enabled=True, app_id="cli_1", app_secret="sec_1"),
        MessageBus(),
    )
    fs._client = SimpleNamespace()
    uploaded_imgs: list[str] = []
    sent_fs_payloads: list[tuple[str, str]] = []

    def _fake_upload(path: str) -> str:
        assert Path(path).is_file()
        uploaded_imgs.append(path)
        return "img_v3_mock"

    def _fake_send(rid_type, rid, msg_type, content, reply_to=None, **kw) -> bool:
        sent_fs_payloads.append((msg_type, content))
        return True

    fs._upload_image_sync = _fake_upload  # type: ignore[method-assign]
    fs._send_message_sync = _fake_send  # type: ignore[method-assign]

    await fs.send(
        OutboundMessage(
            channel="feishu",
            chat_id="ou_123",
            content="公式 $\\lambda_1 = 2$：\n$$\\int_0^1 x^2 \\, dx = \\frac{1}{3}$$",
        )
    )
    assert len(uploaded_imgs) == 1
    assert not Path(uploaded_imgs[0]).exists()
    assert any(mt == "image" and "img_v3_mock" in body for mt, body in sent_fs_payloads)
    assert any("λ₁ = 2" in body and "[见公式图]" in body for _, body in sent_fs_payloads)
