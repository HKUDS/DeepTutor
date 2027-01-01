import { render, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import QuizBlock from "@/app/(shell)/(workspace)/learning/books/components/blocks/QuizBlock";
import MarkdownRenderer from "@/components/common/MarkdownRenderer";
import { initI18n } from "@/i18n/init";
import type { Block } from "@/lib/book-types";

initI18n("zh");

describe("math Markdown rendering", () => {
  it("renders the plain inline formulas from the reported chat response with KaTeX", async () => {
    const { container } = render(
      <MarkdownRenderer
        content="假设有一个函数 $f(x)$，在 $x=2$ 这个点上，函数值趋近 $5$。"
        variant="prose"
      />,
    );

    await waitFor(() => {
      expect(container.querySelectorAll(".katex")).toHaveLength(3);
    });
    expect(container).not.toHaveTextContent("$f(x)$");
    expect(container).not.toHaveTextContent("$x=2$");
  });

  it("renders the formulas a model wrote without $ delimiters", async () => {
    const { container } = render(
      <MarkdownRenderer
        content={"反演律 \\overline{A+B}=\\bar{A}\\bar{B} 必须熟练。"}
        variant="prose"
      />,
    );

    await waitFor(() => {
      expect(container.querySelectorAll(".katex")).toHaveLength(1);
    });
    // KaTeX keeps the source in a MathML <annotation>, so assert on what the
    // reader actually sees rather than on the element's text content.
    expect(container.querySelector(".katex-html")?.textContent).not.toContain(
      "\\overline",
    );
  });

  it("renders a formula the model put in a code span", async () => {
    const { container } = render(
      <MarkdownRenderer
        content={"反演律 `\\overline{A+B}=\\bar{A}\\bar{B}` 必须熟练。"}
        variant="prose"
      />,
    );

    await waitFor(() => {
      expect(container.querySelectorAll(".katex")).toHaveLength(1);
    });
    expect(container.querySelector("code")).toBeNull();
  });

  it("keeps the explanation after a punctuated matrix out of KaTeX", async () => {
    const content = [
      "$$",
      "Q=\\begin{pmatrix}1 & 0 \\\\ 0 & 1\\end{pmatrix}",
      "$$。",
      "",
      "**为什么？** 因为 $Q$ 是单位矩阵。",
      "",
      "$$",
      "Q^T Q = I",
      "$$",
    ].join("\n");
    const { container } = render(
      <MarkdownRenderer content={content} variant="prose" />,
    );

    await waitFor(() => {
      expect(container.querySelectorAll(".katex")).toHaveLength(3);
    });
    expect(container.querySelector(".katex-error")).toBeNull();
    expect(container.querySelectorAll(".katex-display")).toHaveLength(2);
    expect(container.querySelector(".katex-display mtable")).not.toBeNull();
    expect(container.querySelector(".katex-display mtext")).toHaveTextContent("。");
    expect(container.querySelector("strong")).toHaveTextContent("为什么？");
  });

  it("closes a display immediately after an escaped dollar", async () => {
    const content =
      "$$c = 3 +\n5\\$$$\n\nNext **bold** with $Q$.\n\n$$\nz = 1\n$$";
    const { container } = render(
      <MarkdownRenderer content={content} variant="prose" />,
    );

    await waitFor(() => {
      expect(container.querySelectorAll(".katex-display")).toHaveLength(2);
    });
    expect(container.querySelector(".katex-error")).toBeNull();
    expect(container.querySelectorAll(".katex")).toHaveLength(3);
    expect(
      container.querySelector(".katex-display .katex-html"),
    ).toHaveTextContent("5$");
    expect(container.querySelector("strong")).toHaveTextContent("bold");
  });

  it("keeps a punctuated display and the following paragraph in the same list item", async () => {
    const content =
      "1. First\n\n   $$\n   a+b\n   $$。\n\n   more text\n\n2. Second";
    const { container } = render(
      <MarkdownRenderer content={content} variant="prose" />,
    );

    await waitFor(() => {
      expect(container.querySelector(".katex-display")).not.toBeNull();
    });
    expect(container.querySelectorAll("ol")).toHaveLength(1);
    const items = container.querySelectorAll("ol > li");
    expect(items).toHaveLength(2);
    expect(items[0].querySelector(".katex-display mtext")).toHaveTextContent("。");
    expect(items[0]).toHaveTextContent("more text");
    expect(items[1]).toHaveTextContent("Second");
  });

  it("keeps prices as prices in a message that also renders maths", async () => {
    const { container } = render(
      <MarkdownRenderer
        content={"设 $x=1$。门票 $5 和 $10，共 $15。"}
        variant="prose"
      />,
    );

    await waitFor(() => {
      expect(container.querySelectorAll(".katex").length).toBeGreaterThanOrEqual(
        1,
      );
    });
    expect(container).toHaveTextContent("门票 $5 和 $10，共 $15。");
  });

  it("renders generated quiz stems and option formulas with KaTeX", async () => {
    const block: Block = {
      id: "math-quiz",
      type: "quiz",
      status: "ready",
      title: "",
      params: {},
      payload: {
        questions: [
          {
            question_id: "q1",
            question: "若 $f(x)=x^2$，则 $f(2)$ 等于多少？",
            question_type: "multiple_choice",
            options: { A: "$2$", B: "$4$" },
            correct_answer: "B",
            explanation: "代入可得 $f(2)=2^2=4$。",
          },
        ],
      },
      source_anchors: [],
      metadata: {},
      error: "",
      created_at: 0,
      updated_at: 0,
    };

    const { container } = render(<QuizBlock block={block} />);

    await waitFor(() => {
      expect(container.querySelectorAll(".katex").length).toBeGreaterThanOrEqual(
        4,
      );
    });
    expect(container).not.toHaveTextContent("$f(x)=x^2$");
    expect(container).not.toHaveTextContent("$4$");
  });
});
