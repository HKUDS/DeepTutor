"""Unit tests for IM LaTeX-to-Unicode conversion and complex formula card PNG rendering."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import time
from types import SimpleNamespace

import pytest

from deeptutor.partners.bus.events import OutboundMessage
from deeptutor.partners.bus.queue import MessageBus
from deeptutor.partners.channels import math_format
from deeptutor.partners.channels.base import ChannelDeliveryError
from deeptutor.partners.channels.feishu import FeishuChannel, FeishuConfig
from deeptutor.partners.channels.math_format import (
    cleanup_temp_files,
    is_complex_latex,
    latex_to_unicode,
    prepare_im_math_message,
)
from deeptutor.partners.channels.weixin import WeixinChannel, WeixinConfig
from deeptutor.services.partners.manager import PartnerConfig, PartnerManager

_HAS_ZIAMATH_AND_PYMUPDF = bool(
    importlib.util.find_spec("ziamath") and importlib.util.find_spec("pymupdf")
)
_TINY_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xff\xff"
    b"?\x00\x05\xfe\x02\xfeA\xe2\x1b\xb8\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _mock_card_renderer(monkeypatch):
    async def _fake_render(
        formulas: list[str], output_path: Path, *, timeout_s: float = 8.0
    ) -> bool:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(_TINY_PNG)
        return True

    monkeypatch.setattr(math_format, "render_formulas_card_png", _fake_render)


def test_latex_to_unicode_converts_common_math_cleanly():
    src = r"当 $\lambda_1 = \frac{-b \pm \sqrt{b^2 - 4ac}}{2a}$ 且 $x \in \mathbb{R}$ 时，$x^2 + y^2 \le r^2$，极大值是 $2$，$\Delta x$ 趋近 $0$。"
    out = latex_to_unicode(src)
    assert "$" not in out
    assert "λ₁" in out
    assert "±" in out
    assert "√(b² - 4ac)" in out
    assert "∈ ℝ" in out
    assert "x² + y² ≤ r²" in out
    assert "极大值是 2" in out
    assert "Δx" in out
    assert "Δ x" not in out


def test_latex_to_unicode_preserves_code_links_shell_vars_regex_and_currency():
    src = (
        "价格是 $5 到 $100.50，价格是$5元，set $HOME/bin:$PATH ok，\n"
        "regex \\(\\d+\\) captures，$my_var_name$ 不改，\n"
        "[see $x^2$](https://e.com/a_b_c?x=$y$)，\n"
        "行内代码 `$x^2$` 和 ``$y^2$`` 不动，代码块也原样保留：\n"
        "```tex\n$$\\alpha + \\beta$$\n```\n"
        "~~~tex\n$$\\gamma + \\delta$$\n~~~\n"
        "    $z^2$\n"
        "但正文公式 $\\alpha + \\beta$ 会转换。"
    )
    out = latex_to_unicode(src)
    assert "$5 到 $100.50" in out
    assert "价格是$5元" in out
    assert "set $HOME/bin:$PATH ok" in out
    assert "regex \\(\\d+\\) captures" in out
    assert "$my_var_name$" in out
    assert "(https://e.com/a_b_c?x=$y$)" in out
    assert "`$x^2$`" in out
    assert "``$y^2$``" in out
    assert "```tex\n$$\\alpha + \\beta$$\n```" in out
    assert "~~~tex\n$$\\gamma + \\delta$$\n~~~" in out
    assert "    $z^2$" in out
    assert "但正文公式 α + β 会转换。" in out


def test_latex_to_unicode_handles_paren_bracket_delimiters_and_environments():
    src = r"行内 \(a_{n+1} = 2 a_n\)，以及 \[ \begin{bmatrix} 1 & 2 \\ 3 & 4 \end{bmatrix} \]"
    out = latex_to_unicode(src)
    assert "aₙ₊₁ = 2 aₙ" in out
    assert "[ 1, 2 ]" in out
    assert "[ 3, 4 ]" in out


def test_latex_to_unicode_is_linear_and_recursion_safe():
    # 50k unclosed \( must not exhibit O(n^2) backtracking.
    t0 = time.monotonic()
    unclosed = r"\(" * 50_000
    assert latex_to_unicode(unclosed) == unclosed
    assert time.monotonic() - t0 < 1.0

    # Deeply nested \frac must not raise RecursionError.
    nested = "$" + r"\frac{1}{" * 3000 + "x" + "}" * 3000 + "$"
    out = latex_to_unicode(nested)
    assert isinstance(out, str)


def test_complexity_classifier_separates_simple_and_complex_formulas():
    assert is_complex_latex(r"E = mc^2") is False
    assert is_complex_latex(r"\lambda_1 = 2") is False
    assert is_complex_latex(r"\begin{bmatrix} 1 & 2 \\ 3 & 4 \end{bmatrix}") is True
    assert is_complex_latex(r"\int_{-\infty}^{\infty} e^{-x^2} dx = \sqrt{\pi}") is True
    assert is_complex_latex(r"\sum_{i=1}^n \frac{1}{i^2} = \frac{\pi^2}{6}") is True
    assert is_complex_latex(r"\begin{aligned} x + y &= 1 \\ x - y &= 3 \end{aligned}") is True


@pytest.mark.asyncio
async def test_prepare_im_math_message_merges_complex_blocks_into_single_png(tmp_path, monkeypatch):
    _mock_card_renderer(monkeypatch)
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
        assert len(res.formula_media) == 1
        assert "[见公式图" not in res.fallback_content
        png_path = Path(res.media[0])
        assert png_path.is_file()
        assert png_path.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    finally:
        cleanup_temp_files(res.temp_files)


@pytest.mark.asyncio
@pytest.mark.skipif(not _HAS_ZIAMATH_AND_PYMUPDF, reason="ziamath + pymupdf not installed")
async def test_real_ziamath_renders_formula_card_png(tmp_path):
    content = (
        "复习：\n\n"
        "$$A = \\begin{pmatrix} 1 & 2 \\\\ 3 & 4 \\end{pmatrix}$$\n\n"
        "$$\\int_0^\\infty e^{-x^2} \\, dx = \\frac{\\sqrt{\\pi}}{2}$$"
    )
    res = await prepare_im_math_message(content, temp_dir=tmp_path)
    try:
        assert res.rendered_formula_count == 2
        assert len(res.formula_media) == 1
        assert Path(res.formula_media[0]).read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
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
async def test_weixin_and_feishu_channels_format_math_only_for_companions_and_clean_up(
    partners_root, tmp_path, monkeypatch
):
    _mock_card_renderer(monkeypatch)
    mgr = PartnerManager()
    mgr.save_config("comp-math", PartnerConfig(name="Buddy", is_companion=True))
    mgr.save_config("regular-bot", PartnerConfig(name="Regular", is_companion=False))
    monkeypatch.setattr("deeptutor.services.partners.manager.get_partner_manager", lambda: mgr)

    # 1. Companion WeixinChannel sends text BEFORE formula card image and cleans temp file.
    wx = WeixinChannel(WeixinConfig(enabled=True, token="tok"), MessageBus())
    wx.partner_id = "comp-math"
    wx._client = object()
    wx._token = "tok"
    wx._context_tokens["wx-u1"] = "ctx-1"

    events_order: list[tuple[str, str]] = []

    async def _fake_wx_text(to_user_id: str, text: str, ctx: str) -> None:
        events_order.append(("text", text))

    async def _fake_wx_media(to_user_id: str, path: str, ctx: str) -> None:
        assert Path(path).is_file()
        events_order.append(("media", path))

    wx._send_text = _fake_wx_text  # type: ignore[method-assign]
    wx._send_media_file = _fake_wx_media  # type: ignore[method-assign]

    msg = OutboundMessage(
        channel="weixin",
        chat_id="wx-u1",
        content="结果是 $\\alpha^2 + \\beta^2 = 1$：\n$$\\begin{bmatrix} 1 & 0 \\\\ 0 & 1 \\end{bmatrix}$$",
    )
    await wx.send(msg)
    assert [kind for kind, _ in events_order] == ["text", "media"]
    assert "α² + β² = 1" in events_order[0][1]
    assert "[见公式图]" in events_order[0][1]
    assert not Path(events_order[1][1]).exists()

    # 2. Weixin temp file is cleaned up even when context_token is missing.
    created_paths: list[Path] = []
    orig_prepare = math_format.prepare_im_math_message

    async def _spy_prepare(*args, **kwargs):
        res = await orig_prepare(*args, **kwargs)
        created_paths.extend(Path(p) for p in res.temp_files)
        return res

    monkeypatch.setattr("deeptutor.partners.channels.weixin.prepare_im_math_message", _spy_prepare)
    wx._context_tokens.pop("wx-u1", None)
    with pytest.raises(ChannelDeliveryError) as exc_info:
        await wx.send(msg)
    assert exc_info.value.error_code == "weixin_context_token_missing"
    assert created_paths and all(not p.exists() for p in created_paths)

    # 3. Non-companion WeixinChannel leaves raw content untouched.
    wx_regular = WeixinChannel(WeixinConfig(enabled=True, token="tok"), MessageBus())
    wx_regular.partner_id = "regular-bot"
    wx_regular._client = object()
    wx_regular._token = "tok"
    wx_regular._context_tokens["wx-u2"] = "ctx-2"
    regular_texts: list[str] = []

    async def _reg_text(to_user_id: str, text: str, ctx: str) -> None:
        regular_texts.append(text)

    wx_regular._send_text = _reg_text  # type: ignore[method-assign]
    await wx_regular.send(
        OutboundMessage(channel="weixin", chat_id="wx-u2", content="raw $x^2$ stays")
    )
    assert regular_texts == ["raw $x^2$ stays"]

    # 4. Companion FeishuChannel passes dedup_uuid, sends text before image, and cleans temp file.
    fs = FeishuChannel(
        FeishuConfig(enabled=True, app_id="cli_1", app_secret="sec_1"),
        MessageBus(),
    )
    fs.partner_id = "comp-math"
    fs._client = SimpleNamespace()
    uploaded_imgs: list[str] = []
    sent_fs_payloads: list[tuple[str, str, str | None]] = []

    def _fake_upload(path: str) -> str:
        assert Path(path).is_file()
        uploaded_imgs.append(path)
        return "img_v3_mock"

    def _fake_send(rid_type, rid, msg_type, content, reply_to=None, **kw) -> bool:
        sent_fs_payloads.append((msg_type, content, kw.get("dedup_uuid")))
        return True

    fs._upload_image_sync = _fake_upload  # type: ignore[method-assign]
    fs._send_message_sync = _fake_send  # type: ignore[method-assign]

    await fs.send(
        OutboundMessage(
            channel="feishu",
            chat_id="ou_123",
            content="公式 $\\lambda_1 = 2$：\n$$\\int_0^1 x^2 \\, dx = \\frac{1}{3}$$",
            metadata={"companion_message_id": "pro_dedup_99"},
        )
    )
    assert len(uploaded_imgs) == 1
    assert not Path(uploaded_imgs[0]).exists()
    assert sent_fs_payloads[-1][0] == "image"
    assert "img_v3_mock" in sent_fs_payloads[-1][1]
    assert all(uid and uid.startswith("pro_dedup_99-p") for _, _, uid in sent_fs_payloads)
    assert any("λ₁ = 2" in body and "[见公式图]" in body for _, body, _ in sent_fs_payloads)
