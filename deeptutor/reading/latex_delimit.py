"""Restore missing math delimiters in imported textbook Markdown."""

from __future__ import annotations

import re

# Commands commonly emitted by textbook OCR.
COMMANDS = """
Delta Downarrow Gamma Lambda Leftarrow Leftrightarrow Omega Phi Pi Psi Rightarrow Sigma
Theta Uparrow Upsilon Xi alpha angle approx arccos arcsin arctan ast bar because beta
bigcap bigcup bigoplus bigotimes binom boldsymbol bullet cap cdot cdots cfrac chi circ
cong coprod cos cot csc cup dbinom ddot ddots deg degree delta dfrac div dot dots
downarrow emptyset epsilon equiv eta exists exp forall frac gamma ge geq gets hat iiint
iint in infty int iota kappa lambda land ldots le leftarrow leftrightarrow leq lg lim ln
log lor mapsto mathbf mathcal mathit mathrm max measuredangle min mp mu nabla ne neg neq
nexists ni notin nu odot oint omega omicron ominus operatorname oplus oslash otimes
overbrace overleftarrow overline overrightarrow parallel partial perp phi pi pm pmb prime
prod propto psi rho rightarrow sec sigma sim simeq sin sqrt square star subset subseteq
substack sum supset supseteq tan tau text tfrac therefore theta tilde times to triangle
underbrace underline uparrow upsilon varepsilon varnothing varphi varpi varrho varsigma
vartheta vdots vec widehat widetilde xi zeta
""".split()

# ── Regexes ─────────────────────────────────────────────────────────────────

# CJK ideographs + CJK punctuation + fullwidth forms.
_CJK = "一-鿿　-〿＀-￯"
CJK_RE = re.compile(f"[{_CJK}]")
_LATIN = "0-9A-Za-z"

# A brace group nested up to three deep (\frac{\sqrt{a^{2}+b^{2}}}{2}); Python's
# re has no recursion. Deeper groups are left unwrapped (see _left_ok/_right_ok).
_BRACE_GROUP = r"\{(?:[^{}]|\{(?:[^{}]|\{[^{}]*\})*\})*\}"

# \command + optional 1-2 brace args (\frac{a}{b}) + any ^/_ sub-sup chain.
_FRAG_CMD = "|".join(sorted(COMMANDS, key=len, reverse=True))
_FRAG_ARGS = rf"(?:\s*{_BRACE_GROUP}){{1,2}}"
_FRAG_SUBS = rf"(?:[\^_](?:{_BRACE_GROUP}|[{_LATIN}]))*"
FRAGMENT_RE = re.compile(rf"\\(?:{_FRAG_CMD})(?:{_FRAG_ARGS})?{_FRAG_SUBS}")

# Bare sub/superscript: single letter base + short exponent (x^2, a_1, x^{n}).
SUBSUP_RE = re.compile(
    rf"(?<![{_LATIN}$\\])(?P<frag>[A-Za-z][\^_](?:{_BRACE_GROUP}|[{_LATIN}]{{1,3}}))"
)

# Punctuation that may sit between a formula and Chinese prose without
# breaking the fragment (math operators, halfwidth brackets).
_MATH_ADJACENT = "=+-*/<>:([{'\""

# ── 数学主体行（P5fix 召回补丁）─────────────────────────────────────────────

# 散文信号：命令剥掉后残留的小写英文词（"and"、"is"、"here"）——出现即不是
# 纯数学串。全大写 2-4 字母（OA、AB、CB）与单字母变量不算词。
_LOWERCASE_WORD_RE = re.compile(r"(?<![A-Za-z\\])[a-z]{2,}")

# Maximal runs of non-CJK characters — the unit 整行/整段数学 wraps as one.
_RUN_RE = re.compile(f"[^{_CJK}]+")


def _is_math_dominant(run: str) -> bool:
    """A non-CJK run that *is* the math: ≥2 whitelisted commands, an equation
    operator, no prose words, no URL.

    ``\\mu a`` 这类"命令+变量"连写不是 FRAGMENT_RE 片段（右邻字母被
    ``_right_ok`` 刻意挡下），所以逐片段包装在连等式串上必然漏——这种串
    只能整体包。判定收得极紧：``=`` 把无关的命令并列表（``\\lambda 与
    \\mu``）挡在外面，剥掉命令后残留任何小写英文词（散文）即不算，
    英文句子在构造上就被排除。
    """
    if "=" not in run or "://" in run:
        return False
    if len(FRAGMENT_RE.findall(run)) < 2:
        return False
    # 命令连同其花括号参数一起剥掉，\text{...} 里的词、向量记号 OA 不触发散文判定。
    return _LOWERCASE_WORD_RE.search(FRAGMENT_RE.sub(" ", run)) is None


