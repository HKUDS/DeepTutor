import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { PracticeSession } from "@/components/learning/practice/PracticeSession";
import { MasteryQuestionReview } from "@/components/space/learning/MasteryQuestionReview";
import { PracticeImport } from "@/components/learning/practice/PracticeImport";
import { initI18n } from "@/i18n/init";
import * as api from "@/lib/practice-api";
import { PRACTICE_SOLVE_PARAM, stagePracticeSolve } from "@/lib/practice-solve-handoff";
import * as workspaceScope from "@/lib/workspace-scope";

vi.mock("@/lib/practice-solve-handoff", async importOriginal => ({
  ...(await importOriginal<typeof import("@/lib/practice-solve-handoff")>()),
  stagePracticeSolve: vi.fn(),
}));

vi.mock("next/dynamic", () => ({
  default:
    () =>
    ({ content }: { content: string }) => <div>{content}</div>,
}));
vi.mock("@/lib/practice-api", async importOriginal => ({
  ...(await importOriginal<typeof api>()),
  getMasteryPracticeQueue: vi.fn(),
  getPracticeQuestion: vi.fn(),
  checkPracticeAnswer: vi.fn(),
  getPracticeFeedback: vi.fn(),
  savePracticeReview: vi.fn(),
  previewPracticeImport: vi.fn(),
  commitPracticeImport: vi.fn(),
  downloadPracticeTemplate: vi.fn(),
}));
initI18n("en");

const practiceQuestion = {
  entry: {
    id: 8,
    session_id: "lesson",
    session_title: "Lesson",
    turn_id: "",
    question_id: "q1",
    difficulty: "",
    user_answer: "",
    source: "deep_question",
    material_id: "",
    material_title: "",
    section_id: "",
    section_title: "",
    score_trend: "new",
    is_correct: false,
    resolved: false,
    bookmarked: false,
    followup_session_id: "",
    created_at: 100,
    updated_at: 100,
    question: "Which ocean?",
    options: { A: "Pacific", B: "Atlantic" },
    correct_answer: "B",
    explanation: "Reference explanation",
    question_type: "single_choice",
  },
  state: { version: 2, review_count: 1, is_mistake: true, due_at: 100 },
} satisfies Awaited<ReturnType<typeof api.getPracticeQuestion>>;

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(api.getPracticeQuestion).mockResolvedValue(practiceQuestion);
  vi.mocked(api.checkPracticeAnswer).mockResolvedValue({ correct: true });
  vi.mocked(api.savePracticeReview).mockResolvedValue({
    due_at: 200000,
    is_mistake: true,
    correct: true,
    rating: "good",
  });
});

it("opens a new solve chat with the question and options while preserving the practice turn", async () => {
  const open = vi.spyOn(window, "open").mockReturnValue(null);
  const activeWorkspace = vi.spyOn(workspaceScope, "activeWorkspaceId").mockReturnValue("current");
  vi.mocked(stagePracticeSolve).mockReturnValue("launch-1");
  try {
    render(<PracticeSession questions={[{ id: 8, content_workspace_id: "source" }]} onClose={vi.fn()} />);
    const choice = await screen.findByRole("radio", { name: "A Pacific" });
    fireEvent.click(choice);
    fireEvent.click(screen.getByRole("button", { name: "Solve with AI" }));
    expect(stagePracticeSolve).toHaveBeenCalledWith({
      prompt: "Which ocean?\n\nA. Pacific\nB. Atlantic",
      workspaceId: "current",
    });
    expect(open).toHaveBeenCalledWith(
      `/chat?${PRACTICE_SOLVE_PARAM}=launch-1&dt_workspace=current`,
      "_blank",
      "noopener,noreferrer",
    );
    expect(choice).toBeChecked();
    expect(api.checkPracticeAnswer).not.toHaveBeenCalled();
    expect(api.savePracticeReview).not.toHaveBeenCalled();
  } finally {
    open.mockRestore();
    activeWorkspace.mockRestore();
  }
});

