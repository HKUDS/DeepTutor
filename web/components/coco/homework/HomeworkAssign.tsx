"use client";

import { useState } from "react";

import { CARD, MUTED } from "../points/PointsSummary";
import { useLoad } from "../useLoad";
import {
  MODE_LABELS,
  assignHomework,
  fetchHomework,
  removeHomework,
  type Homework,
  type HomeworkMode,
  type ParentHomework,
} from "./api";

const BUTTON =
  "rounded-lg border border-[var(--border)] px-3 py-1.5 text-sm font-medium hover:bg-[var(--muted)] disabled:opacity-40";
const FIELD =
  "h-8 rounded-lg border border-[var(--border)] bg-[var(--background)] px-2 text-sm";
const LIMITS = [5, 10, 20, 0] as const;

function message(error: unknown): string {
  return error instanceof Error && error.message
    ? error.message
    : "出错了，请再试一次。";
}

function statusOf(item: Homework): string {
  if (item.remaining.length === 0)
    return `已完成 ${item.total} 题，对 ${item.right} 题`;
  return `${item.mode_label} · 已做 ${item.done} / ${item.total} · 截止 ${item.due.slice(5)}`;
}

function AssignForm({
  data,
  busy,
  onAssign,
}: {
  data: ParentHomework;
  busy: boolean;
  onAssign: (
    tag: string,
    mode: HomeworkMode,
    limit: number,
    due: string,
  ) => void;
}) {
  const [tag, setTag] = useState(data.lessons[0]?.tag ?? "");
  const [mode, setMode] = useState<HomeworkMode>("all");
  const [limit, setLimit] = useState<number>(10);
  const [due, setDue] = useState(data.today);
  const lesson = data.lessons.find((item) => item.tag === tag);
  if (!data.lessons.length) {
    return <p className={`mt-3 text-sm ${MUTED}`}>她的题库里还没有题。</p>;
  }
  return (
    <div className="mt-3 space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <select
          aria-label="选一讲"
          value={tag}
          onChange={(event) => setTag(event.target.value)}
          className={`${FIELD} max-w-full`}
        >
          {data.lessons.map((item) => (
            <option key={item.tag} value={item.tag}>
              {`${item.tag}（${item.total} 题）`}
            </option>
          ))}
        </select>
        <select
          aria-label="范围"
          value={mode}
          onChange={(event) => setMode(event.target.value as HomeworkMode)}
          className={FIELD}
        >
          {(Object.keys(MODE_LABELS) as HomeworkMode[]).map((value) => (
            <option key={value} value={value}>
              {MODE_LABELS[value]}
            </option>
          ))}
        </select>
        <select
          aria-label="题量"
          value={limit}
          onChange={(event) => setLimit(Number(event.target.value))}
          className={FIELD}
        >
          {LIMITS.map((value) => (
            <option key={value} value={value}>
              {value ? `最多 ${value} 题` : "全部"}
            </option>
          ))}
        </select>
        <label className={`text-[12px] ${MUTED}`}>
          截止
          <input
            type="date"
            aria-label="截止日期"
            value={due}
            min={data.today}
            onChange={(event) => setDue(event.target.value)}
            className={`${FIELD} ml-1`}
          />
        </label>
        <button
          type="button"
          disabled={busy || !tag}
          onClick={() => onAssign(tag, mode, limit, due)}
          className={`${BUTTON} border-[var(--primary)]`}
        >
          布置
        </button>
      </div>
      {lesson && (
        <p className={`text-[12px] ${MUTED}`}>
          {`这一讲 ${lesson.total} 题：她没做过 ${lesson.unanswered} 题，做错过 ${lesson.wrong} 题。`}
        </p>
      )}
    </div>
  );
}

/** 布置练习: pick a lesson for her; she sees it at the top of her 练习 page. */
export function HomeworkAssign({ userId }: { userId: string }) {
  const data = useLoad(() => fetchHomework(userId), userId);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  async function act(work: () => Promise<string>) {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      setNotice(await work());
      data.reload();
    } catch (failure) {
      setError(message(failure));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className={`${CARD} mt-6`}>
      <h3 className="text-sm font-semibold">布置练习</h3>
      <p className={`mt-1 text-[12px] ${MUTED}`}>
        选一讲布置给她，她打开「练习」页最上面就能看到，只做这一讲的题。
      </p>
      {data.state === "loading" && (
        <p className={`mt-3 text-sm ${MUTED}`}>正在加载…</p>
      )}
      {data.state === "error" && (
        <p className="mt-3 text-sm text-red-600">加载失败。</p>
      )}
      {data.state === "ready" && (
        <>
          <AssignForm
            data={data.value}
            busy={busy}
            onAssign={(tag, mode, limit, due) =>
              void act(async () => {
                const created = await assignHomework(userId, {
                  tag,
                  mode,
                  limit,
                  due,
                });
                return `已布置「${created.tag}」${created.total} 题。`;
              })
            }
          />
          {data.value.homework.length > 0 && (
            <ul className="mt-3 divide-y divide-[var(--border)]">
              {data.value.homework.map((item) => (
                <li
                  key={item.homework_id}
                  className="flex items-center justify-between gap-3 py-2"
                >
                  <div className="min-w-0">
                    <p className="truncate text-sm font-medium">{item.tag}</p>
                    <p
                      className={`text-[12px] ${item.overdue ? "text-amber-700" : MUTED}`}
                    >
                      {statusOf(item)}
                      {item.overdue ? "（过期未完成）" : ""}
                    </p>
                  </div>
                  <button
                    type="button"
                    disabled={busy}
                    aria-label={`撤销 ${item.tag}`}
                    onClick={() =>
                      void act(async () => {
                        await removeHomework(userId, item.homework_id);
                        return `已撤销「${item.tag}」。`;
                      })
                    }
                    className={BUTTON}
                  >
                    {item.remaining.length ? "撤销" : "移除"}
                  </button>
                </li>
              ))}
            </ul>
          )}
        </>
      )}
      {notice && <p className="mt-2 text-sm text-emerald-700">{notice}</p>}
      {error && <p className="mt-2 text-sm text-red-600">{error}</p>}
    </section>
  );
}
