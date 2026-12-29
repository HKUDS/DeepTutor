import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import QuizBlock from "@/app/(shell)/(workspace)/learning/books/components/blocks/QuizBlock";
import { initI18n } from "@/i18n/init";
import type { Block } from "@/lib/book-types";

vi.mock("@/components/common/MarkdownRenderer", () => ({ default: ({ content }: { content: string }) => <>{content}</> }));
initI18n("en");

it("stores an unresolved book choice ungraded without painting it wrong", async () => {
  const user = userEvent.setup();
  const onAttempt = vi.fn();
  const block: Block = {
    id: "quiz", type: "quiz", status: "ready", title: "", params: {},
    payload: { questions: [{ question_id: "q1", question: "Capital?", question_type: "choice", options: { A: "Berlin", B: "Paris" }, correct_answer: "Capital of France" }] },
    source_anchors: [], metadata: {}, error: "", created_at: 0, updated_at: 0,
  };
  render(<QuizBlock block={block} onAttempt={onAttempt} />);
  await user.click(screen.getByRole("button", { name: /Paris/ }));
  await user.click(screen.getByRole("button", { name: "Reveal answer" }));
  expect(screen.getByRole("button", { name: /Paris/ }).className).not.toContain("border-rose-300");
  expect(screen.getByText("Capital of France")).toBeInTheDocument();
  await waitFor(() => expect(onAttempt).toHaveBeenCalledWith(block, expect.objectContaining({ questionId: "q1", userAnswer: "B", isCorrect: undefined })));
});
