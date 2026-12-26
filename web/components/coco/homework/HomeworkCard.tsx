"use client";

import { useState } from "react";

import { useLoad } from "../useLoad";
import {
  MODE_LABELS,
  fetchMyHomework,
  fetchMyLessons,
  lessonQuestions,
  type Homework,
  type HomeworkMode,
  type Lesson,
} from "./api";

const CARD = "rounded-2xl border border-border bg-card";
const PRIMARY =
  "inline-flex h-9 shrink-0 items-center justify-center rounded-xl bg-primary px-4 text-sm font-medium text-primary-foreground transition hover:opacity-90 disabled:opacity-40";
const COUNTS = [10, 20, 0] as const;

function HomeworkRow({
  item,
  onStart,
}: {
  item: Homework;
  onStart: (ids: number[]) => void;
}) {
  const finished = item.remaining.length === 0;
  return (
    <li className="flex items-center justify-between gap-4 py-3">
      <div className="min-w-0">
        <p className="truncate text-sm font-medium">{item.tag}</p>
        <p className="mt-0.5 text-xs text-muted-foreground">
          {finished
            ? `完成了 ${item.total} 题，对 ${item.right} 题`
            : `${item.mode_label} · 已做 ${item.done} / ${item.total}`}
          {item.overdue && (
            <span className="ml-2 rounded-full bg-amber-500/15 px-1.5 text-amber-700 dark:text-amber-300">
              {`过期了（${item.due.slice(5)}）`}
            </span>
          )}
        </p>
      </div>
      {finished ? (
        <span className="text-sm text-emerald-600">✓ 完成</span>
      ) : (
        <button
          type="button"
          onClick={() => onStart(item.remaining)}
          className={PRIMARY}
        >
          {item.done ? "继续" : "开始"}
        </button>
      )}
    </li>
  );
}

function LessonPractice({
  lessons,
  onStart,
}: {
  lessons: Lesson[];
  onStart: (ids: number[]) => void;
}) {
  const [tag, setTag] = useState(lessons[0]?.tag ?? "");
  const [mode, setMode] = useState<HomeworkMode>("new");
  const [count, setCount] = useState<number>(10);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const lesson = lessons.find((item) => item.tag === tag);

  async function start() {
    setBusy(true);
    setMessage("");
    try {
      const ids = await lessonQuestions(tag, mode, count);
      if (ids.length) onStart(ids);
      else
        setMessage(`「${tag}」里没有${MODE_LABELS[mode]}题，换一个范围试试。`);
    } catch (error) {
      setMessage(
        error instanceof Error ? error.message : "出错了，请再试一次。",
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <label className="sr-only" htmlFor="coco-lesson">
          选一讲
        </label>
        <select
          id="coco-lesson"
          value={tag}
          onChange={(event) => setTag(event.target.value)}
          className="h-9 min-w-0 max-w-full rounded-lg border border-border bg-background px-2"
        >
          {lessons.map((item) => (
            <option key={item.tag} value={item.tag}>
              {`${item.tag}（${item.total} 题）`}
            </option>
          ))}
        </select>
        {(Object.keys(MODE_LABELS) as HomeworkMode[]).map((value) => (
          <button
            key={value}
            type="button"
            aria-pressed={mode === value}
            onClick={() => setMode(value)}
            className={`h-8 rounded-full border px-3 text-xs ${
              mode === value
                ? "border-primary bg-primary text-primary-foreground"
                : "border-border"
            }`}
          >
            {MODE_LABELS[value]}
          </button>
        ))}
        <label className="sr-only" htmlFor="coco-count">
          题量
        </label>
        <select
          id="coco-count"
          value={count}
          onChange={(event) => setCount(Number(event.target.value))}
          className="h-9 rounded-lg border border-border bg-background px-2"
        >
          {COUNTS.map((value) => (
            <option key={value} value={value}>
              {value ? `${value} 题` : "全部"}
            </option>
          ))}
        </select>
        <button
          type="button"
          disabled={busy || !tag}
          onClick={() => void start()}
          className={PRIMARY}
        >
          开始练习
        </button>
      </div>
      {lesson && (
        <p className="text-xs text-muted-foreground">
          {`这一讲 ${lesson.total} 题：没做过 ${lesson.unanswered} 题，做错过 ${lesson.wrong} 题。`}
        </p>
      )}
      {message && <p className="text-xs text-amber-700">{message}</p>}
    </div>
  );
}

/**
 * Top of her 练习 page: what the parent assigned, then 「按讲练习」 to pick
 * one lesson herself. Starting either hands the question ids to the page's
 * own practice session.
 */
export function HomeworkCard({
  onStart,
  revision = 0,
}: {
  onStart: (ids: number[]) => void;
  revision?: number;
}) {
  const homework = useLoad(fetchMyHomework, `homework:${revision}`);
  const lessons = useLoad(fetchMyLessons, `lessons:${revision}`);
  const items = homework.state === "ready" ? homework.value : [];
  const lessonList = lessons.state === "ready" ? lessons.value : [];
  if (!items.length && !lessonList.length) return null;

  return (
    <section className={CARD} aria-labelledby="coco-homework">
      {items.length > 0 && (
        <div className="border-b border-border px-6 py-4">
          <h2 id="coco-homework" className="text-sm font-semibold">
            今天的作业
          </h2>
          <ul className="divide-y divide-border">
            {items.map((item) => (
              <HomeworkRow
                key={item.homework_id}
                item={item}
                onStart={onStart}
              />
            ))}
          </ul>
        </div>
      )}
      {lessonList.length > 0 && (
        <div className="px-6 py-4">
          <h2
            id={items.length ? undefined : "coco-homework"}
            className="mb-3 text-sm font-semibold"
          >
            按讲练习
          </h2>
          <LessonPractice lessons={lessonList} onStart={onStart} />
        </div>
      )}
    </section>
  );
}
