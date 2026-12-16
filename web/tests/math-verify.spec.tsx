import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import React from "react";
import { act, render, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import AssistantResponse from "@/components/common/AssistantResponse";
import { segmentFormulaOffsets } from "@/lib/math-verify-offsets";
import RichMarkdownRenderer from "@/components/common/RichMarkdownRenderer";
import { MathVerifyProvider } from "@/components/common/MathVerifyBadge";
import { MathVerifySummaryPill } from "@/features/chat/messages/MathVerifySummaryPill";
import { useMathVerify } from "@/features/chat/messages/useMathVerify";
import { initI18n } from "@/i18n/init";
import {
  computeFormulaKey,
  looksLikeVerifiableRelationTex,
  normalizeTexForKey,
} from "@/lib/math-verify-key";
import type { MathVerifyRecord } from "@/lib/math-verify-types";

initI18n("zh");

interface SharedKeyVector {
  name: string;
  tex: string;
  normalized: string;
  key: string;
}

describe("math-verify-key cross-language parity", () => {
  it("matches the shared Python fixture vectors bit-for-bit", () => {
    const fixturePath = resolve(
      __dirname,
      "../../tests/fixtures/math_verify_keys.json",
    );
    const vectors = JSON.parse(
      readFileSync(fixturePath, "utf8"),
    ) as SharedKeyVector[];
    expect(vectors.length).toBeGreaterThanOrEqual(4);

    for (const vec of vectors) {
      expect(normalizeTexForKey(vec.tex), vec.name).toBe(vec.normalized);
      expect(computeFormulaKey(vec.tex), vec.name).toBe(vec.key);
    }
  });

  it("distinguishes verifiable relational formulas from plain expressions and definitions", () => {
    expect(looksLikeVerifiableRelationTex("x^2 + 1")).toBe(false);
    expect(looksLikeVerifiableRelationTex("f(x) = x^2 + 1")).toBe(false);
    expect(looksLikeVerifiableRelationTex("k = 3")).toBe(false);
    expect(looksLikeVerifiableRelationTex("(a+b)^2 = a^2 + 2ab + b^2")).toBe(
      true,
    );
    expect(looksLikeVerifiableRelationTex("\\sin^2 x + \\cos^2 x = 1")).toBe(
      true,
    );
  });
});

describe("RichMarkdownRenderer + rehypeMathVerify + MathVerifyBadge", () => {
  it("renders valid, invalid, and chained badges alongside KaTeX without leftover <pre>", async () => {
    const validTex = "(a+b)^2 = a^2 + 2ab + b^2";
    const invalidChainTex = "(x+1)^2 = x^2 + 2x + 1 = x^2 + 1";
    const undecTex = "\\sqrt{x^2} = x";

    const validKey = computeFormulaKey(validTex);
    const chainKey = computeFormulaKey(invalidChainTex);
    const undecKey = computeFormulaKey(undecTex);

    const record: MathVerifyRecord = {
      version: 1,
      status: "done",
      summary: { valid: 2, invalid: 1, undecidable: 1, unchecked: 0 },
      items: [
        {
          formula_key: validKey,
          tex: validTex,
          relation_index: 0,
          verdict: "valid",
          evidence: { method: "symbolic" },
        },
        {
          formula_key: chainKey,
          tex: "(x+1)^2 = x^2 + 2x + 1",
          relation_index: 0,
          verdict: "valid",
          evidence: { method: "symbolic" },
        },
        {
          formula_key: chainKey,
          tex: "x^2 + 2x + 1 = x^2 + 1",
          relation_index: 1,
          verdict: "invalid",
          evidence: {
            counterexample: { x: "2" },
            lhs: "9",
            rhs: "5",
          },
        },
        {
          formula_key: undecKey,
          tex: undecTex,
          relation_index: 0,
          verdict: "undecidable",
          reason: "missing_assumptions",
        },
      ],
    };

    const markdown = [
      `Inline valid $${validTex}$ and undecidable $${undecTex}$ with plain variable $x$.`,
      "",
      `$$${invalidChainTex}$$`,
    ].join("\n");

    const { container, rerender } = render(
      <MathVerifyProvider value={{ record, showUndecidable: false }}>
        <RichMarkdownRenderer content={markdown} enableMath />
      </MathVerifyProvider>,
    );

    await waitFor(() => {
      expect(container.querySelector(".katex")).not.toBeNull();
      expect(container.querySelector(".katex-display")).not.toBeNull();
    });

    // Display math wrapper must not break rehype-katex's <pre> replacement
    expect(container.querySelector("pre")).toBeNull();

    expect(
      container.querySelector(
        `[data-mv-wrapper="${validKey}"] [data-mv-badge="valid"]`,
      ),
    ).not.toBeNull();

    // Chained formula aggregates to `invalid` when any relation_index is invalid
    const invalidBadge = container.querySelector(
      `[data-mv-wrapper="${chainKey}"] [data-mv-badge="invalid"]`,
    );
    expect(invalidBadge).not.toBeNull();
    expect(invalidBadge?.getAttribute("aria-label")).toContain("x = 2");

    // Undecidable badge is hidden by default when showUndecidable=false
    expect(container.querySelector(`[data-mv-badge="undecidable"]`)).toBeNull();

    // Turning showUndecidable=true reveals the ? badge
    rerender(
      <MathVerifyProvider value={{ record, showUndecidable: true }}>
        <RichMarkdownRenderer content={markdown} enableMath />
      </MathVerifyProvider>,
    );
    expect(
      container.querySelector(
        `[data-mv-wrapper="${undecKey}"] [data-mv-badge="undecidable"]`,
      ),
    ).not.toBeNull();
  });

  it("suppresses badges inside trace variant even when MathVerifyProvider is active", async () => {
    const tex = "2 + 2 = 4";
    const record: MathVerifyRecord = {
      status: "done",
      items: [
        {
          formula_key: computeFormulaKey(tex),
          tex,
          relation_index: 0,
          verdict: "valid",
        },
      ],
    };
    const { container } = render(
      <MathVerifyProvider value={{ record, showUndecidable: true }}>
        <RichMarkdownRenderer content={`$${tex}$`} enableMath variant="trace" />
      </MathVerifyProvider>,
    );
    await waitFor(() => {
      expect(container.querySelector(".katex")).not.toBeNull();
    });
    expect(container.querySelector("[data-mv-badge]")).toBeNull();
  });
});

describe("useMathVerify exponential backoff polling", () => {
  const originalFetch = globalThis.fetch;

  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
    globalThis.fetch = originalFetch;
  });

  it("keeps polling healthy jobs beyond the old local deadline", async () => {
    let status = "running";
    globalThis.fetch = vi.fn(
      async () => new Response(JSON.stringify({ math_verify: { status } })),
    );
    const { result, unmount } = renderHook(() =>
      useMathVerify("s1", 42, { status: "pending" }),
    );
    await act(async () => {
      await vi.advanceTimersByTimeAsync(70_000);
    });
    expect(result.current.record?.status).toBe("running");
    expect(result.current.isPolling).toBe(true);
    status = "done";
    await act(async () => {
      await vi.advanceTimersByTimeAsync(8_000);
    });
    expect(result.current.record?.status).toBe("done");
    unmount();
  });

  it("resumes a paused status query without starting another job", async () => {
    let offline = true;
    const methods: string[] = [];
    globalThis.fetch = vi.fn(async (_url, init) => {
      methods.push(init?.method ?? "GET");
      if (offline) throw new Error("offline");
      return new Response(JSON.stringify({ math_verify: { status: "done" } }));
    });
    const { result, unmount } = renderHook(() =>
      useMathVerify("s1", 42, { status: "running" }),
    );
    await act(async () => {
      await vi.advanceTimersByTimeAsync(60_000);
    });
    expect(result.current.pollingPaused).toBe(true);
    expect(result.current.record?.status).toBe("running");
    offline = false;
    act(() => result.current.resumePolling());
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1_000);
    });
    expect(result.current.record?.status).toBe("done");
    expect(new Set(methods)).toEqual(new Set(["GET"]));
    unmount();
  });

  it("polls with exponential backoff until done and cleans up on unmount", async () => {
    let callCount = 0;
    const fetchMock = vi.fn(async () => {
      callCount += 1;
      const status = callCount < 3 ? "running" : "done";
      return new Response(
        JSON.stringify({
          session_id: "s1",
          message_id: "42",
          show_undecidable: true,
          math_verify: {
            version: 1,
            status,
            summary: {
              valid: status === "done" ? 1 : 0,
              invalid: 0,
              undecidable: 0,
              unchecked: 0,
            },
            items: [],
          },
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    });
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    const { result, unmount } = renderHook(() =>
      useMathVerify("s1", 42, { status: "pending" }),
    );

    expect(result.current.isPolling).toBe(true);
    expect(fetchMock).toHaveBeenCalledTimes(0);

    // 1st poll fires at 1000ms
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1000);
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(result.current.record?.status).toBe("running");

    // 2nd poll backs off by +1000ms (initial nextDelay=1000, then doubled to 2000)
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1000);
    });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(result.current.record?.status).toBe("running");

    // 3rd poll backs off to 2000ms -> receives "done" and stops polling
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000);
    });
    expect(fetchMock).toHaveBeenCalledTimes(3);
    expect(result.current.record?.status).toBe("done");
    expect(result.current.isPolling).toBe(false);
    expect(result.current.showUndecidable).toBe(true);

    // No further polls after terminal status
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10_000);
    });
    expect(fetchMock).toHaveBeenCalledTimes(3);
    unmount();
  });
});

