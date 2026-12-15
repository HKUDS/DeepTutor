"""Tests for isolated subprocess pool, hard timeouts, worker recovery, and LRU caching."""

from __future__ import annotations

import asyncio
import sys

import pytest

from deeptutor.services.math_verify.extractor import extract_verifiable_formulas
from deeptutor.services.math_verify.models import RelationClaim, Verdict
from deeptutor.services.math_verify.pool import MathVerifyWorkerPool


@pytest.mark.asyncio
async def test_pool_verifies_in_subprocess_caches_and_reaps_idle() -> None:
    pool = MathVerifyWorkerPool(max_workers=2, idle_ttl_s=0.3)
    try:
        claim_ok = RelationClaim(
            relation_index=0,
            lhs_tex="(a+b)^2",
            op="=",
            rhs_tex="a^2 + 2ab + b^2",
            raw_tex="(a+b)^2 = a^2 + 2ab + b^2",
        )
        claim_bad = RelationClaim(
            relation_index=0,
            lhs_tex="(a+b)^2",
            op="=",
            rhs_tex="a^2 + b^2",
            raw_tex="(a+b)^2 = a^2 + b^2",
        )

        res_ok, res_bad = await asyncio.gather(
            pool.verify_claim("k_ok", claim_ok, timeout_s=5.0),
            pool.verify_claim("k_bad", claim_bad, timeout_s=5.0),
        )
        assert res_ok.verdict == Verdict.VALID
        assert res_bad.verdict == Verdict.INVALID
        assert res_bad.evidence is not None
        assert len(pool.cache) == 2

        # Cache hit works even after shutting down all workers
        await pool.shutdown()
        assert pool.idle_worker_count == 0
        cached_hit = await pool.verify_claim("k_ok_2", claim_ok, timeout_s=0.1)
        assert cached_hit.verdict == Verdict.VALID
        assert cached_hit.formula_key == "k_ok_2"
        assert cached_hit.elapsed_ms == 0
    finally:
        await pool.shutdown()


@pytest.mark.asyncio
async def test_pool_kills_hung_worker_on_timeout_and_recovers() -> None:
    # Inline helper script: hangs forever if lhs_tex == "HANG", otherwise delegates to real worker.
    helper_code = (
        "import json, sys, time\n"
        "from deeptutor.services.math_verify.worker import _handle_request\n"
        "out = sys.stdout; sys.stdout = sys.stderr\n"
        "for line in sys.stdin:\n"
        "    req = json.loads(line)\n"
        "    if req.get('lhs_tex') == 'HANG':\n"
        "        time.sleep(60)\n"
        "    resp = _handle_request(req)\n"
        "    out.write(json.dumps(resp) + '\\n'); out.flush()\n"
    )
    pool = MathVerifyWorkerPool(
        max_workers=1,
        _worker_cmd=[sys.executable, "-c", helper_code],
    )
    try:
        hang_claim = RelationClaim(
            relation_index=0,
            lhs_tex="HANG",
            op="=",
            rhs_tex="1",
            raw_tex="HANG = 1",
        )
        timed_out = await pool.verify_claim("k_hang", hang_claim, timeout_s=0.15)
        assert timed_out.verdict == Verdict.UNDECIDABLE
        assert timed_out.reason == "timeout"
        # Timeouts must not be cached
        assert len(pool.cache) == 0

        # Subsequent formula automatically spawns a fresh worker and succeeds
        valid_claim = RelationClaim(
            relation_index=0,
            lhs_tex="2 + 3",
            op="=",
            rhs_tex="5",
            raw_tex="2 + 3 = 5",
        )
        recovered = await pool.verify_claim("k_ok", valid_claim, timeout_s=5.0)
        assert recovered.verdict == Verdict.VALID
    finally:
        await pool.shutdown()


@pytest.mark.asyncio
async def test_worker_preserves_exact_values_and_equation_context() -> None:
    pool = MathVerifyWorkerPool(max_workers=1)
    try:
        for markdown, expected in (
            ("$0.1+0.2=0.3$", Verdict.VALID),
            ("$10^{-70}=0$", Verdict.INVALID),
            (r"$x+1=2x\Rightarrow x=1$", Verdict.UNDECIDABLE),
            (r"$$\begin{aligned}(x+1)^2&=x^2+2x+1\\&=x^2+1\end{aligned}$$", Verdict.INVALID),
            (r"$$\begin{aligned}2+2&=4\\x^2+2x+1&=x^2+1\end{aligned}$$", Verdict.UNDECIDABLE),
            ("$x^2+2x+1=x^2+1$", Verdict.UNDECIDABLE),
            ("$(x+1)^2=x^2+2x+1=x^2+1$", Verdict.INVALID),
        ):
            formulas, _ = extract_verifiable_formulas(markdown)
            formula = formulas[0]
            result = await pool.verify_claim(formula.formula_key, formula.claims[-1], timeout_s=5)
            assert result.verdict == expected, markdown
    finally:
        await pool.shutdown()
