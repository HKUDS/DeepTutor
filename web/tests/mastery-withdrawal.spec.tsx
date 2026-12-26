import {
  act,
  fireEvent,
  render,
  renderHook,
  screen,
  waitFor,
} from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { MasteryQuestionCard } from "@/components/chat/home/MasteryQuestionCard";
import { useMasteryWithdrawal } from "@/hooks/useMasteryWithdrawal";
import { initI18n } from "@/i18n/init";
import { masteryJson } from "@/lib/learning-api";

vi.mock("@/lib/learning-api", () => ({ masteryJson: vi.fn() }));
initI18n("en");

const card = {
  question: {
    questionId: "q",
    questionType: "short",
    prompt: "Define a function",
    objectiveName: "Python",
    difficulty: "medium",
    attempt: 3,
    options: [],
    allowFreeText: true,
  },
  grade: {
    questionId: "q",
    learnerAnswer: "def",
    correctLabel: "",
    correctBody: "",
    isCorrect: true,
    explanation: "Use def.",
  },
  answered: true,
  submittedAnswer: "def",
  onSubmit: vi.fn(),
  onChallenge: vi.fn(),
};

describe("Mastery answer withdrawal", () => {
  it("warns before losing a pass, allows cancellation and locks the historical card", async () => {
    const confirm = vi.fn(async () => {});
    const action = { withdrawn: false, losesPass: true, confirm };
    const { rerender } = render(
      <MasteryQuestionCard {...card} withdrawal={action} />,
    );
    fireEvent.click(screen.getByText("Withdraw this answer"));
    expect(screen.getByText(/no longer be marked as passed/)).toBeVisible();
    expect(screen.getByText(/Withdraw your answer.*def/)).toBeVisible();
    fireEvent.click(screen.getByText("Cancel"));
    expect(confirm).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText("Withdraw this answer"));
    await act(async () => {
      fireEvent.click(screen.getByText("Confirm withdrawal"));
    });
    expect(confirm).toHaveBeenCalledTimes(1);
    expect(screen.queryByText("Withdrawn")).toBeNull();
    rerender(
      <MasteryQuestionCard {...card} withdrawal={{ withdrawn: true }} />,
    );
    expect(screen.getByText("Withdrawn")).toBeVisible();
    expect(screen.getByText("Use def.")).toBeVisible();
    expect(screen.queryByRole("button")).toBeNull();
    expect(screen.queryByRole("textbox")).toBeNull();
  });

  it("reconciles a lost POST response from the path without resubmitting", async () => {
    const request = vi.mocked(masteryJson);
    const state = {
      path_id: "path",
      path_revision: 1,
      withdrawn: [],
      pending_sync: {},
      candidate: { question_id: "q", attempt_id: "token", loses_pass: false },
    };
    request
      .mockResolvedValueOnce(state)
      .mockRejectedValueOnce(new Error("disconnected"))
      .mockResolvedValueOnce({
        ...state,
        path_revision: 2,
        candidate: null,
        withdrawn: ["q"],
      });
    const { result } = renderHook(() =>
      useMasteryWithdrawal("session", "path", 1, true, false),
    );
    await waitFor(() => expect(result.current("q")?.confirm).toBeDefined());
    expect(result.current("old")).toBeUndefined();
    await act(async () => {
      await result.current("q")?.confirm?.();
    });
    expect(result.current("q")?.withdrawn).toBe(true);
    expect(result.current("q")?.confirm).toBeUndefined();
    expect(
      request.mock.calls.filter(([, init]) => init?.method === "POST"),
    ).toHaveLength(1);
  });
});

it("keeps the committed receipt when focus refresh overlaps withdrawal", async () => {
  const state = {
    path_id: "path",
    path_revision: 1,
    withdrawn: [],
    pending_sync: {},
    candidate: { question_id: "q", attempt_id: "token", loses_pass: true },
    receipts: {
      q: { question_id: "q", is_correct: true, learner_answer: "def" },
    },
  };
  const changed = vi.fn();
  let finish!: (state: unknown) => void;
  const post = new Promise((resolve) => {
    finish = resolve;
  });
  const request = vi.mocked(masteryJson);
  request
    .mockResolvedValueOnce(state)
    .mockReturnValueOnce(post)
    .mockResolvedValueOnce(state);
  const { result } = renderHook(() =>
    useMasteryWithdrawal("session", "path", 1, true, false, changed),
  );
  await waitFor(() => expect(result.current("q")?.confirm).toBeDefined());
  const pending = result.current("q")?.confirm?.();
  await waitFor(() => expect(request).toHaveBeenCalledTimes(2));
  fireEvent.focus(window);
  await waitFor(() => expect(request).toHaveBeenCalledTimes(3));
  await act(async () => {
    finish({ ...state, path_revision: 2, candidate: null, withdrawn: ["q"] });
    await pending;
  });
  expect(result.current("q")?.withdrawn).toBe(true);
  expect(result.current("q")?.receipt?.learnerAnswer).toBe("def");
  expect(changed).toHaveBeenCalledOnce();
});