describe("math verification identity", () => {
  it("separates repeated inline and display chains and leaves overflow unmarked", async () => {
    const tex = "1=1=2";
    const base = {
      tex,
      formula_key: computeFormulaKey(tex),
      relation_index: 0,
    };
    const record: MathVerifyRecord = {
      status: "done",
      items: [
        { ...base, verdict: "valid" },
        { ...base, relation_index: 1, verdict: "undecidable" },
        { ...base, verdict: "valid" },
        {
          ...base,
          relation_index: 1,
          verdict: "invalid",
          evidence: { lhs: "1e+150", rhs: "1e+150", difference: "1" },
        },
      ],
    };
    const { container } = render(
      <MathVerifyProvider value={{ record, showUndecidable: true }}>
        <RichMarkdownRenderer
          content={"**$1=1=2$**\n\n$$\n1=1=2\n$$\n\n$1=1=2$"}
          enableMath
        />
      </MathVerifyProvider>,
    );
    await waitFor(() =>
      expect(container.querySelectorAll(".katex")).toHaveLength(3),
    );
    const badges = container.querySelectorAll("[data-mv-badge]");
    expect(
      Array.from(badges, (node) => node.getAttribute("data-mv-badge")),
    ).toEqual(["undecidable", "invalid"]);
    expect(badges[1].getAttribute("aria-label")).toContain("Δ = 1");
  });

  it("switches records with identical timestamps and counts across messages and sessions", () => {
    const { result, rerender } = renderHook(
      ({ sid, mid, marker }) =>
        useMathVerify(sid, mid, {
          status: "done",
          updated_at: 1,
          items: [],
          trigger: marker,
        }),
      { initialProps: { sid: "s1", mid: 42, marker: "a" } },
    );
    rerender({ sid: "s1", mid: 43, marker: "b" });
    expect(result.current.record?.trigger).toBe("b");
    rerender({ sid: "s2", mid: 43, marker: "c" });
    expect(result.current.record?.trigger).toBe("c");
  });

  it("ignores a late manual verification after switching messages", async () => {
    let respond!: (response: Response) => void;
    const pending = new Promise<Response>((resolve) => {
      respond = resolve;
    });
    vi.stubGlobal(
      "fetch",
      vi.fn(() => pending),
    );
    try {
      const { result, rerender } = renderHook((id) => useMathVerify("s1", id), {
        initialProps: 42,
      });
      let request!: Promise<void>;
      act(() => {
        request = result.current.triggerVerify();
      });
      rerender(43);
      expect(result.current.isTriggering).toBe(false);
      await act(async () => {
        respond(
          new Response(
            JSON.stringify({
              math_verify: { status: "done" },
              show_undecidable: true,
            }),
          ),
        );
        await request;
      });
      expect(result.current.record).toBeNull();
      expect(result.current.showUndecidable).toBe(false);
    } finally {
      vi.unstubAllGlobals();
    }
  });
});