def _wrap_math_runs(line: str) -> str | None:
    """Wrap every math-dominant non-CJK run of *line* in one ``$...$`` span.

    Returns the rewritten line, or ``None`` when nothing qualified (caller
    falls back to the per-fragment path). Runs may sit 整行 or between 中文 —
    ``(1) a+b=\\overrightarrow{OA}+\\overrightarrow{AB}=\\overrightarrow{OB};``
    and ``\\lambda(\\mu a)=(\\lambda\\mu)a，即数乘结合律。`` both qualify.
    """
    out: list[str] = []
    pos = 0
    changed = False
    for m in _RUN_RE.finditer(line):
        run = m.group(0)
        core = run.strip()
        if not core or not _is_math_dominant(core):
            continue
        changed = True
        left = run[: len(run) - len(run.lstrip())]
        right = run[len(run.rstrip()) :]
        out.append(line[pos : m.start()])
        out.append(f"{left}${core}${right}")
        pos = m.end()
    if not changed:
        return None
    out.append(line[pos:])
    return "".join(out)


def _process_plain_line(line: str, chunk_has_cjk: bool) -> str:
    """One plain (unprotected) line: 整段数学主体优先，否则逐片段包装."""
    wrapped = _wrap_math_runs(line)
    if wrapped is not None:
        # 数学串已整体入 $...$；剩余片段继续逐片段包装（$...$ 自动受保护）。
        parts = []
        for chunk, protected in _segments(wrapped):
            parts.append(chunk if protected else _wrap_subsup(_wrap_commands(chunk)))
        return "".join(parts)
    if not chunk_has_cjk:
        # 老防线保持：无中文的行不做逐片段包装（英文句子/代码在构造上不碰）。
        return line
    return _wrap_subsup(_wrap_commands(line))


def _process_plain_chunk(chunk: str) -> str:
    chunk_has_cjk = _has_cjk(chunk)
    if "\n" not in chunk:
        return _process_plain_line(chunk, chunk_has_cjk)
    return "\n".join(_process_plain_line(line, _has_cjk(line)) for line in chunk.split("\n"))


def _has_cjk(text: str) -> bool:
    return CJK_RE.search(text) is not None


def _left_ok(chunk: str, start: int) -> bool:
    """True when the char before *start* can open a math fragment."""
    if start == 0:
        return True
    prev = chunk[start - 1]
    # Only an escaped/delimiter context blocks; whitespace and punctuation
    # before a formula are routine in OCR'd Chinese prose.
    # A "{" before the command means it sits inside an argument the regex
    # could not take whole; wrapping it would split the formula.
    return prev not in "\\${"


def _right_ok(chunk: str, end: int) -> bool:
    """True when the char after *end* can close a math fragment."""
    if end >= len(chunk):
        return True
    nxt = chunk[end]
    if nxt == "\\" and FRAGMENT_RE.match(chunk, end):
        # Adjacent command chain: \\lambda\\overrightarrow{OA} is one formula.
        return True
    # A trailing latin letter means the "command" is really part of a word
    # (e.g. \\text inside \\textbf) — not a standalone formula.
    # A "{" here is an argument nested too deep to match: leave it all alone.
    return not ((nxt.isascii() and nxt.isalpha()) or nxt in "\\${")


def _wrap_commands(chunk: str) -> str:
    """Wrap whitelisted bare ``\\command`` fragments in ``$...$``."""
    out: list[str] = []
    pos = 0
    depth = 0
    cursor = 0
    for m in FRAGMENT_RE.finditer(chunk):
        while cursor < m.start():
            ch = chunk[cursor]
            if ch == "\\":
                cursor += 2
                continue
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth = max(0, depth - 1)
            cursor += 1
        if depth or not _left_ok(chunk, m.start()) or not _right_ok(chunk, m.end()):
            continue
        out.append(chunk[pos : m.start()])
        out.append(f"${m.group(0)}$")
        pos = m.end()
    out.append(chunk[pos:])
    return "".join(out)


