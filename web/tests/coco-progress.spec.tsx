import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { LessonProgress, ProgressReport } from "@/components/coco/progress/api";
import { cheer, daysAgo, nextStep, percent, weekday } from "@/components/coco/progress/format";
import { ProgressView } from "@/components/coco/progress/ProgressView";

const lesson = (overrides: Partial<LessonProgress> = {}): LessonProgress => ({
  workspace_id: "rw_q11",
  title: "Q11平均数II",
  videos_total: 2,
  videos_watched: 1,
  episodes: [
    { material_id: "m1", title: "第1集", watched_fraction: 1, status: "watched", questions_asked: 0 },
    { material_id: "m2", title: "第2集", watched_fraction: 0.4, status: "started", questions_asked: 3 },
  ],
  questions_asked: 3,
  practice: {
    total: 5,
    attempted: 2,
    mastered: 1,
    needs_practice: 1,
    mistakes: [
      {
        entry_id: 7,
        question: "错题题干",
        correct_answer: "17",
        last_answer: "15",
        last_work: "3×5=15",
        wrong_times: 2,
        mastered_now: false,
        last_at: 1_796_000_000,
      },
    ],
  },
  last_activity_at: null,
  recent_questions: [{ text: "为什么乘人数？", at: 1_796_000_000, episode: "第2集" }],
  ...overrides,
});

const report = (overrides: Partial<ProgressReport> = {}): ProgressReport => ({
  generated_at: 0,
  timezone: "Asia/Shanghai",
  streak_days: 3,
  studied_today: true,
  last_studied_at: null,
  recent_days: [
    { date: "2026-11-30", studied: true },
    { date: "2026-12-01", studied: false },
  ],
  lessons: [lesson()],
  other_practice: { total: 0, attempted: 0, mastered: 0, needs_practice: 0 },
  ...overrides,
});

describe("progress wording", () => {
  it("clamps percentages", () => {
    expect([percent(0.444), percent(1.2), percent(-1)]).toEqual([44, 100, 0]);
  });

  it("says how long ago in calendar days", () => {
    const now = new Date(2026, 11, 2, 8).getTime();
    const at = (day: number, hour: number) => new Date(2026, 11, day, hour).getTime() / 1000;
    expect(daysAgo(at(2, 1), now)).toBe("今天");
    expect(daysAgo(at(1, 23), now)).toBe("昨天");
    expect(daysAgo(new Date(2026, 10, 28, 12).getTime() / 1000, now)).toBe("4 天前");
    expect(daysAgo(null, now)).toBeNull();
  });

  it("names weekdays", () => {
    expect(weekday("2026-12-02")).toBe("三");
  });

  it("cheers by streak", () => {
    expect(cheer({ studied_today: true, streak_days: 3, last_studied_at: 1 })).toContain("连续学习 3 天");
    expect(cheer({ studied_today: true, streak_days: 1, last_studied_at: 1 })).toBe("今天已经学习啦，真棒！");
    expect(cheer({ studied_today: false, streak_days: 2, last_studied_at: 1 })).toContain("今天也来学一点");
    expect(cheer({ studied_today: false, streak_days: 0, last_studied_at: null })).toBe("从第一集开始吧！");
  });

  it("points to the next thing to do", () => {
    expect(nextStep(lesson())).toBe("接着看「第2集」");
    const watched = lesson().episodes.map((e) => ({ ...e, status: "watched" as const }));
    expect(nextStep(lesson({ episodes: watched }))).toContain("还有 3 题");
    const practised = { total: 5, attempted: 5, mastered: 4, needs_practice: 1 };
    expect(nextStep(lesson({ episodes: watched, practice: practised }))).toBe("还有 1 道题要再练一次");
    expect(nextStep(lesson({ episodes: watched, practice: { ...practised, needs_practice: 0 } }))).toBe(
      "这一讲全部完成啦！",
    );
  });
});

describe("ProgressView", () => {
  it("shows the learner her lessons without answers or questions", () => {
    render(<ProgressView report={report()} />);
    expect(screen.getByText("Q11平均数II")).toBeTruthy();
    expect(screen.getByText("1/2 集")).toBeTruthy();
    expect(screen.getByText("1/5 题")).toBeTruthy();
    expect(screen.getByLabelText("第2集 看了 40%")).toBeTruthy();
    expect(screen.queryByText(/错过的题/)).toBeNull();
    expect(screen.queryByText("为什么乘人数？")).toBeNull();
  });

  it("shows the parent wrong answers and questions asked", () => {
    render(<ProgressView report={report()} detail />);
    expect(screen.getByText("错过的题（1）")).toBeTruthy();
    expect(screen.getByText("错题题干")).toBeTruthy();
    expect(screen.getByText("3×5=15")).toBeTruthy();
    expect(screen.getByText("为什么乘人数？")).toBeTruthy();
  });

  it("says so when no lesson is assigned", () => {
    render(<ProgressView report={report({ lessons: [] })} />);
    expect(screen.getByText("还没有分配课程。")).toBeTruthy();
  });
});
