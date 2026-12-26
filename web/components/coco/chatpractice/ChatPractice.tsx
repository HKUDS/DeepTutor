"use client";

import { useState } from "react";

import { CARD, MUTED } from "../points/PointsSummary";
import { dateTime } from "../progress/format";
import { useLoad } from "../useLoad";
import {
  draftChat,
  fetchChats,
  importChats,
  type ChatList,
  type Conversation,
} from "./api";
import { DraftCard } from "./DraftCard";
import {
  editable,
  importPayload,
  numberChanges,
  type EditableQuestion,
} from "./drafts";

type DraftState =
  | { state: "loading" }
  | { state: "error"; message: string }
  | { state: "done"; rows: EditableQuestion[]; problems: string[] };

const BUTTON =
  "rounded-lg border border-[var(--border)] px-3 py-1.5 text-sm font-medium hover:bg-[var(--muted)] disabled:opacity-40";

function message(error: unknown, fallback: string): string {
  return error instanceof Error && error.message ? error.message : fallback;
}

function DayChips({
  list,
  onPick,
}: {
  list: ChatList;
  onPick: (day: string) => void;
}) {
  return (
    <div className="mt-3 flex flex-wrap gap-1.5">
      {list.days.map(({ date, count }) => (
        <button
          key={date}
          type="button"
          aria-pressed={date === list.day}
          onClick={() => onPick(date)}
          className={`rounded-full border px-2.5 py-0.5 text-[12px] ${
            date === list.day
              ? "border-[var(--primary)] bg-[var(--primary)] text-[var(--primary-foreground)]"
              : "border-[var(--border)]"
          }`}
        >
          {date.slice(5)}（{count}）
        </button>
      ))}
    </div>
  );
}

function ConversationRow({
  chat,
  checked,
  onToggle,
  draft,
}: {
  chat: Conversation;
  checked: boolean;
  onToggle: () => void;
  draft?: DraftState;
}) {
  return (
    <li className="flex items-start gap-2 py-1.5">
      <input
        type="checkbox"
        aria-label={`选择 ${chat.title}`}
        checked={checked}
        onChange={onToggle}
        className="mt-1"
      />
      <div className="min-w-0 flex-1">
        <p className="truncate text-sm font-medium">{chat.title}</p>
        <p className={`text-[12px] ${MUTED}`}>
          {`她发了 ${chat.asked} 条${chat.photos ? ` · ${chat.photos} 张照片` : ""} · ${dateTime(chat.last_at)}`}
          {chat.organized && (
            <span className="ml-2 rounded-full bg-emerald-50 px-1.5 text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-300">
              已整理 {chat.organized.questions} 道（
              {dateTime(chat.organized.at)}）
            </span>
          )}
        </p>
        {draft?.state === "loading" && (
          <p className={`text-[12px] ${MUTED}`}>正在整理…</p>
        )}
        {draft?.state === "error" && (
          <p className="text-[12px] text-red-600">{draft.message}</p>
        )}
        {draft?.state === "done" && draft.rows.length === 0 && (
          <p className={`text-[12px] ${MUTED}`}>这次聊天里没有找到题目。</p>
        )}
      </div>
    </li>
  );
}

/**
 * 聊天整理成练习: pick a day, tick conversations, let the model draft the
 * questions she asked (each with a 同类题), correct them, import them into
 * her question bank.
 */
