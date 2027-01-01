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

function multipleSelectBlock(): Block {
  return {
    id: "quiz", type: "quiz", status: "ready", title: "", params: {},
    payload: { questions: [{ question_id: "q1", question: "Which are prime?", question_type: "multiple_select", options: { A: "2", B: "4", C: "5", D: "6" }, correct_answer: "A,C" }] },
    source_anchors: [], metadata: {}, error: "", created_at: 0, updated_at: 0,
  };
}

it("lets readers answer a book multiple_select question by exact set", async () => {
  const user = userEvent.setup();
  const onAttempt = vi.fn();
  const block = multipleSelectBlock();
  render(<QuizBlock block={block} onAttempt={onAttempt} />);
  expect(screen.getByText("Select all that apply.")).toBeInTheDocument();
  for (const label of [/2/, /4/, /5/, /6/]) {
    expect(screen.getByRole("button", { name: label })).toBeInTheDocument();
  }
  // Toggle B on and back off, then pick C before A: order must not matter.
  await user.click(screen.getByRole("button", { name: /4/ }));
  await user.click(screen.getByRole("button", { name: /4/ }));
  await user.click(screen.getByRole("button", { name: /5/ }));
  await user.click(screen.getByRole("button", { name: /2/ }));
  await user.click(screen.getByRole("button", { name: "Reveal answer" }));
  expect(screen.queryByRole("button", { name: "Got it right" })).not.toBeInTheDocument();
  await waitFor(() => expect(onAttempt).toHaveBeenCalledWith(block, expect.objectContaining({ questionId: "q1", userAnswer: "A,C", isCorrect: true })));
});

it("records one attempt per reveal, not per post-reveal selection change", async () => {
  const user = userEvent.setup();
  const onAttempt = vi.fn();
  const block = multipleSelectBlock();
  render(<QuizBlock block={block} onAttempt={onAttempt} />);
  await user.click(screen.getByRole("button", { name: /2/ }));
  await user.click(screen.getByRole("button", { name: /5/ }));
  await user.click(screen.getByRole("button", { name: "Reveal answer" }));
  await waitFor(() => expect(onAttempt).toHaveBeenCalledTimes(1));
  expect(onAttempt).toHaveBeenLastCalledWith(block, expect.objectContaining({ questionId: "q1", userAnswer: "A,C", isCorrect: true }));
  // Deselect/reselect while the answer is showing: no new graded attempt.
  await user.click(screen.getByRole("button", { name: /5/ }));
  await user.click(screen.getByRole("button", { name: /5/ }));
  await user.click(screen.getByRole("button", { name: /2/ }));
  expect(onAttempt).toHaveBeenCalledTimes(1);
  // Explicit retry: hide, then reveal again records a fresh attempt.
  await user.click(screen.getByRole("button", { name: "Hide answer" }));
  await user.click(screen.getByRole("button", { name: "Reveal answer" }));
  await waitFor(() => expect(onAttempt).toHaveBeenCalledTimes(2));
  expect(onAttempt).toHaveBeenLastCalledWith(block, expect.objectContaining({ questionId: "q1", userAnswer: "C", isCorrect: false }));
});

it("grades a partial book multiple_select answer incorrect", async () => {
  const user = userEvent.setup();
  const onAttempt = vi.fn();
  const block = multipleSelectBlock();
  render(<QuizBlock block={block} onAttempt={onAttempt} />);
  await user.click(screen.getByRole("button", { name: /2/ }));
  await user.click(screen.getByRole("button", { name: "Reveal answer" }));
  await waitFor(() => expect(onAttempt).toHaveBeenCalledWith(block, expect.objectContaining({ questionId: "q1", userAnswer: "A", isCorrect: false })));
});

it("grades only the selection captured at reveal time", async () => {
  const user = userEvent.setup();
  const onAttempt = vi.fn();
  const block = multipleSelectBlock();
  render(<QuizBlock block={block} onAttempt={onAttempt} />);
  // Reveal with nothing selected, then pick the correct set while the
  // answer is showing: no attempt may be recorded for this reveal.
  await user.click(screen.getByRole("button", { name: "Reveal answer" }));
  await user.click(screen.getByRole("button", { name: /2/ }));
  await user.click(screen.getByRole("button", { name: /5/ }));
  expect(onAttempt).not.toHaveBeenCalled();
  // Hide and reveal again with A+C selected: exactly one correct attempt.
  await user.click(screen.getByRole("button", { name: "Hide answer" }));
  await user.click(screen.getByRole("button", { name: "Reveal answer" }));
  await waitFor(() => expect(onAttempt).toHaveBeenCalledTimes(1));
  expect(onAttempt).toHaveBeenLastCalledWith(block, expect.objectContaining({ questionId: "q1", userAnswer: "A,C", isCorrect: true }));
});