it("matches repeated formulas across folded segments and inline answer boundaries", async () => {
  const tex = "2x=x+1";
  const base = { tex, formula_key: computeFormulaKey(tex), relation_index: 0 };
  const record: MathVerifyRecord = {
    status: "done",
    items: [
      { ...base, verdict: "undecidable" },
      { ...base, verdict: "invalid" },
      { ...base, verdict: "valid" },
    ],
  };
  const segments = [
    { kind: "text", key: "intro", text: "Given \\(2x=x+1\\)\n\n`$2x=x+1$`" },
    { kind: "trace", key: "tool", text: "$2x=x+1$" },
    {
      kind: "text",
      key: "final",
      text: "$2x=x+1$\n\n[[answer:q1]]\n\n$$\n2x=x+1\n$$",
    },
  ];
  const offsets = segmentFormulaOffsets(segments);
  const renderReply = (expanded: boolean) => (
    <MathVerifyProvider value={{ record, showUndecidable: true }}>
      {expanded && (
        <AssistantResponse
          content={segments[0].text}
          formulaOffsets={offsets.get("intro")}
        />
      )}
      <AssistantResponse
        content={segments[2].text}
        formulaOffsets={offsets.get("final")}
      />
    </MathVerifyProvider>
  );
  const { container, rerender } = render(renderReply(false));
  const badges = () =>
    Array.from(container.querySelectorAll("[data-mv-badge]"), (node) =>
      node.getAttribute("data-mv-badge"),
    );
  await waitFor(() => expect(badges()).toEqual(["invalid", "valid"]));
  rerender(renderReply(true));
  await waitFor(() =>
    expect(badges()).toEqual(["undecidable", "invalid", "valid"]),
  );
  rerender(renderReply(false));
  expect(badges()).toEqual(["invalid", "valid"]);
});

