/** Wording for the CoCo progress page: short, warm lines a grade-4 child can read. */
import type { LessonProgress, ProgressReport } from "./api";

const DAY_MS = 86_400_000;
const WEEKDAYS = ["日", "一", "二", "三", "四", "五", "六"];

export function percent(fraction: number): number {
  return Math.round(Math.min(Math.max(fraction, 0), 1) * 100);
}

function startOfDay(ms: number): number {
  const day = new Date(ms);
  day.setHours(0, 0, 0, 0);
  return day.getTime();
}

/** "今天" / "昨天" / "3 天前" for a unix time in seconds; null when never. */
export function daysAgo(at: number | null, now: number = Date.now()): string | null {
  if (at === null) return null;
  const days = Math.round((startOfDay(now) - startOfDay(at * 1000)) / DAY_MS);
  if (days <= 0) return "今天";
  if (days === 1) return "昨天";
  return `${days} 天前`;
}

/** "12月2日 19:05" for a unix time in seconds. */
export function dateTime(at: number): string {
  const day = new Date(at * 1000);
  const minutes = String(day.getMinutes()).padStart(2, "0");
  return `${day.getMonth() + 1}月${day.getDate()}日 ${day.getHours()}:${minutes}`;
}

/** Weekday character for an ISO date ("2026-12-02" -> "三"). */
export function weekday(isoDate: string): string {
  const [year, month, day] = isoDate.split("-").map(Number);
  return WEEKDAYS[new Date(year, month - 1, day).getDay()];
}

export function cheer(report: Pick<ProgressReport, "studied_today" | "streak_days" | "last_studied_at">): string {
  if (report.studied_today && report.streak_days > 1) {
    return `已经连续学习 ${report.streak_days} 天啦，真棒！`;
  }
  if (report.studied_today) return "今天已经学习啦，真棒！";
  if (report.streak_days > 0) return `已经连续学习 ${report.streak_days} 天，今天也来学一点吧！`;
  if (report.last_studied_at === null) return "从第一集开始吧！";
  return "好久没来啦，今天看一集吧！";
}

/** The single most useful next thing to do in a lesson. */
export function nextStep(lesson: LessonProgress): string {
  const unwatched = lesson.episodes.find((episode) => episode.status !== "watched");
  if (unwatched) {
    return unwatched.status === "started" ? `接着看「${unwatched.title}」` : `去看「${unwatched.title}」`;
  }
  const { total, attempted, needs_practice } = lesson.practice;
  if (attempted < total) return `视频看完啦！去做练习题，还有 ${total - attempted} 题`;
  if (needs_practice > 0) return `还有 ${needs_practice} 道题要再练一次`;
  return "这一讲全部完成啦！";
}