export function ChatPractice({ userId }: { userId: string }) {
  const [day, setDay] = useState<string | undefined>(undefined);
  const list = useLoad(() => fetchChats(userId, day), `${userId}:${day ?? ""}`);
  const [selected, setSelected] = useState<string[]>([]);
  const [drafts, setDrafts] = useState<Record<string, DraftState>>({});
  const [working, setWorking] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");

  const chats = list.state === "ready" ? list.value.conversations : [];
  const rows = Object.values(drafts).flatMap((d) =>
    d.state === "done" ? d.rows : [],
  );
  const problems = Object.values(drafts).flatMap((d) =>
    d.state === "done" ? d.problems : [],
  );
  const included = rows.filter((row) => row.include).length;

  function pickDay(next: string) {
    setDay(next);
    setSelected([]);
    setDrafts({});
    setNotice("");
    setError("");
  }

  async function generate() {
    setWorking(true);
    setNotice("");
    setError("");
    for (const chat of chats.filter((c) => selected.includes(c.session_id))) {
      setDrafts((all) => ({ ...all, [chat.session_id]: { state: "loading" } }));
      let next: DraftState;
      try {
        const draft = await draftChat(userId, chat.session_id);
        next = {
          state: "done",
          rows: draft.questions.map((q) =>
            editable(q, chat.session_id, chat.title, draft.photos),
          ),
          problems: draft.problems,
        };
      } catch (failure) {
        next = { state: "error", message: message(failure, "整理失败") };
      }
      setDrafts((all) => ({ ...all, [chat.session_id]: next }));
    }
    setWorking(false);
  }

  function update(row: EditableQuestion) {
    setDrafts((all) => {
      const current = all[row.sessionId];
      if (current?.state !== "done") return all;
      const next = current.rows.map((item) =>
        item.key === row.key ? row : item,
      );
      return { ...all, [row.sessionId]: { ...current, rows: next } };
    });
  }

  function changeOf(row: EditableQuestion): string | undefined {
    if (row.origin !== "同类题") return undefined;
    const original = rows.find(
      (item) =>
        item.sessionId === row.sessionId &&
        item.group === row.group &&
        item.origin === "原题",
    );
    return original
      ? numberChanges(original.question, row.question)
      : undefined;
  }

  async function save() {
    if (list.state !== "ready") return;
    setWorking(true);
    setError("");
    try {
      const result = await importChats(
        userId,
        importPayload(list.value.day, rows),
      );
      setNotice(
        `新增 ${result.created} 道，重复跳过 ${result.duplicates} 道，其中 ${result.review} 道加入错题复习。`,
      );
      setDrafts({});
      setSelected([]);
      list.reload();
    } catch (failure) {
      setError(message(failure, "导入失败，请再试一次。"));
    } finally {
      setWorking(false);
    }
  }

  return (
    <section className={`${CARD} mt-6`}>
      <h3 className="text-sm font-semibold">聊天整理成练习</h3>
      <p className={`mt-1 text-[12px] ${MUTED}`}>
        选一天，勾上她问过题的聊天，生成草稿；核对、改好答案后导入她的题库（标签「聊天整理」）。
      </p>
      {list.state === "loading" && (
        <p className={`mt-3 text-sm ${MUTED}`}>正在加载…</p>
      )}
      {list.state === "error" && (
        <p className="mt-3 text-sm text-red-600">聊天记录加载失败。</p>
      )}
      {list.state === "ready" && (
        <>
          <DayChips list={list.value} onPick={pickDay} />
          {chats.length === 0 ? (
            <p className={`mt-3 text-sm ${MUTED}`}>这天没有聊天。</p>
          ) : (
            <ul className="mt-2 divide-y divide-[var(--border)]">
              {chats.map((chat) => (
                <ConversationRow
                  key={chat.session_id}
                  chat={chat}
                  checked={selected.includes(chat.session_id)}
                  draft={drafts[chat.session_id]}
                  onToggle={() =>
                    setSelected((ids) =>
                      ids.includes(chat.session_id)
                        ? ids.filter((id) => id !== chat.session_id)
                        : [...ids, chat.session_id],
                    )
                  }
                />
              ))}
            </ul>
          )}
          <button
            type="button"
            disabled={working || selected.length === 0}
            onClick={() => void generate()}
            className={`${BUTTON} mt-3`}
          >
            {working && !rows.length
              ? "正在生成…"
              : `生成练习草稿（${selected.length}）`}
          </button>
        </>
      )}

      {problems.length > 0 && (
        <ul className="mt-3 list-disc pl-5 text-[12px] text-amber-700">
          {problems.map((problem) => (
            <li key={problem}>{problem}</li>
          ))}
        </ul>
      )}
      {rows.length > 0 && (
        <ul className="mt-3 space-y-2">
          {rows.map((row) => (
            <DraftCard
              key={row.key}
              userId={userId}
              row={row}
              change={changeOf(row)}
              onChange={update}
            />
          ))}
        </ul>
      )}
      {Object.keys(drafts).length > 0 && (
        <button
          type="button"
          disabled={working || included === 0}
          onClick={() => void save()}
          className={`${BUTTON} mt-3 border-[var(--primary)]`}
        >
          导入到题库（{included} 道）
        </button>
      )}
      {notice && <p className="mt-2 text-sm text-emerald-700">{notice}</p>}
      {error && <p className="mt-2 text-sm text-red-600">{error}</p>}
    </section>
  );
}
