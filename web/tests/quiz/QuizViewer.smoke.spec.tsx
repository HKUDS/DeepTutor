import { StrictMode } from "react";
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { initI18n } from "@/i18n/init";
import QuizViewer from "@/components/quiz/QuizViewer";
import type { QuizQuestion } from "@/lib/quiz-types";
import type { QuizJudgeHandlers } from "@/lib/quiz-judge";

initI18n("en");

const mocks = vi.hoisted(() => ({
  lookupNotebookEntry: vi.fn(),
  updateNotebookEntry: vi.fn(),
  upsertNotebookEntry: vi.fn(),
  listCategories: vi.fn(),
  addEntryToCategory: vi.fn(),
  createCategory: vi.fn(),
  recordQuizResults: vi.fn(),
  startQuizJudge: vi.fn(),
  readFileAsBase64: vi.fn(),
  openFollowupTab: vi.fn(),
  judgeHandle: { close: vi.fn(), cancel: vi.fn() },
  judgeHandlers: null as QuizJudgeHandlers | null,
}));

vi.mock("@/lib/notebook-api", () => ({
  lookupNotebookEntry: mocks.lookupNotebookEntry,
  updateNotebookEntry: mocks.updateNotebookEntry,
  upsertNotebookEntry: mocks.upsertNotebookEntry,
  listCategories: mocks.listCategories,
  addEntryToCategory: mocks.addEntryToCategory,
  createCategory: mocks.createCategory,
}));

vi.mock("@/lib/session-api", () => ({
  recordQuizResults: mocks.recordQuizResults,
}));

vi.mock("@/lib/quiz-judge", () => ({
  startQuizJudge: mocks.startQuizJudge,
  readFileAsBase64: mocks.readFileAsBase64,
}));

vi.mock("@/context/QuizFollowupContext", () => ({
  useQuizFollowupController: () => ({
    openFollowupTab: mocks.openFollowupTab,
  }),
  useAllFollowupThreads: () => ({}),
}));

// Keep the passthrough text so assertions can target question/option/
// judgment strings without pulling react-markdown + KaTeX into jsdom.
vi.mock("@/components/common/MarkdownRenderer", () => ({
  default: ({ content }: { content: string }) => <>{content}</>,
}));

const choiceQuestion: QuizQuestion = {
  question_id: "q_1",
  question: "What is the capital of France?",
  question_type: "choice",
  options: { A: "Berlin", B: "Paris", C: "Madrid" },
  correct_answer: "B",
  explanation: "Paris is the capital of France.",
  difficulty: "easy",
};

const multipleSelectQuestion: QuizQuestion = {
  question_id: "q_ms",
  question: "Which of these are prime numbers?",
  question_type: "multiple_select",
  options: { A: "2", B: "4", C: "5", D: "9" },
  correct_answer: "A,C",
  explanation: "2 and 5 are prime.",
  difficulty: "easy",
};

const conceptQuestion: QuizQuestion = {
  question_id: "q_2",
  question: "The Earth is perfectly flat.",
  question_type: "concept",
  correct_answer: "false",
  explanation: "The Earth is an oblate spheroid.",
  difficulty: "easy",
};

const shortAnswerQuestion: QuizQuestion = {
  question_id: "q_3",
  question: "Explain photosynthesis briefly.",
  question_type: "short_answer",
  correct_answer: "Plants convert light into chemical energy.",
  explanation: "Chloroplasts capture light energy.",
  difficulty: "medium",
};

function renderViewer(
  questions: QuizQuestion[],
  props: {
    sessionId?: string | null;
    turnId?: string | null;
  } = {},
) {
  return render(
    <StrictMode>
      <QuizViewer
        questions={questions}
        sessionId={props.sessionId ?? null}
        turnId={props.turnId ?? null}
        language="en"
      />
    </StrictMode>,
  );
}

beforeEach(() => {
  mocks.lookupNotebookEntry.mockResolvedValue(null);
  mocks.updateNotebookEntry.mockResolvedValue({});
  mocks.upsertNotebookEntry.mockResolvedValue({
    id: 11,
    bookmarked: false,
    user_answer_images: [],
    quiz_attempt_id: "b20021d5-fc23-4013-9a80-6dc8fde7ad82",
  });
  mocks.listCategories.mockResolvedValue([]);
  mocks.addEntryToCategory.mockResolvedValue(undefined);
  mocks.createCategory.mockResolvedValue({
    id: 1,
    name: "new",
    created_at: 0,
    entry_count: 0,
  });
  mocks.recordQuizResults.mockResolvedValue(undefined);
  mocks.startQuizJudge.mockImplementation(
    (_payload: unknown, handlers: QuizJudgeHandlers) => {
      mocks.judgeHandlers = handlers;
      return mocks.judgeHandle;
    },
  );
});