it("reports progress and unchecked relations without marking a partial chain valid", async () => {
  const tex = "1=1=2";
  const record: MathVerifyRecord = {
    status: "running",
    items: [
      {
        tex,
        formula_key: computeFormulaKey(tex),
        relation_index: 0,
        relation_count: 2,
        verdict: "valid",
      },
    ],
    summary: { valid: 1, invalid: 0, undecidable: 0, unchecked: 2 },
  };
  const state = {
    record,
    isPolling: true,
    pollingPaused: false,
    resumePolling: vi.fn(),
    isTriggering: false,
    moduleUnavailable: false,
    triggerVerify: vi.fn(),
    showUndecidable: false,
  };
  const ui = (current: MathVerifyRecord, pollingPaused = false) => (
    <MathVerifyProvider value={{ record: current, pollingPaused }}>
      <RichMarkdownRenderer content={"$1=1=2$"} enableMath />
      <MathVerifySummaryPill
        state={{ ...state, record: current, pollingPaused }}
      />
    </MathVerifyProvider>
  );
  const { container, rerender } = render(ui(record));
  await waitFor(() =>
    expect(container.querySelector('[data-mv-badge="pending"]')).not.toBeNull(),
  );
  expect(container.querySelector("[data-mv-summary]")?.textContent).toContain(
    "1/3",
  );
  rerender(ui(record, true));
  expect(container.querySelector("[data-mv-badge]")).toBeNull();
  expect(container.querySelector("button")?.textContent).toMatch(
    /继续查询|Resume polling/,
  );
  rerender(ui({ ...record, status: "done" }));
  expect(container.querySelector("[data-mv-badge]")).toBeNull();
  expect(container.querySelector("[data-mv-summary]")?.textContent).toMatch(
    /2 (条未校验|unchecked)/,
  );
  rerender(
    ui({
      status: "done",
      summary: { valid: 0, invalid: 0, undecidable: 0, unchecked: 3 },
    }),
  );
  expect(container.querySelector("[data-mv-summary]")?.textContent).toMatch(
    /3 (条未校验|unchecked)/,
  );
  expect(
    container.querySelector("[data-mv-summary]")?.textContent,
  ).not.toContain("✓");
});

describe("math verification loading indicators", () => {
  it("skips standalone operators and grouped variable assignments", () => {
    for (const tex of [
      "=",
      "\\sim",
      "\\displaystyle \\neq",
      "\\Rightarrow",
      "<=",
      "-b=5",
      "a=1,b=-5,c=6",
      "x_1=2,\\quad x_2=3",
      "\\alpha=1\\qquad \\beta=2",
    ])
      expect(looksLikeVerifiableRelationTex(tex), tex).toBe(false);
  });
  it("keeps computations, self references and comparisons", () => {
    for (const tex of [
      "x=x+1",
      "\\pi=3",
      "\\Delta=1>0",
      "x=1\\Rightarrow x^2=1",
      "=5",
      "-b=b+1",
      "a=1,\\quad 2+2=5",
      "x_1=1+2=3,\\;x_2=2",
    ])
      expect(looksLikeVerifiableRelationTex(tex), tex).toBe(true);
  });
});