def _adjacent_cjk(chunk: str, pos: int, step: int) -> bool:
    """CJK directly at *pos*, allowing one OCR-typical space before it.

    ``step`` is +1 (look right from a fragment end) or -1 (look left from a
    fragment start); a space between the fragment and the Chinese char is
    tolerated because MinerU frequently inserts one.
    """
    j = pos
    if 0 <= j < len(chunk) and chunk[j] == " ":
        j += step
    return 0 <= j < len(chunk) and CJK_RE.match(chunk[j]) is not None


def _wrap_subsup(chunk: str) -> str:
    """Wrap bare ``x^2`` / ``a_1`` forms — 中文紧邻 on at least one side."""
    out: list[str] = []
    pos = 0
    for m in SUBSUP_RE.finditer(chunk):
        start, end = m.span("frag")
        left_cjk = _adjacent_cjk(chunk, start - 1, -1)
        right_cjk = _adjacent_cjk(chunk, end, 1)
        # 谨慎: require Chinese adjacency (direct or across one space) on one
        # side, so "x^2 and y_1 are variables" in English prose never qualifies.
        if not (left_cjk or right_cjk):
            continue
        if not _right_ok(chunk, end):
            continue
        out.append(chunk[pos:start])
        out.append(f"${m.group('frag')}$")
        pos = end
    out.append(chunk[pos:])
    return "".join(out)


# ── Segment scanner: protect code / math / markdown syntax ─────────────────

_MD_LINK_RE = re.compile(r"!?\[[^\]]*\]\([^)\s]*\)")
_BARE_URL_RE = re.compile(r"https?://\S+")


def _segments(text: str) -> list[tuple[str, bool]]:
    """Split *text* into (chunk, protected) segments, left to right.

    Protected segments are emitted verbatim; plain segments carry the prose
    that may contain bare LaTeX.
    """
    out: list[tuple[str, bool]] = []
    plain: list[str] = []
    i = 0
    n = len(text)

    def flush_plain() -> None:
        if plain:
            out.append(("".join(plain), False))
            plain.clear()

    while i < n:
        ch = text[i]
        if ch == "`" or text.startswith("~~~", i):
            end_marker = i + 1
            while end_marker < n and text[end_marker] == ch:
                end_marker += 1
            delimiter = text[i:end_marker]
            end = text.find(delimiter, end_marker)
            span = text[i : end + len(delimiter)] if end != -1 else text[i:]
            flush_plain()
            out.append((span, True))
            i += len(span)
            continue
        if ch == "$":
            if text.startswith("$$", i):
                end = text.find("$$", i + 2)
                span = text[i : end + 2] if end != -1 else text[i:]
            else:
                j = i + 1
                while j < n and text[j] != "$":
                    if text[j] == "\\":
                        j += 1
                    j += 1
                span = text[i : j + 1] if j < n else text[i:]
            flush_plain()
            out.append((span, True))
            i += len(span)
            continue
        if text.startswith("\\(", i) or text.startswith("\\[", i):
            close = "\\)" if text[i + 1] == "(" else "\\]"
            end = text.find(close, i + 2)
            span = text[i : end + 2] if end != -1 else text[i:]
            flush_plain()
            out.append((span, True))
            i += len(span)
            continue
        m = _MD_LINK_RE.match(text, i) or _BARE_URL_RE.match(text, i)
        if m:
            flush_plain()
            out.append((m.group(0), True))
            i = m.end()
            continue
        plain.append(ch)
        i += 1
    flush_plain()
    return out


def delimit_bare_latex(text: str) -> str:
    """Wrap bare LaTeX math fragments in ``$...$`` for KaTeX rendering.

    Idempotent: text that is already fully delimited round-trips unchanged.
    Plain chunks go line by line: an 整行数学主体 line wraps whole, everything
    else keeps the 中文紧邻 per-fragment path (English sentences, URLs and
    currency amounts pass through untouched).
    """
    if not text or ("\\" not in text and "^" not in text and "_" not in text):
        return text
    parts: list[str] = []
    for chunk, protected in _segments(text):
        if protected:
            parts.append(chunk)
            continue
        parts.append(_process_plain_chunk(chunk))
    return "".join(parts)
