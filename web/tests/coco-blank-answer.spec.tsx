import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { blankCount, blanksFilled, joinBlanks, splitBlanks } from "@/components/coco/practice/blanks";
import { PracticeSession } from "@/components/learning/practice/PracticeSession";
import { initI18n } from "@/i18n/init";
import * as api from "@/lib/practice-api";

const auth = vi.hoisted(() => ({ learningPolicy: null as object | null }));

vi.mock("next/dynamic", () => ({
  default:
    () =>
    ({ content }: { content: string }) => <div>{content}</div>,
}));
vi.mock("@/hooks/useAuthStatus", () => ({
  useAuthStatus: () => ({ learningPolicy: auth.learningPolicy }),
}));
vi.mock("@/lib/practice-api", async (importOriginal) => ({
  ...(await importOriginal<typeof api>()),
  getPracticeQuestion: vi.fn(),
  checkPracticeAnswer: vi.fn(),
  savePracticeReview: vi.fn(),
}));
initI18n("en");

describe("blanks", () => {
  it("counts blanks the way the backend splits the reference", () => {
    expect(blankCount("36")).toBe(1);
    expect(blankCount("男生12人；女生30人")).toBe(2);
    expect(blankCount("（1）甲 5 千米/时\n（2）乙 3 千米/时")).toBe(2);
    expect(blankCount("2.5")).toBe(1);
    expect(blankCount("")).toBe(1);
  });

  it("keeps each box separate when joined", () => {
    expect(joinBlanks(["12", "30"])).toBe("12；30");
    expect(joinBlanks(["1;2", "3\n4"])).toBe("1 2；3 4");
    expect(splitBlanks("12；", 2)).toEqual(["12", ""]);
    expect(splitBlanks("", 2)).toEqual(["", ""]);
  });

  it("needs every blank filled", () => {
    expect(blanksFilled("12；30", 2)).toBe(true);
    expect(blanksFilled("12；  ", 2)).toBe(false);
    expect(blanksFilled("12", 2)).toBe(false);
  });
});

function question(correctAnswer: string, questionType = "fill_blank") {
  return {
    entry: {
      id: 9,
      session_id: "",
      session_title: "",
      turn_id: "",
      question_id: "q9",
      difficulty: "",
      user_answer: "",
      source: "import",
      material_id: "",
      material_title: "",
      section_id: "",
      section_title: "",
      score_trend: "new",
      is_correct: false,
      resolved: false,
      bookmarked: false,
      followup_session_id: "",
      created_at: 1,
      updated_at: 1,
      question: "男生、女生各几人？",
      options: {},
      correct_answer: correctAnswer,
      explanation: "解析",
      question_type: questionType,
    },
    state: { version: 0, review_count: 0, is_mistake: false, due_at: 0 },
  } as unknown as Awaited<ReturnType<typeof api.getPracticeQuestion>>;
}

describe("fill-in-the-blank practice", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    auth.learningPolicy = { allowedSurfaces: ["chat"] };
    vi.mocked(api.getPracticeQuestion).mockResolvedValue(question("男生12人；女生30人"));
    vi.mocked(api.checkPracticeAnswer).mockResolvedValue({ correct: false });
    vi.mocked(api.savePracticeReview).mockResolvedValue({
      due_at: 1,
      is_mistake: true,
      correct: false,
      rating: "again",
    });
  });

  it("asks for each blank's result and keeps the working separate", async () => {
    render(<PracticeSession ids={[9]} onClose={vi.fn()} />);
    await screen.findByText("男生、女生各几人？");
    const check = screen.getByRole("button", { name: "Check and reveal answer" });
    fireEvent.change(screen.getByLabelText("第 1 空"), { target: { value: "12" } });
    expect(check).toBeDisabled(); // the second blank is still empty
    fireEvent.change(screen.getByLabelText("第 2 空"), { target: { value: "29" } });
    fireEvent.change(screen.getByLabelText("解题过程（可以不写）"), {
      target: { value: "36÷3=12" },
    });
    fireEvent.click(check);
    await waitFor(() => expect(api.checkPracticeAnswer).toHaveBeenCalledWith(9, "12；29", undefined));
    fireEvent.click(await screen.findByRole("button", { name: "Practice again" }));
    await waitFor(() => expect(api.savePracticeReview).toHaveBeenCalled());
    expect(vi.mocked(api.savePracticeReview).mock.calls[0][1]).toMatchObject({
      rating: "again",
      answer: "12；29",
      work: "36÷3=12",
    });
  });

  it("does not offer 'I have mastered this' to a learner", async () => {
    render(<PracticeSession ids={[9]} onClose={vi.fn()} />);
    await screen.findByText("男生、女生各几人？");
    expect(screen.queryByRole("button", { name: "I have mastered this" })).toBeNull();
  });

  it("still offers it to the parent", async () => {
    auth.learningPolicy = null;
    render(<PracticeSession ids={[9]} onClose={vi.fn()} />);
    await screen.findByText("男生、女生各几人？");
    expect(screen.getByRole("button", { name: "I have mastered this" })).toBeTruthy();
  });

  it("keeps the single answer box for other questions", async () => {
    vi.mocked(api.getPracticeQuestion).mockResolvedValue(question("略", "short_answer"));
    render(<PracticeSession ids={[9]} onClose={vi.fn()} />);
    await screen.findByText("男生、女生各几人？");
    expect(screen.queryByLabelText("答案")).toBeNull();
    expect(screen.getByLabelText("Your answer")).toBeTruthy();
  });
});
