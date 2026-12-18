import pytest

from deeptutor.reading.extract import extract_material
from deeptutor.reading.latex_delimit import delimit_bare_latex


def test_import_textbook_markdown_preserves_existing_math_links_and_code(tmp_path):
    source = tmp_path / "chapter.md"
    text = r"""# 向量
求向量 \overrightarrow{AB} 的长度。已知 $x^2$。
见 [图](images/a_1.png)。
"""
    source.write_text(text, encoding="utf-8")
    section = "\n".join(extract_material(source).units)
    assert r"$\overrightarrow{AB}$" in section
    assert "$x^2$" in section
    assert "[图](images/a_1.png)" in section
    assert delimit_bare_latex(section) == section
    ticks = chr(96) * 3
    code = f"{ticks}python\n# 中文 x^2\n{ticks}"
    assert delimit_bare_latex(code) == code
    assert delimit_bare_latex("English x^2 and a_1") == "English x^2 and a_1"


def test_fences_with_inline_backticks_remain_literal():
    for fence in (chr(96) * 3, "~~~"):
        text = fence + "\n" + chr(96) + "注释" + chr(96) + r"计算 \lambda" + "\n" + fence
        assert delimit_bare_latex(text) == text


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (r"分数\frac{a^{2}}{b}表示", r"分数$\frac{a^{2}}{b}$表示"),
        (r"根号\sqrt{x^{2}+1}的值", r"根号$\sqrt{x^{2}+1}$的值"),
        (r"设\sqrt{\frac{a}{b}}为", r"设$\sqrt{\frac{a}{b}}$为"),
        (r"则\frac{\sqrt{a^{2}+b^{2}}}{2}为", r"则$\frac{\sqrt{a^{2}+b^{2}}}{2}$为"),
    ],
)
def test_command_with_nested_brace_argument_is_wrapped_whole(text, expected):
    assert delimit_bare_latex(text) == expected


def test_command_whose_argument_nests_too_deep_is_left_alone():
    text = r"设\sqrt{\frac{\sqrt{\frac{a}{b}}}{c}}为"
    assert delimit_bare_latex(text) == text


def test_deep_formula_after_an_operator_keeps_its_inner_commands_unwrapped():
    text = r"计算\sqrt{x+\frac{\sqrt{\frac{a}{b}}}{c}}。"
    assert delimit_bare_latex(text) == text