it.each([
  ["Which ocean?\n\nA. **Pa**cific\nB. Atlantic", ""],
  ["Which ocean?\n\nA. **Pa**cific", "\n\nB. Atlantic"],
  ["Which ocean?\n\nA. Arctic\nB. Atlantic", "\n\nA. Pacific"],
])("preserves the formatted stem and only adds distinct choices for %j", async (question, extra) => {
  const open = vi.spyOn(window, "open").mockReturnValue(null);
  vi.mocked(stagePracticeSolve).mockReturnValue("launch-1");
  vi.mocked(api.getPracticeQuestion).mockResolvedValueOnce({
    ...practiceQuestion,
    entry: { ...practiceQuestion.entry, question },
  });
  try {
    render(<PracticeSession ids={[8]} onClose={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Solve with AI" }));
    expect(stagePracticeSolve).toHaveBeenCalledWith(
      expect.objectContaining({ prompt: question + extra }),
    );
  } finally {
    open.mockRestore();
  }
});

it("hides reference answers, waits for the server, and only counts saved reviews", async () => {
  let finish!: (value: Awaited<ReturnType<typeof api.savePracticeReview>>) => void;
  vi.mocked(api.savePracticeReview).mockImplementation(
    () =>
      new Promise(resolve => {
        finish = resolve;
      }),
  );
  render(<PracticeSession ids={[8]} onClose={vi.fn()} />);
  await screen.findByText("Which ocean?");
  expect(screen.queryByText("Reference explanation")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("radio", { name: "B Atlantic" }));
  fireEvent.click(screen.getByRole("button", { name: "Check and reveal answer" }));
  await screen.findByText("Reference explanation");
  expect(api.checkPracticeAnswer).toHaveBeenCalledWith(8, "B", undefined);
  fireEvent.click(screen.getByRole("button", { name: "Mastered · Next question" }));
  expect(screen.queryByText("Practice complete")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Mastered · Next question" })).toBeDisabled();
  await act(async () =>
    finish({ due_at: 200000, is_mistake: true, correct: true, rating: "good" }),
  );
  expect(await screen.findByText("Practice complete")).toBeInTheDocument();
  expect(api.savePracticeReview).toHaveBeenCalledWith(
    8,
    expect.objectContaining({ version: 2, answer: "B", rating: "good" }),
    undefined,
  );
});

it("keeps a failed save retryable with the same submission ID", async () => {
  vi.mocked(api.savePracticeReview).mockRejectedValueOnce(new Error("Network interrupted"));
  render(<PracticeSession ids={[8]} onClose={vi.fn()} />);
  fireEvent.click(await screen.findByRole("radio", { name: "B Atlantic" }));
  fireEvent.click(screen.getByRole("button", { name: "Check and reveal answer" }));
  fireEvent.click(await screen.findByRole("button", { name: "Mastered · Next question" }));
  await screen.findByText("Network interrupted");
  expect(screen.queryByText("Practice complete")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Mastered · Next question" }));
  await screen.findByText("Practice complete");
  expect(vi.mocked(api.savePracticeReview).mock.calls[0]).toEqual(
    vi.mocked(api.savePracticeReview).mock.calls[1],
  );
});

it("does not allow a success rating when the server marked the answer wrong", async () => {
  vi.mocked(api.checkPracticeAnswer).mockResolvedValue({ correct: false });
  render(<PracticeSession ids={[8]} onClose={vi.fn()} />);
  fireEvent.click(await screen.findByRole("radio", { name: "A Pacific" }));
  fireEvent.click(screen.getByRole("button", { name: "Check and reveal answer" }));
  await screen.findByText("Needs another try");
  expect(screen.queryByRole("button", { name: "Mastered · Next question" })).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Practice again" })).not.toBeDisabled();
});

it("requires reloading a stale question instead of retrying its old version", async () => {
  vi.mocked(api.savePracticeReview).mockRejectedValueOnce(
    new api.PracticeRequestError("Question changed", 409),
  );
  render(<PracticeSession ids={[8]} onClose={vi.fn()} />);
  fireEvent.click(await screen.findByRole("radio", { name: "B Atlantic" }));
  fireEvent.click(screen.getByRole("button", { name: "Check and reveal answer" }));
  fireEvent.click(await screen.findByRole("button", { name: "Mastered · Next question" }));
  fireEvent.click(await screen.findByRole("button", { name: "Reload question" }));
  await waitFor(() => expect(api.getPracticeQuestion).toHaveBeenCalledTimes(2));
  expect(screen.queryByText("Reference explanation")).not.toBeInTheDocument();
});

it("keeps forgotten questions in the round and removes only mastered questions", async () => {
  vi.mocked(api.checkPracticeAnswer).mockResolvedValueOnce({ correct: false });
  vi.mocked(api.savePracticeReview).mockResolvedValueOnce({ due_at: 200, is_mistake: true, correct: false, rating: "again" });
  render(<PracticeSession questions={[{ id: 8, content_workspace_id: "source-a" }]} onClose={vi.fn()} />);
  fireEvent.click(await screen.findByRole("radio", { name: "A Pacific" }));
  fireEvent.click(screen.getByRole("button", { name: "Check and reveal answer" }));
  fireEvent.click(await screen.findByRole("button", { name: "Practice again" }));
  await waitFor(() => expect(api.getPracticeQuestion).toHaveBeenCalledTimes(2));
  expect(screen.getByText("1 remaining")).toBeInTheDocument();
  expect(screen.queryByText("Practice complete")).not.toBeInTheDocument();
  fireEvent.click(await screen.findByRole("button", { name: "I have mastered this" }));
  expect(await screen.findByText("Practice complete")).toBeInTheDocument();
  expect(api.savePracticeReview).toHaveBeenLastCalledWith(8, expect.objectContaining({ self_report: true, rating: "good" }), "source-a");
  expect(screen.getByText("0 remaining")).toBeInTheDocument();
});

it("loads and saves equal question IDs in their own workspaces", async () => {
  render(<PracticeSession questions={[{ id: 8, content_workspace_id: "" }, { id: 8, content_workspace_id: "other" }]} onClose={vi.fn()} />);
  fireEvent.click(await screen.findByRole("button", { name: "I have mastered this" }));
  await waitFor(() => expect(api.getPracticeQuestion).toHaveBeenLastCalledWith(8, "other"));
  fireEvent.click(await screen.findByRole("button", { name: "I have mastered this" }));
  await screen.findByText("Practice complete");
  expect(vi.mocked(api.savePracticeReview).mock.calls.map(call => call[2])).toEqual(["", "other"]);
});

it("previews import errors without committing any rows", async () => {
  vi.mocked(api.previewPracticeImport).mockResolvedValue({
    token: null,
    total: 2,
    valid: 1,
    errors: [{ row: 3, message: "Answer is required" }],
    samples: [],
  });
  render(<PracticeImport onClose={vi.fn()} onImported={vi.fn()} initialTarget="bank" />);
  fireEvent.change(screen.getByLabelText(/Choose a question file/), {
    target: { files: [new File(["q,a"], "questions.csv")] },
  });
  expect(await screen.findByText(/Answer is required/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Confirm import" })).toBeDisabled();
  expect(api.commitPracticeImport).not.toHaveBeenCalled();
});

it("requires fresh consent for each partial import and only commits the latest preview", async () => {
  const preview = {
    total: 2,
    valid: 1,
    errors: [{ row: 3, message: "Missing answer" }],
    samples: [],
  };
  vi.mocked(api.previewPracticeImport)
    .mockResolvedValueOnce({ ...preview, token: "a".repeat(32) })
    .mockResolvedValueOnce({ ...preview, token: "b".repeat(32) });
  vi.mocked(api.commitPracticeImport).mockResolvedValueOnce({
    created: 1,
    duplicates: 0,
    skipped_invalid: 1,
  });
  const onImported = vi.fn();
  render(<PracticeImport onClose={vi.fn()} onImported={onImported} initialTarget="bank" />);
  const upload = (name: string) =>
    fireEvent.change(screen.getByLabelText(/Choose a question file/), {
      target: { files: [new File(["q,a"], name)] },
    });
  const confirm = () => screen.getByRole("button", { name: "Confirm import" });
  upload("first.csv");
  const consent = await screen.findByRole("checkbox", { name: /Skip invalid entries/ });
  expect(confirm()).toBeDisabled();
  fireEvent.click(consent);
  expect(confirm()).toBeEnabled();
  upload("second.xlsx");
  const second = await screen.findByRole("checkbox", { name: /Skip invalid entries/ });
  expect(second).not.toBeChecked();
  expect(confirm()).toBeDisabled();
  expect(api.commitPracticeImport).not.toHaveBeenCalled();
  fireEvent.click(second);
  fireEvent.click(confirm());
  await waitFor(() => expect(onImported).toHaveBeenCalledWith(expect.stringContaining("1 as invalid")));
  expect(api.commitPracticeImport).toHaveBeenCalledExactlyOnceWith("b".repeat(32));
});

it("previews exam choices without inventing an answer and clears the preview on target change", async () => {
  vi.mocked(api.previewPracticeImport).mockResolvedValueOnce({
    token: "c".repeat(32),
    total: 1,
    valid: 1,
    exam: true,
    missing_answers: 1,
    errors: [],
    samples: [{
      question: "Which planet?",
      question_type: "single_choice",
      options: { A: "Earth", B: "Venus" },
      correct_answer: "",
      tags: [],
    }],
  });
  render(<PracticeImport onClose={vi.fn()} onImported={vi.fn()} initialTarget="bank" />);
  fireEvent.change(screen.getByLabelText(/Choose a question file/), {
    target: { files: [new File(["1. Which planet?"], "paper.pdf")] },
  });
  expect(await screen.findByText("A. Earth")).toBeInTheDocument();
  expect(screen.getByText(/without an answer key/)).toBeInTheDocument();
  expect(screen.getByText(/Correct answer · —/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Confirm import" })).toBeEnabled();
  fireEvent.change(screen.getByRole("combobox"), { target: { value: "mistakes" } });
  expect(screen.queryByText("Which planet?")).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Confirm import" })).not.toBeInTheDocument();
});

it("keeps a successful preview available when import saving fails", async () => {
  vi.mocked(api.previewPracticeImport).mockResolvedValue({
    token: "a".repeat(32),
    total: 1,
    valid: 1,
    errors: [],
    samples: [],
  });
  vi.mocked(api.commitPracticeImport)
    .mockRejectedValueOnce(new Error("Save unavailable"))
    .mockResolvedValueOnce({ created: 1, duplicates: 0 });
  const onImported = vi.fn();
  render(<PracticeImport onClose={vi.fn()} onImported={onImported} initialTarget="mistakes" />);
  fireEvent.change(screen.getByLabelText(/Choose a question file/), {
    target: { files: [new File(["q,a"], "questions.csv")] },
  });
  fireEvent.click(await screen.findByRole("button", { name: "Confirm import" }));
  await screen.findByText("Save unavailable");
  expect(onImported).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Confirm import" }));
  await waitFor(() => expect(onImported).toHaveBeenCalledOnce());
  expect(api.previewPracticeImport).toHaveBeenCalledWith(expect.any(File), "mistakes");
});

it("offers a fresh batch of due originals and writes back in the source workspace", async () => {
  const question = await api.getPracticeQuestion(8);
  const card = {
    ...question,
    content_workspace_id: "source-a",
    entry: { ...question.entry, mastery_path_id: "path-a" },
  };
  vi.mocked(api.getMasteryPracticeQueue)
    .mockResolvedValueOnce([{ ...card, entry: { ...card.entry, id: 7 } }])
    .mockResolvedValueOnce([card])
    .mockResolvedValueOnce([]);
  render(<MasteryQuestionReview pathId="path-a" />);
  const label = "Review due questions from this path";
  fireEvent.click(await screen.findByRole("button", { name: label }));
  await screen.findByText("Which ocean?");
  expect(api.getMasteryPracticeQueue).toHaveBeenNthCalledWith(1, "path-a", 1);
  expect(api.getMasteryPracticeQueue).toHaveBeenNthCalledWith(2, "path-a", 20);
  expect(api.getPracticeQuestion).toHaveBeenLastCalledWith(8, "source-a");
  fireEvent.click(screen.getByRole("radio", { name: "B Atlantic" }));
  fireEvent.click(screen.getByRole("button", { name: "Check and reveal answer" }));
  fireEvent.click(await screen.findByRole("button", { name: "Mastered · Next question" }));
  await screen.findByText("Practice complete");
  expect(api.savePracticeReview).toHaveBeenCalledTimes(1);
  expect(api.savePracticeReview).toHaveBeenCalledWith(
    8,
    expect.objectContaining({ answer: "B", version: 2, rating: "good" }),
    "source-a",
  );
  fireEvent.click(screen.getByRole("button", { name: "Close" }));
  await waitFor(() => expect(api.getMasteryPracticeQueue).toHaveBeenCalledTimes(3));
  expect(screen.queryByText(label)).not.toBeInTheDocument();
});

it("leaves normal review alone when a path has no due cards or the queue is unavailable", async () => {
  vi.mocked(api.getMasteryPracticeQueue)
    .mockResolvedValueOnce([])
    .mockRejectedValueOnce(new Error("offline"));
  const { container, rerender } = render(<MasteryQuestionReview pathId="empty" />);
  await act(async () => {});
  expect(container).toBeEmptyDOMElement();
  rerender(<MasteryQuestionReview key="other" pathId="other" />);
  await act(async () => {});
  expect(container).toBeEmptyDOMElement();
  expect(api.getPracticeQuestion).not.toHaveBeenCalled();
});

it.each([
  { picks: ["C", "A"], correct: true },
  { picks: ["A", "C"], correct: true },
  { picks: ["A"], correct: false },
  { picks: ["A", "B", "C"], correct: false },
])(
  "renders a saved multiple-select question with checkboxes and exact-set grading ($picks)",
  async ({ picks, correct }) => {
    // Notes-to-Practice path: a multiple_select entry saved from Notes must
    // stay multi-select in Practice (checkboxes, not radios) and grade by
    // exact set, so C,A and A,C pass while A and A,B,C fail.
    vi.mocked(api.getPracticeQuestion).mockResolvedValue({
      entry: {
        id: 8,
        session_id: "lesson",
        session_title: "Lesson",
        turn_id: "",
        question_id: "q1",
        difficulty: "",
        user_answer: "",
        source: "deep_question",
        material_id: "",
        material_title: "",
        section_id: "",
        section_title: "",
        score_trend: "new",
        is_correct: false,
        resolved: false,
        bookmarked: false,
        followup_session_id: "",
        created_at: 100,
        updated_at: 100,
        question: "Which are prime?",
        options: { A: "2", B: "4", C: "5", D: "9" },
        correct_answer: "A,C",
        explanation: "2 and 5 are prime.",
        question_type: "multiple_select",
      },
      state: { version: 2, review_count: 1, is_mistake: true, due_at: 100 },
    });
    vi.mocked(api.checkPracticeAnswer).mockImplementation(async (_id, answer) => ({
      correct:
        [...String(answer).split(",")].sort().join(",") === "A,C",
    }));
    render(<PracticeSession ids={[8]} onClose={vi.fn()} />);
    await screen.findByText("Which are prime?");
    expect(screen.getAllByRole("checkbox")).toHaveLength(4);
    expect(screen.queryByRole("radio")).not.toBeInTheDocument();
    for (const pick of picks) {
      fireEvent.click(
        screen.getByRole("checkbox", {
          name: new RegExp(`^${pick} `),
        }),
      );
    }
    fireEvent.click(screen.getByRole("button", { name: "Check and reveal answer" }));
    expect(
      await screen.findByText(correct ? "Correct" : "Needs another try"),
    ).toBeInTheDocument();
  },
);

it.each([false, true])("offers optional feedback without recording a rating (offline %s)", async offline => {
  vi.mocked(api.getPracticeQuestion).mockResolvedValue({
    ...practiceQuestion,
    entry: {
      ...practiceQuestion.entry,
      question: "Explain the gradient",
      question_type: "short_answer",
      source: "mastery_path",
      assessment_type: "quiz",
      mastery_path_id: "course",
      correct_answer: "Protons move outward",
      options: {},
    },
  })
  vi.mocked(api.checkPracticeAnswer).mockResolvedValue({ correct: null })
  if (offline) vi.mocked(api.getPracticeFeedback).mockRejectedValue(new Error("private"))
  else vi.mocked(api.getPracticeFeedback).mockResolvedValue({
    result: "partial", feedback: "Good start", missing: "Give the direction",
  })
  render(<PracticeSession questions={[{id:8,content_workspace_id:"source"}]} onClose={vi.fn()} />)
  fireEvent.change(await screen.findByRole("textbox"), {target:{value:"Protons move"}})
  fireEvent.click(screen.getByRole("button",{name:"Check and reveal answer"}))
  const ask = await screen.findByRole("button",{name:"Ask for feedback"})
  expect(api.getPracticeFeedback).not.toHaveBeenCalled()
  fireEvent.click(ask)
  if (offline) {
    await screen.findByText(/Feedback unavailable/)
    expect(screen.queryByText("private")).toBeNull()
  } else {
    await screen.findByText("Good start")
    await screen.findByText("Give the direction")
    await screen.findByText("Partially correct")
  }
  expect(api.getPracticeFeedback).toHaveBeenCalledTimes(1)
  expect(api.getPracticeFeedback).toHaveBeenCalledWith(8,2,"Protons move","source",expect.any(AbortSignal))
  expect(api.savePracticeReview).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole("button",{name:/^Hard /}))
  await waitFor(()=> expect(api.savePracticeReview).toHaveBeenCalledTimes(1))
  expect(api.savePracticeReview).toHaveBeenCalledWith(8,expect.objectContaining({rating:"hard",answer:"Protons move"}),"source")
})

it("binds restoration of exported grades to an explicit import preview", async () => {
  vi.mocked(api.previewPracticeImport).mockResolvedValue({
    token: "backup", total: 1, valid: 1, errors: [], samples: [],
  });
  render(<PracticeImport onClose={vi.fn()} onImported={vi.fn()} initialTarget="bank" />);
  const target = screen.getByRole("combobox");
  expect(target).toHaveValue("bank");
  fireEvent.change(target, { target: { value: "restore" } });
  fireEvent.change(screen.getByLabelText(/Choose a question file/), {
    target: { files: [new File(["[]"], "backup.json")] },
  });
  await waitFor(() => expect(api.previewPracticeImport).toHaveBeenCalledWith(expect.any(File), "restore"));
  fireEvent.change(target, { target: { value: "bank" } });
  expect(screen.queryByText("backup.json")).not.toBeInTheDocument();
});