describe("QuizViewer smoke", () => {
  it("renders nothing for an empty question list", () => {
    const { container } = renderViewer([]);
    expect(container.firstChild).toBeNull();
  });

  it("renders the quiz card with question, options and progress (render smoke)", () => {
    renderViewer([choiceQuestion, conceptQuestion]);
    expect(
      screen.getByText("What is the capital of France?"),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Berlin/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Paris/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Madrid/ })).toBeInTheDocument();
    expect(screen.getByText("0/2")).toBeInTheDocument();
    // First question: no previous page, and nothing selected yet.
    expect(screen.getByRole("button", { name: "Previous" })).toBeDisabled();
    expect(screen.getByRole("button", { name: /Check Answer/ })).toBeDisabled();
  });

  it("labels the question type and difficulty instead of showing raw ids", () => {
    renderViewer([
      {
        ...shortAnswerQuestion,
        question_type: "short_answer",
        difficulty: "hard",
      },
    ]);
    expect(screen.getByText("Short Answer")).toBeInTheDocument();
    expect(screen.getByText("Hard")).toBeInTheDocument();
    expect(screen.queryByText("short_answer")).toBeNull();
    expect(screen.queryByText("hard")).toBeNull();
  });

  it("grades a correct choice answer and shows the explanation (answer → submit → feedback)", async () => {
    const user = userEvent.setup();
    renderViewer([choiceQuestion]);
    await user.click(screen.getByRole("button", { name: /Paris/ }));
    const submit = screen.getByRole("button", { name: /Check Answer/ });
    expect(submit).toBeEnabled();
    await user.click(submit);

    expect(screen.getByText("Correct")).toBeInTheDocument();
    expect(screen.getByText("Explanation")).toBeInTheDocument();
    expect(
      screen.getByText("Paris is the capital of France."),
    ).toBeInTheDocument();
    // Options lock after submission; the action row flips to retry/judge.
    expect(screen.getByRole("button", { name: /Paris/ })).toBeDisabled();
    expect(screen.getByRole("button", { name: /Retry/ })).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /AI Judge/ }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Check Answer/ })).toBeNull();
  });

  it("exposes independent pressed states for multiple-select options", async () => {
    const user = userEvent.setup();
    renderViewer([multipleSelectQuestion]);
    const first = screen.getByRole("button", { name: /2/ });
    const third = screen.getByRole("button", { name: /5/ });

    expect(first).toHaveAttribute("aria-pressed", "false");
    await user.click(first);
    await user.click(third);
    expect(first).toHaveAttribute("aria-pressed", "true");
    await user.click(first);
    expect(first).toHaveAttribute("aria-pressed", "false");
    expect(third).toHaveAttribute("aria-pressed", "true");
  });

  it("grades multiple_select by exact set match (order-free)", async () => {
    const user = userEvent.setup();
    renderViewer([multipleSelectQuestion]);
    expect(screen.getByText("Select all that apply.")).toBeInTheDocument();
    // Pick C then A — order must not matter.
    await user.click(screen.getByRole("button", { name: /5/ }));
    await user.click(screen.getByRole("button", { name: /2/ }));
    await user.click(screen.getByRole("button", { name: /Check Answer/ }));
    expect(screen.getByText("Correct")).toBeInTheDocument();
  });

  it("marks a partial multiple_select answer incorrect", async () => {
    const user = userEvent.setup();
    renderViewer([multipleSelectQuestion]);
    await user.click(screen.getByRole("button", { name: /2/ }));
    await user.click(screen.getByRole("button", { name: /Check Answer/ }));
    expect(screen.getByText("Incorrect")).toBeInTheDocument();
    // Both correct options highlight green after submission.
    expect(screen.getByRole("button", { name: /5/ }).className).toContain(
      "border-green-500",
    );
  });

  it("paints a wrong multiple_select pick red, unlike an unselected option", async () => {
    const user = userEvent.setup();
    renderViewer([multipleSelectQuestion]);
    // A,B,C against correct A,C: B is a wrong pick, D merely unselected.
    await user.click(screen.getByRole("button", { name: /2/ }));
    await user.click(screen.getByRole("button", { name: /4/ }));
    await user.click(screen.getByRole("button", { name: /5/ }));
    await user.click(screen.getByRole("button", { name: /Check Answer/ }));
    expect(screen.getByText("Incorrect")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /4/ }).className).toContain(
      "border-red-400",
    );
    expect(screen.getByRole("button", { name: /9/ }).className).not.toContain(
      "border-red-400",
    );
    expect(screen.getByRole("button", { name: /2/ }).className).toContain(
      "border-green-500",
    );
    expect(screen.getByRole("button", { name: /5/ }).className).toContain(
      "border-green-500",
    );
  });

  it("marks a wrong choice selection as incorrect and highlights both options", async () => {
    const user = userEvent.setup();
    renderViewer([choiceQuestion]);
    await user.click(screen.getByRole("button", { name: /Berlin/ }));
    await user.click(screen.getByRole("button", { name: /Check Answer/ }));

    expect(screen.getByText("Incorrect")).toBeInTheDocument();
    // Correct option turns green, the wrong pick turns red.
    expect(screen.getByRole("button", { name: /Paris/ }).className).toContain(
      "border-green-500",
    );
    expect(screen.getByRole("button", { name: /Berlin/ }).className).toContain(
      "border-red-400",
    );
  });

  it("retry (redo) path clears selection and feedback, then regrades a new answer", async () => {
    const user = userEvent.setup();
    renderViewer([choiceQuestion]);
    await user.click(screen.getByRole("button", { name: /Paris/ }));
    await user.click(screen.getByRole("button", { name: /Check Answer/ }));
    expect(screen.getByText("Correct")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Retry/ }));
    expect(screen.queryByText("Correct")).toBeNull();
    expect(screen.queryByText("Explanation")).toBeNull();
    // Options are interactive again and no selection is carried over.
    const paris = screen.getByRole("button", { name: /Paris/ });
    expect(paris).toBeEnabled();
    expect(paris.className).not.toContain("border-green-500");
    expect(screen.getByRole("button", { name: /Check Answer/ })).toBeDisabled();

    // Redo with a wrong answer and get regraded accordingly.
    await user.click(screen.getByRole("button", { name: /Berlin/ }));
    await user.click(screen.getByRole("button", { name: /Check Answer/ }));
    expect(screen.getByText("Incorrect")).toBeInTheDocument();
  });

  it("grades concept (true/false) questions via the canonical answer", async () => {
    const user = userEvent.setup();
    renderViewer([conceptQuestion]);
    await user.click(screen.getByRole("button", { name: "False" }));
    await user.click(screen.getByRole("button", { name: /Check Answer/ }));
    expect(screen.getByText("Correct")).toBeInTheDocument();
  });

  it("tracks progress and colors completed chips while navigating", async () => {
    const user = userEvent.setup();
    renderViewer([choiceQuestion, conceptQuestion]);

    await user.click(screen.getByRole("button", { name: /Paris/ }));
    await user.click(screen.getByRole("button", { name: /Check Answer/ }));
    expect(screen.getByText("1/2")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Next" }));
    expect(
      screen.getByText("The Earth is perfectly flat."),
    ).toBeInTheDocument();
    // Chip 1 is no longer current and was graded correct → green tint.
    expect(screen.getByRole("button", { name: "1" }).className).toContain(
      "bg-green-100",
    );
    expect(screen.getByRole("button", { name: "Previous" })).toBeEnabled();

    // Chips are also a navigation surface.
    await user.click(screen.getByRole("button", { name: "1" }));
    expect(
      screen.getByText("What is the capital of France?"),
    ).toBeInTheDocument();
  });

  it("persists each submit and records results once every question is answered (mock API)", async () => {
    const user = userEvent.setup();
    renderViewer([choiceQuestion, conceptQuestion], {
      sessionId: "session-1",
      turnId: "turn-1",
    });

    // Turn-scoped notebook lookups hydrate prior answers (#487/#677).
    await waitFor(() => {
      expect(mocks.lookupNotebookEntry).toHaveBeenCalledWith(
        "session-1",
        "q_1",
        "turn-1",
      );
    });

    await user.click(screen.getByRole("button", { name: /Paris/ }));
    await user.click(screen.getByRole("button", { name: /Check Answer/ }));
    await waitFor(() => {
      expect(mocks.upsertNotebookEntry).toHaveBeenCalledWith(
        expect.objectContaining({
          session_id: "session-1",
          turn_id: "turn-1",
          question_id: "q_1",
          user_answer: "B",
          is_correct: true,
        }),
      );
    });

    await user.click(screen.getByRole("button", { name: "Next" }));
    await user.click(screen.getByRole("button", { name: "False" }));
    await user.click(screen.getByRole("button", { name: /Check Answer/ }));

    await waitFor(() => {
      expect(mocks.recordQuizResults).toHaveBeenCalledTimes(1);
    });
    const [sessionId, results, turnId] = mocks.recordQuizResults.mock.calls[0];
    expect(sessionId).toBe("session-1");
    expect(turnId).toBe("turn-1");
    expect(results).toEqual([
      expect.objectContaining({
        question_id: "q_1",
        question_type: "choice",
        user_answer: "B",
        correct_answer: "B",
        is_correct: true,
      }),
      expect.objectContaining({
        question_id: "q_2",
        question_type: "concept",
        user_answer: "false",
        is_correct: true,
      }),
    ]);
  });

  it("stays local-only without a turn id: no notebook or result-report calls", async () => {
    const user = userEvent.setup();
    renderViewer([choiceQuestion], { sessionId: "session-1" });

    await user.click(screen.getByRole("button", { name: /Paris/ }));
    await user.click(screen.getByRole("button", { name: /Check Answer/ }));

    // Let microtasks settle; none of the API writes may fire.
    await waitFor(() => {
      expect(screen.getByText("Correct")).toBeInTheDocument();
    });
    expect(mocks.lookupNotebookEntry).not.toHaveBeenCalled();
    expect(mocks.upsertNotebookEntry).not.toHaveBeenCalled();
    expect(mocks.recordQuizResults).not.toHaveBeenCalled();
  });

  it("streams AI judge feedback into the judgment view (mock API)", async () => {
    const user = userEvent.setup();
    renderViewer([shortAnswerQuestion]);

    const textarea = screen.getByPlaceholderText("Type your answer...");
    await user.type(textarea, "Light becomes sugar.");
    await user.click(screen.getByRole("button", { name: /Check Answer/ }));

    // Free-text question graded against the reference first (label +
    // tab can both render; at least the reference block must show).
    expect(screen.getAllByText("Reference Answer").length).toBeGreaterThan(0);
    expect(
      screen.getByText("Plants convert light into chemical energy."),
    ).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /AI Judge/ }));
    expect(mocks.startQuizJudge).toHaveBeenCalledTimes(1);
    const [payload] = mocks.startQuizJudge.mock.calls[0];
    expect(payload).toEqual(
      expect.objectContaining({
        question: "Explain photosynthesis briefly.",
        question_type: "short_answer",
        user_answer: "Light becomes sugar.",
        language: "en",
      }),
    );

    await waitFor(() => {
      expect(screen.getByText("Judging...")).toBeInTheDocument();
    });
    act(() => {
      mocks.judgeHandlers!.onDone("Plants use light to build glucose.");
    });
    await waitFor(() => {
      expect(
        screen.getByText("Plants use light to build glucose."),
      ).toBeInTheDocument();
    });
    expect(screen.queryByText("Judging...")).toBeNull();
    // The review block flipped to the judgment tab: the reference
    // section content is hidden (only its tab button remains).
    expect(
      screen.queryByText("Plants convert light into chemical energy."),
    ).toBeNull();
  });

  it("grades a photo answer from the judge verdict and stores it (mock API)", async () => {
    const user = userEvent.setup();
    mocks.readFileAsBase64.mockResolvedValue({
      base64: "QUJD",
      mime: "image/jpeg",
      name: "work.jpg",
    });
    URL.createObjectURL = vi.fn(() => "blob:x");
    const { container } = renderViewer([shortAnswerQuestion], {
      sessionId: "session-1",
      turnId: "turn-1",
    });

    const input = container.querySelector(
      'input[type="file"]',
    ) as HTMLInputElement;
    await user.upload(
      input,
      new File(["x"], "work.jpg", { type: "image/jpeg" }),
    );
    await user.click(screen.getByRole("button", { name: /Check Answer/ }));

    // A photo answer is pending, not a mistake, until the judge grades it.
    await waitFor(() => {
      expect(mocks.upsertNotebookEntry).toHaveBeenCalledWith(
        expect.objectContaining({ is_correct: false, result: "ungraded" }),
      );
    });

    await user.click(screen.getByRole("button", { name: /AI Judge/ }));
    const verdict = {
      result: "correct" as const,
      is_correct: true,
      final: true,
      confidence: 0.92,
      steps: [{ label: "Light reaction", ok: true, comment: "" }],
    };
    act(() => {
      mocks.judgeHandlers!.onChunk("Well reasoned.");
      mocks.judgeHandlers!.onVerdict!(verdict);
      mocks.judgeHandlers!.onDone("Well reasoned.");
    });

    await waitFor(() => {
      expect(mocks.updateNotebookEntry).toHaveBeenCalledWith(11, {
        quiz_attempt_id: "b20021d5-fc23-4013-9a80-6dc8fde7ad82",
        ai_judgment: "Well reasoned.",
        ai_verdict: verdict,
        is_correct: true,
        result: "correct",
      });
    });
    expect(screen.getByTestId("quiz-verdict")).toHaveTextContent("Correct");
    expect(screen.getByText("Light reaction")).toBeInTheDocument();
    // Results were reported once, when the quiz was complete. The verdict is
    // stored through the entry PATCH; it must not post another
    // ``[Quiz Performance]`` chat message.
    expect(mocks.recordQuizResults).toHaveBeenCalledTimes(1);
    expect(mocks.recordQuizResults.mock.calls[0][1]).toEqual([
      expect.objectContaining({ is_correct: false, result: "ungraded" }),
    ]);
  });

  it("keeps the stored grade when a re-judge is unsure (mock API)", async () => {
    const user = userEvent.setup();
    renderViewer([shortAnswerQuestion], {
      sessionId: "session-1",
      turnId: "turn-1",
    });
    await user.type(
      screen.getByPlaceholderText("Type your answer..."),
      "Light becomes sugar.",
    );
    await user.click(screen.getByRole("button", { name: /Check Answer/ }));
    await waitFor(() => expect(mocks.upsertNotebookEntry).toHaveBeenCalled());

    const judged = {
      result: "correct" as const,
      is_correct: true,
      final: true,
      confidence: 0.92,
      steps: [],
    };
    await user.click(screen.getByRole("button", { name: /AI Judge/ }));
    act(() => {
      mocks.judgeHandlers!.onVerdict!(judged);
      mocks.judgeHandlers!.onDone("Right.");
    });
    await waitFor(() => {
      expect(mocks.updateNotebookEntry).toHaveBeenLastCalledWith(11, {
        quiz_attempt_id: "b20021d5-fc23-4013-9a80-6dc8fde7ad82",
        ai_judgment: "Right.",
        ai_verdict: judged,
        is_correct: true,
        result: "correct",
      });
    });

    // An unsure verdict is no grade: it must not turn the judged-correct
    // answer back into a mistake.
    const unsure = {
      result: "ungraded" as const,
      is_correct: null,
      final: false,
      confidence: 0.4,
      steps: [],
    };
    await user.click(screen.getByRole("button", { name: /Re-judge/ }));
    act(() => {
      mocks.judgeHandlers!.onVerdict!(unsure);
      mocks.judgeHandlers!.onDone("Hard to tell.");
    });
    await waitFor(() => {
      expect(mocks.updateNotebookEntry).toHaveBeenLastCalledWith(11, {
        quiz_attempt_id: "b20021d5-fc23-4013-9a80-6dc8fde7ad82",
        ai_judgment: "Hard to tell.",
        ai_verdict: unsure,
      });
    });
  });

  it("shows one result badge when exact matching and the judge disagree", async () => {
    const user = userEvent.setup();
    renderViewer([choiceQuestion]);

    await user.click(screen.getByRole("button", { name: /Paris/ }));
    await user.click(screen.getByRole("button", { name: /Check Answer/ }));
    await user.click(screen.getByRole("button", { name: /AI Judge/ }));
    act(() => {
      mocks.judgeHandlers!.onVerdict!({
        result: "incorrect",
        is_correct: false,
        final: true,
        confidence: 0.9,
        steps: [{ label: "Capital", ok: false, comment: "Unclear." }],
      });
      mocks.judgeHandlers!.onDone("Unclear.");
    });

    // Exact matching accepted the answer, so its badge stays authoritative;
    // the verdict keeps its step feedback but no contradicting badge.
    await waitFor(() => {
      expect(screen.getByText("Capital")).toBeInTheDocument();
    });
    expect(screen.getAllByText("Correct")).toHaveLength(1);
    expect(screen.queryByText("Incorrect")).toBeNull();
  });

  it.each(["B) Paris", "B. Paris"])(
    "keeps the objective grade for a wrong choice with key %s",
    async (key) => {
      const user = userEvent.setup();
      renderViewer([{ ...choiceQuestion, correct_answer: key }], {
        sessionId: "session-1",
        turnId: "turn-1",
      });
      await user.click(screen.getByRole("button", { name: /Madrid/ }));
      await user.click(screen.getByRole("button", { name: /Check Answer/ }));
      await user.click(screen.getByRole("button", { name: /AI Judge/ }));
      const verdict = {
        result: "correct" as const,
        is_correct: true,
        final: true,
        confidence: 0.9,
        steps: [],
      };
      act(() => {
        mocks.judgeHandlers!.onVerdict!(verdict);
        mocks.judgeHandlers!.onDone("Right.");
      });
      await waitFor(() => {
        expect(mocks.updateNotebookEntry).toHaveBeenCalledWith(11, {
          quiz_attempt_id: "b20021d5-fc23-4013-9a80-6dc8fde7ad82",
          ai_judgment: "Right.",
          ai_verdict: verdict,
          is_correct: false,
          result: "incorrect",
        });
      });
    },
  );

  it.each(["Capital of France", "B) Madrid"])(
    "lets the judge grade an unresolved choice key %s",
    async (key) => {
      const user = userEvent.setup();
      renderViewer([{ ...choiceQuestion, correct_answer: key }], {
        sessionId: "session-1", turnId: "turn-1",
      });
      await user.click(screen.getByRole("button", { name: key === "B) Madrid" ? /Madrid/ : /Paris/ }));
      await user.click(screen.getByRole("button", { name: /Check Answer/ }));
      expect(screen.getByRole("button", { name: key === "B) Madrid" ? /Madrid/ : /Paris/ }).className).not.toContain("border-red-400");
      expect(screen.getByRole("button", { name: /Paris/ }).className).not.toContain("border-green-500");
      await user.click(screen.getByRole("button", { name: /AI Judge/ }));
      const verdict = { result: "correct" as const, is_correct: true, final: true, confidence: 0.9, steps: [] };
      act(() => {
        mocks.judgeHandlers!.onVerdict!(verdict);
        mocks.judgeHandlers!.onDone("Right.");
      });
      await waitFor(() => expect(mocks.updateNotebookEntry).toHaveBeenCalledWith(11, {
        quiz_attempt_id: "b20021d5-fc23-4013-9a80-6dc8fde7ad82",
        ai_judgment: "Right.", ai_verdict: verdict, is_correct: true, result: "correct",
      }));
    },
  );

  it("highlights the option resolved from answer text rather than its first letter", async () => {
    const user = userEvent.setup();
    renderViewer([{ ...choiceQuestion, correct_answer: "Berlin" }]);
    await user.click(screen.getByRole("button", { name: /Paris/ }));
    await user.click(screen.getByRole("button", { name: /Check Answer/ }));
    expect(screen.getByRole("button", { name: /Berlin/ }).className).toContain("border-green-500");
    expect(screen.getByRole("button", { name: /Paris/ }).className).toContain("border-red-400");
  });

  it("keeps an explicit parenthesized label authoritative against the judge", async () => {
    const user = userEvent.setup();
    renderViewer([{ ...choiceQuestion, correct_answer: "(B) Paris" }], { sessionId: "session-1", turnId: "turn-1" });
    await user.click(screen.getByRole("button", { name: /Madrid/ }));
    await user.click(screen.getByRole("button", { name: /Check Answer/ }));
    await user.click(screen.getByRole("button", { name: /AI Judge/ }));
    const verdict = { result: "correct" as const, is_correct: true, final: true, confidence: 0.9, steps: [] };
    act(() => { mocks.judgeHandlers!.onVerdict!(verdict); mocks.judgeHandlers!.onDone("Right."); });
    await waitFor(() => expect(mocks.updateNotebookEntry).toHaveBeenCalledWith(11, {
      quiz_attempt_id: "b20021d5-fc23-4013-9a80-6dc8fde7ad82",
      ai_judgment: "Right.", ai_verdict: verdict, is_correct: false, result: "incorrect",
    }));
  });

  it("keeps an unresolved choice neutral before a judge verdict", async () => {
    const user = userEvent.setup();
    renderViewer([{ ...choiceQuestion, correct_answer: "Capital of France" }, conceptQuestion], { sessionId: "session-1", turnId: "turn-1" });
    await user.click(screen.getByRole("button", { name: /Paris/ }));
    await user.click(screen.getByRole("button", { name: /Check Answer/ }));
    expect(screen.queryByText("Incorrect")).toBeNull();
    await waitFor(() => expect(mocks.upsertNotebookEntry).toHaveBeenCalledWith(expect.objectContaining({ result: "ungraded" })));
    await user.click(screen.getByRole("button", { name: /Follow-up/ }));
    expect(mocks.openFollowupTab).toHaveBeenLastCalledWith(expect.objectContaining({ isCorrect: null }));
    await user.click(screen.getByRole("button", { name: "Next" }));
    expect(screen.getByRole("button", { name: "1" }).className).not.toContain("bg-red-100");
  });

  it("keeps an unresolved numeric binding neutral until retry or manual review", async () => {
    const user = userEvent.setup();
    renderViewer([{
      ...shortAnswerQuestion,
      question: "Find x and y.",
      question_type: "fill_in_blank",
      correct_answer: "x=3; y=4",
    }], { sessionId: "session-1", turnId: "turn-1" });

    await user.type(screen.getByPlaceholderText("Type your answer..."), "y=3; 4");
    await user.click(screen.getByRole("button", { name: "Check Answer" }));
    expect(screen.getByRole("status")).toHaveTextContent("Not Graded");
    expect(screen.getByRole("status")).toHaveTextContent("Review your answer and retry, or use AI Judge.");
    expect(screen.queryByText("Incorrect")).toBeNull();
    expect(mocks.startQuizJudge).not.toHaveBeenCalled();
    await waitFor(() => {
      expect(mocks.upsertNotebookEntry).toHaveBeenCalledWith(
        expect.objectContaining({ is_correct: false, result: "ungraded" }),
      );
      expect(mocks.recordQuizResults).toHaveBeenCalledWith(
        "session-1",
        [expect.objectContaining({ is_correct: false, result: "ungraded" })],
        "turn-1",
      );
    });

    await user.click(screen.getByRole("button", { name: "AI Judge" }));
    expect(mocks.startQuizJudge).toHaveBeenCalledTimes(1);
    act(() => {
      mocks.judgeHandlers!.onVerdict!({
        result: "incorrect", is_correct: false, final: true, confidence: 0.9, steps: [],
      });
      mocks.judgeHandlers!.onDone("Check the value of y.");
    });
    expect(screen.getByTestId("quiz-verdict")).toHaveTextContent("Incorrect");
    expect(screen.queryByText("Not Graded")).toBeNull();

    await user.click(screen.getByRole("button", { name: "Retry" }));
    expect(screen.getByPlaceholderText("Type your answer...")).toHaveValue("");
    expect(screen.getByRole("button", { name: "Check Answer" })).toBeDisabled();
  });

  it.each([
    ["x=3; y=4", "y=3; x=4"],
    ["Paris", "Berlin"],
  ])("keeps a definite miss on %s as Incorrect", async (key, answer) => {
    const user = userEvent.setup();
    renderViewer([{
      ...shortAnswerQuestion, question_type: "fill_in_blank", correct_answer: key,
    }]);
    await user.type(screen.getByPlaceholderText("Type your answer..."), answer);
    await user.click(screen.getByRole("button", { name: "Check Answer" }));
    expect(screen.getByText("Incorrect")).toBeInTheDocument();
    expect(screen.queryByText("Not Graded")).toBeNull();
    expect(mocks.startQuizJudge).not.toHaveBeenCalled();
  });

  it.each([
    [null, "ungraded", "ungraded", ""],
    [false, "incorrect", "ungraded", "Previous judge feedback."],
    [true, "incorrect", "incorrect", "Previous judge feedback."],
  ] as const)(
    "restores reviewed answers with verdict final=%s without adopting unbound prose",
    async (final, storedResult, expectedResult, expectedProse) => {
      const user = userEvent.setup();
      mocks.lookupNotebookEntry.mockResolvedValue({
        id: 11,
        bookmarked: false,
        user_answer: "x=3; 4",
        result: storedResult,
        ai_judgment: "Previous judge feedback.",
        ai_verdict: final === null ? null : {
          final, result: final ? "incorrect" : "ungraded", is_correct: false,
        },
      });
      renderViewer([{
        ...shortAnswerQuestion, question_type: "fill_in_blank", correct_answer: "x=3; y=4",
      }], { sessionId: "session-1", turnId: "turn-1" });
      await waitFor(() => expect(mocks.recordQuizResults).toHaveBeenCalledWith(
        "session-1",
        [expect.objectContaining({ is_correct: false, result: expectedResult })],
        "turn-1",
      ));
      await user.click(screen.getByRole("button", { name: "Follow-up" }));
      expect(mocks.openFollowupTab).toHaveBeenLastCalledWith(expect.objectContaining({
        isCorrect: final ? false : null,
        aiJudgment: expectedProse,
      }));
      await user.click(screen.getByRole("button", { name: "Retry" }));
      await user.type(screen.getByPlaceholderText("Type your answer..."), "y=3; 4");
      await user.click(screen.getByRole("button", { name: "Check Answer" }));
      await user.click(screen.getByRole("button", { name: "Follow-up" }));
      expect(mocks.openFollowupTab).toHaveBeenLastCalledWith(expect.objectContaining({
        isCorrect: null, aiJudgment: "",
      }));
    },
  );

  it("restores ordinary text and an image without showing the binding hint", async () => {
    mocks.lookupNotebookEntry.mockResolvedValue({
      id: 11, bookmarked: false, user_answer: "Berlin",
      user_answer_images: [{ id: "img", filename: "work.jpg", url: "/work.jpg" }],
      ai_judgment: "Legacy image feedback.",
    });
    renderViewer([{
      ...shortAnswerQuestion, question_type: "fill_in_blank", correct_answer: "Paris",
    }], { sessionId: "session-1", turnId: "turn-1" });
    expect(await screen.findByText("Legacy image feedback.")).toBeInTheDocument();
    expect(screen.queryByText("Review your answer and retry, or use AI Judge.")).toBeNull();
    expect(screen.queryByText("Incorrect")).toBeNull();
    expect(mocks.startQuizJudge).not.toHaveBeenCalled();
  });

  it("replaces the initial binding hint after a text-only manual judgment", async () => {
    const user = userEvent.setup();
    renderViewer([{
      ...shortAnswerQuestion, question_type: "fill_in_blank", correct_answer: "x=3; y=4",
    }], { sessionId: "session-1", turnId: "turn-1" });
    await user.type(screen.getByPlaceholderText("Type your answer..."), "y=3; 4");
    await user.click(screen.getByRole("button", { name: "Check Answer" }));
    expect(screen.getByRole("status")).toHaveTextContent("Not Graded");
    await user.click(screen.getByRole("button", { name: "AI Judge" }));
    act(() => mocks.judgeHandlers!.onError("Connection error."));
    expect(screen.getByText("Connection error.")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Re-judge" }));
    act(() => mocks.judgeHandlers!.onDone("Check the label on 3."));
    expect(screen.getByText("Check the label on 3.")).toBeInTheDocument();
    expect(screen.queryByText("Not Graded")).toBeNull();
    expect(screen.queryByText("Review your answer and retry, or use AI Judge.")).toBeNull();
    await waitFor(() => expect(mocks.updateNotebookEntry).toHaveBeenCalledWith(11, {
      quiz_attempt_id: "b20021d5-fc23-4013-9a80-6dc8fde7ad82",
      ai_judgment: "Check the label on 3.",
      ai_verdict: expect.objectContaining({ final: false, reason: "missing_verdict" }),
    }));
  });

  it("uses the judge verdict for the unresolved choice chip and follow-up", async () => {
    const user = userEvent.setup();
    renderViewer([{ ...choiceQuestion, correct_answer: "Capital of France" }, conceptQuestion]);
    await user.click(screen.getByRole("button", { name: /Paris/ }));
    await user.click(screen.getByRole("button", { name: /Check Answer/ }));
    await user.click(screen.getByRole("button", { name: /AI Judge/ }));
    act(() => {
      mocks.judgeHandlers!.onVerdict!({ result: "correct", is_correct: true, final: true, confidence: 0.9, steps: [] });
      mocks.judgeHandlers!.onDone("Right.");
    });
    expect(screen.getByTestId("quiz-verdict")).toHaveTextContent("Correct");
    await user.click(screen.getByRole("button", { name: /Follow-up/ }));
    expect(mocks.openFollowupTab).toHaveBeenLastCalledWith(expect.objectContaining({ isCorrect: true }));
    await user.click(screen.getByRole("button", { name: "Next" }));
    expect(screen.getByRole("button", { name: "1" }).className).toContain("bg-green-100");
  });

  it("resolves lowercase option keys in the viewer", async () => {
    const user = userEvent.setup();
    renderViewer([{ ...choiceQuestion, options: { a: "Berlin", b: "Paris" }, correct_answer: "B) Paris" }]);
    await user.click(screen.getByRole("button", { name: /Paris/ }));
    await user.click(screen.getByRole("button", { name: /Check Answer/ }));
    expect(screen.getByText("Correct")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Paris/ }).className).toContain("border-green-500");
  });

  it("lets the judge grade a true/false item whose key names no truth value", async () => {
    const user = userEvent.setup();
    renderViewer(
      [{ ...conceptQuestion, correct_answer: "Richtig, weil ..." }],
      {
        sessionId: "session-1",
        turnId: "turn-1",
      },
    );
    await user.click(screen.getByRole("button", { name: "True" }));
    await user.click(screen.getByRole("button", { name: /Check Answer/ }));
    await user.click(screen.getByRole("button", { name: /AI Judge/ }));
    const verdict = {
      result: "correct" as const,
      is_correct: true,
      final: true,
      confidence: 0.9,
      steps: [],
    };
    act(() => {
      mocks.judgeHandlers!.onVerdict!(verdict);
      mocks.judgeHandlers!.onDone("Right.");
    });

    // Exact matching cannot read the key, so it must not overrule the judge.
    await waitFor(() => {
      expect(mocks.updateNotebookEntry).toHaveBeenCalledWith(11, {
        quiz_attempt_id: "b20021d5-fc23-4013-9a80-6dc8fde7ad82",
        ai_judgment: "Right.",
        ai_verdict: verdict,
        is_correct: true,
        result: "correct",
      });
    });
  });

  it("closes in-flight judge handles on unmount", async () => {
    const user = userEvent.setup();
    const { unmount } = renderViewer([shortAnswerQuestion]);

    await user.type(screen.getByPlaceholderText("Type your answer..."), "hi");
    await user.click(screen.getByRole("button", { name: /Check Answer/ }));
    await user.click(screen.getByRole("button", { name: /AI Judge/ }));
    expect(mocks.startQuizJudge).toHaveBeenCalledTimes(1);

    unmount();
    expect(mocks.judgeHandle.close).toHaveBeenCalled();
  });
});
