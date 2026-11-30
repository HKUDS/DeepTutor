import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import AskTutorButton from "@/components/coco/practice/AskTutorButton";
import { buildTutorPrompt } from "@/components/coco/practice/prompt";
import { consumePendingPrompt } from "@/lib/pending-prompt";

const QUESTION = "某运动员参加 8 场比赛……第 8 场至少得多少分？";

describe("buildTutorPrompt", () => {
  it("asks for hints, not the answer, and carries the learner's work", () => {
    const text = buildTutorPrompt({ question: QUESTION, answer: "  后3场共45分  ", revealed: false });
    expect(text).toContain("先不要直接告诉我答案");
    expect(text).toContain(QUESTION);
    expect(text).toContain("我写到这里：\n后3场共45分");
  });

  it("says so when nothing is written yet", () => {
    const text = buildTutorPrompt({ question: QUESTION, answer: "   ", revealed: false });
    expect(text).toContain("我还没想出怎么下手");
  });

  it("lists choice options and the picked keys", () => {
    const text = buildTutorPrompt({
      question: "哪个对？",
      options: { A: "甲", B: "乙" },
      answer: "B",
      revealed: false,
    });
    expect(text).toContain("A. 甲\nB. 乙");
    expect(text).toContain("我选的是：B");
  });

  it("after the reveal asks to explain the reference solution", () => {
    const text = buildTutorPrompt({
      question: QUESTION,
      answer: "",
      revealed: true,
      reference: "17",
      explanation: "121－45－59＝17",
    });
    expect(text).toContain("看了参考答案和解析，还是不太懂");
    expect(text).toContain("参考答案：17");
    expect(text).toContain("解析：121－45－59＝17");
    expect(text).not.toContain("先不要直接告诉我答案");
  });
});

describe("AskTutorButton", () => {
  afterEach(() => vi.restoreAllMocks());

  it("stores the prompt for the chat composer and opens a new chat tab", () => {
    const open = vi.spyOn(window, "open").mockReturnValue(null);
    render(<AskTutorButton question={QUESTION} answer="" revealed={false} />);
    fireEvent.click(screen.getByRole("button", { name: /问 AI 老师/ }));
    expect(open).toHaveBeenCalledWith("/chat", "_blank");
    expect(consumePendingPrompt()).toContain(QUESTION);
  });
});