const original = {
  path_id: "path",
  path_revision: 1,
  withdrawn: [],
  pending_sync: {},
  candidate: { question_id: "q", attempt_id: "token", loses_pass: false },
  receipts: {
    q: { question_id: "q", is_correct: true, learner_answer: "def" },
  },
};

it("refreshes progress after a lost response even if notebook retry fails", async () => {
  vi.mocked(masteryJson)
    .mockResolvedValueOnce(original)
    .mockRejectedValueOnce(new Error("connection lost"))
    .mockResolvedValueOnce({
      ...original,
      path_revision: 2,
      candidate: null,
      withdrawn: ["q"],
      pending_sync: { q: "token" },
    })
    .mockRejectedValueOnce(new Error("sync failed"));
  const changed = vi.fn();
  const { result } = renderHook(() =>
    useMasteryWithdrawal("session", "path", 1, true, false, changed),
  );
  await waitFor(() => expect(result.current("q")?.confirm).toBeDefined());
  await act(async () => {
    await result.current("q")?.confirm?.();
  });
  await waitFor(() => expect(masteryJson).toHaveBeenCalledTimes(4));
  expect(result.current("q")?.pendingSync).toBe(true);
  expect(changed).toHaveBeenCalledOnce();
});

it("keeps a cross-session grade locked and reports a stale withdrawal", async () => {
  vi.mocked(masteryJson)
    .mockResolvedValueOnce(original)
    .mockRejectedValueOnce(new Error("conflict"))
    .mockResolvedValueOnce({
      ...original,
      path_revision: 2,
      candidate: {
        ...original.candidate,
        question_id: "q2",
        attempt_id: "new",
      },
      receipts: {},
    });
  function Question() {
    const action = useMasteryWithdrawal("session", "path", 1, true, false)("q");
    const grade = action?.receipt ?? null;
    return (
      <MasteryQuestionCard
        {...card}
        grade={grade}
        answered={Boolean(grade)}
        withdrawal={action}
      />
    );
  }
  render(<Question />);
  fireEvent.click(await screen.findByText("Withdraw this answer"));
  fireEvent.click(screen.getByText("Confirm withdrawal"));
  expect(await screen.findByRole("alert")).toBeVisible();
  expect(screen.queryByRole("textbox")).toBeNull();
  expect(screen.queryByText("Confirm withdrawal")).toBeNull();
});

it("serializes notebook retries on the same path without blocking later retries on failure", async () => {
  const state = {
    ...original,
    candidate: null,
    withdrawn: ["q", "q2"],
    pending_sync: { q: "token", q2: "token2" },
  };
  let fail!: (reason: Error) => void;
  const first = new Promise((_, reject) => {
    fail = reject;
  });
  const request = vi
    .mocked(masteryJson)
    .mockResolvedValueOnce(state)
    .mockReturnValueOnce(first)
    .mockResolvedValueOnce(state)
    .mockResolvedValueOnce({
      ...state,
      path_revision: 2,
      pending_sync: { q: "token" },
    });
  const { result } = renderHook(() =>
    useMasteryWithdrawal("session", "path", 1, true, false),
  );
  await waitFor(() => expect(result.current("q2")?.pendingSync).toBe(true));
  await vi.dynamicImportSettled();
  expect(request).toHaveBeenCalledTimes(2);
  fireEvent.focus(window);
  await waitFor(() => expect(request).toHaveBeenCalledTimes(3));
  await vi.dynamicImportSettled();
  expect(
    request.mock.calls.filter(([, init]) => init?.method === "POST"),
  ).toHaveLength(1);
  await act(async () => {
    fail(new Error("first retry failed"));
  });
  await waitFor(() => expect(result.current("q2")?.pendingSync).toBe(false));
  expect(result.current("q")?.pendingSync).toBe(true);
  expect(request).toHaveBeenCalledTimes(4);
});
