import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { Homework, Lesson } from "@/components/coco/homework/api";

const api = vi.hoisted(() => ({
  fetchMyHomework: vi.fn(),
  fetchMyLessons: vi.fn(),
  lessonQuestions: vi.fn(),
  fetchHomework: vi.fn(),
  assignHomework: vi.fn(),
  removeHomework: vi.fn(),
}));
vi.mock("@/components/coco/homework/api", async (original) => ({
  ...(await original<object>()),
  ...api,
}));

import { HomeworkAssign } from "@/components/coco/homework/HomeworkAssign";
import { HomeworkCard } from "@/components/coco/homework/HomeworkCard";

const Q12 = "Q12复杂逻辑推理";
const LESSONS: Lesson[] = [
  { tag: Q12, total: 12, unanswered: 8, wrong: 2 },
  { tag: "聊天整理", total: 5, unanswered: 5, wrong: 0 },
];
const OPEN: Homework = {
  homework_id: "hw_1",
  tag: Q12,
  mode: "all",
  mode_label: "全部",
  due: "2026-12-25",
  overdue: false,
  created_at: 1,
  total: 10,
  done: 3,
  right: 2,
  remaining: [4, 5, 6, 7, 8, 9, 10],
  finished_at: null,
};
const DONE: Homework = {
  ...OPEN,
  homework_id: "hw_2",
  tag: "聊天整理",
  total: 5,
  done: 5,
  right: 4,
  remaining: [],
  finished_at: 2,
};

describe("her homework card", () => {
  beforeEach(() => {
    Object.values(api).forEach((mock) => mock.mockReset());
    api.fetchMyHomework.mockResolvedValue([OPEN, DONE]);
    api.fetchMyLessons.mockResolvedValue(LESSONS);
  });

  it("continues the homework with the questions left", async () => {
    const onStart = vi.fn();
    render(<HomeworkCard onStart={onStart} />);
    expect(await screen.findByText("全部 · 已做 3 / 10")).toBeTruthy();
    expect(screen.getByText("完成了 5 题，对 4 题")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "继续" }));
    expect(onStart).toHaveBeenCalledWith([4, 5, 6, 7, 8, 9, 10]);
  });

  it("practises one lesson she picks herself", async () => {
    api.lessonQuestions.mockResolvedValue([11, 12]);
    const onStart = vi.fn();
    render(<HomeworkCard onStart={onStart} />);
    const lesson = await screen.findByLabelText("选一讲");
    fireEvent.change(lesson, { target: { value: "聊天整理" } });
    fireEvent.click(screen.getByRole("button", { name: "做错过的" }));
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "开始练习" }));
    });
    expect(api.lessonQuestions).toHaveBeenCalledWith("聊天整理", "wrong", 10);
    expect(onStart).toHaveBeenCalledWith([11, 12]);
  });

  it("says so when a lesson has nothing to practise", async () => {
    api.lessonQuestions.mockResolvedValue([]);
    const onStart = vi.fn();
    render(<HomeworkCard onStart={onStart} />);
    await screen.findByLabelText("选一讲");
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "开始练习" }));
    });
    expect(onStart).not.toHaveBeenCalled();
    expect(screen.getByText(/没有没做过的题/)).toBeTruthy();
  });

  it("shows nothing for an empty bank", async () => {
    api.fetchMyHomework.mockResolvedValue([]);
    api.fetchMyLessons.mockResolvedValue([]);
    const { container } = render(<HomeworkCard onStart={vi.fn()} />);
    await waitFor(() => expect(api.fetchMyLessons).toHaveBeenCalled());
    expect(container.textContent).toBe("");
  });
});

describe("parent assigns homework", () => {
  beforeEach(() => {
    Object.values(api).forEach((mock) => mock.mockReset());
    api.fetchHomework.mockResolvedValue({
      homework: [OPEN],
      lessons: LESSONS,
      today: "2026-12-25",
    });
  });

  it("assigns a lesson and can take it back", async () => {
    api.assignHomework.mockResolvedValue({ ...OPEN, total: 5 });
    api.removeHomework.mockResolvedValue({ ok: true });
    render(<HomeworkAssign userId="u1" />);
    expect(await screen.findByText(/已做 3 \/ 10 · 截止 12-25/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("范围"), {
      target: { value: "wrong" },
    });
    fireEvent.change(screen.getByLabelText("题量"), { target: { value: "5" } });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "布置" }));
    });
    expect(api.assignHomework).toHaveBeenCalledWith("u1", {
      tag: Q12,
      mode: "wrong",
      limit: 5,
      due: "2026-12-25",
    });
    expect(await screen.findByText(`已布置「${Q12}」5 题。`)).toBeTruthy();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: `撤销 ${Q12}` }));
    });
    expect(api.removeHomework).toHaveBeenCalledWith("u1", "hw_1");
  });

  it("shows the server's reason when assigning fails", async () => {
    api.assignHomework.mockRejectedValue(
      new Error(`「${Q12}」里没有做错过的题`),
    );
    render(<HomeworkAssign userId="u1" />);
    await screen.findByLabelText("选一讲");
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "布置" }));
    });
    expect(screen.getByText(`「${Q12}」里没有做错过的题`)).toBeTruthy();
  });
});
