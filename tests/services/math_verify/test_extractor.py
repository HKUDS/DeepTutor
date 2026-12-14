"""Unit tests for Markdown formula extraction, relation splitting, and key hashing."""

from __future__ import annotations

import json
from pathlib import Path

from deeptutor.services.math_verify.extractor import (
    extract_verifiable_formulas,
    has_verifiable_math_candidates,
)
from deeptutor.services.math_verify.formula_key import (
    compute_formula_key,
    normalize_tex_for_key,
)

FIXTURES_DIR = Path(__file__).resolve().parents[2] / "fixtures"


def test_delimiters_and_code_masking() -> None:
    md = """
Here is inline $2 + 2 = 4$ and paren \\(3 \\times 3 = 9\\).

```python
# Inside fenced code: $1 + 1 = 3$
x = "$5 + 5 = 99$"
```

Inline code `$7 + 7 = 0$` is ignored, while display:
\\[
(a+b)^2 = a^2 + 2ab + b^2
\\]
and double-dollar:
$$\\sin^2 x + \\cos^2 x = 1$$
"""
    assert has_verifiable_math_candidates(md) is True
    formulas, overflow = extract_verifiable_formulas(md, max_formulas=50)
    assert overflow == 0
    assert len(formulas) == 4
    extracted_tex = [f.raw_tex for f in formulas]
    assert "2 + 2 = 4" in extracted_tex
    assert r"3 \times 3 = 9" in extracted_tex
    assert "(a+b)^2 = a^2 + 2ab + b^2" in extracted_tex
    assert r"\sin^2 x + \cos^2 x = 1" in extracted_tex


def test_chained_relations_and_leading_definition_head() -> None:
    md = "$$f(x) = (x+1)^2 - 1 = x^2 + 2x + 1 - 1 = x(x+2)$$"
    formulas, _ = extract_verifiable_formulas(md)
    assert len(formulas) == 1
    claims = formulas[0].claims
    # Leading ``f(x) = (x+1)^2 - 1`` is stripped as definition head; remaining 2 steps verified!
    assert len(claims) == 2
    assert claims[0].lhs_tex == "(x+1)^2 - 1"
    assert claims[0].rhs_tex == "x^2 + 2x + 1 - 1"
    assert claims[1].lhs_tex == "x^2 + 2x + 1 - 1"
    assert claims[1].rhs_tex == "x(x+2)"


def test_aligned_environment_continuation_chain() -> None:
    md = r"""
$$
\begin{aligned}
(a+b)^2 &= (a+b)(a+b) \\
&= a^2 + ab + ba + b^2 \\
&= a^2 + 2ab + b^2
\end{aligned}
$$
"""
    formulas, _ = extract_verifiable_formulas(md)
    assert len(formulas) == 1
    claims = formulas[0].claims
    assert len(claims) == 3
    assert claims[0].lhs_tex == "(a+b)^2"
    assert claims[0].rhs_tex == "(a+b)(a+b)"
    assert claims[1].lhs_tex == "(a+b)(a+b)"
    assert claims[2].rhs_tex == "a^2 + 2ab + b^2"


def test_definitions_and_plain_expressions_are_skipped() -> None:
    md = "Let $f(x) = x^2 + 1$, sequence $a_n = 2n$, constant $k = 5$, and expression $x^2 + 1$."
    assert has_verifiable_math_candidates(md) is False
    formulas, _ = extract_verifiable_formulas(md)
    assert formulas == []


def test_max_formulas_cap_reports_overflow() -> None:
    md = " ".join(f"${k} + {k} = {2 * k}$" for k in range(1, 8))
    formulas, overflow = extract_verifiable_formulas(md, max_formulas=3)
    assert len(formulas) == 3
    assert overflow == 4


def test_formula_key_invariance_and_shared_fixture() -> None:
    k1 = compute_formula_key(r"(a + b)^2 = a^2 + 2ab + b^2")
    k2 = compute_formula_key(r"\displaystyle \left(a+b\right)^2 \, = \quad a^2+2ab+b^2 \notag")
    assert k1 == k2
    assert len(k1) == 16

    vectors = json.loads((FIXTURES_DIR / "math_verify_keys.json").read_text(encoding="utf-8"))
    for vec in vectors:
        assert normalize_tex_for_key(vec["tex"]) == vec["normalized"], vec["name"]
        assert compute_formula_key(vec["tex"]) == vec["key"], vec["name"]
