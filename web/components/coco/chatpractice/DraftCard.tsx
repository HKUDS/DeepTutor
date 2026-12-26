"use client";

import { Check } from "lucide-react";

import { photoUrl } from "./api";
import { togglePhoto, type EditableQuestion } from "./drafts";

const FIELD =
  "w-full rounded-md border border-[var(--border)] bg-[var(--background)] px-2 py-1 text-sm outline-none focus:border-[var(--primary)]/50";
const BADGE =
  "rounded-full border border-[var(--border)] px-2 py-0.5 text-[11px] text-[var(--muted-foreground)]";

interface DraftCardProps {
  userId: string;
  row: EditableQuestion;
  /** For a 同类题: what it changed from its 原题 (「换了数字：21→25」). */
  change?: string;
  onChange: (row: EditableQuestion) => void;
}

/** One drafted question: the parent checks and corrects it before import. */
export function DraftCard({ userId, row, change, onChange }: DraftCardProps) {
  const set = <K extends keyof EditableQuestion>(
    key: K,
    value: EditableQuestion[K],
  ) => onChange({ ...row, [key]: value });
  const letters = "ABCD";

  return (
    <li
      className={`rounded-lg border border-[var(--border)] p-3 ${
        row.include ? "" : "opacity-50"
      } ${row.origin === "同类题" ? "ml-6 border-dashed" : ""}`}
    >
      <div className="mb-2 flex flex-wrap items-center gap-2 text-sm">
        <label className="flex items-center gap-1.5 font-medium">
          <input
            type="checkbox"
            checked={row.include}
            onChange={(event) => set("include", event.target.checked)}
          />
          {row.origin}
        </label>
        <span className={BADGE}>{row.kind}</span>
        {change && (
          <span className="rounded-full bg-amber-50 px-2 py-0.5 text-[11px] text-amber-800 dark:bg-amber-950/40 dark:text-amber-200">
            {change}
          </span>
        )}
        {row.solved && <span className={BADGE}>当时：{row.solved}</span>}
        <label className="ml-auto flex items-center gap-1.5 text-[12px] text-[var(--muted-foreground)]">
          <input
            type="checkbox"
            checked={row.review}
            disabled={!row.include}
            onChange={(event) => set("review", event.target.checked)}
          />
          加入错题复习（明天提醒她再做）
        </label>
      </div>
      <div className="space-y-1.5">
        <textarea
          aria-label="题目"
          rows={3}
          value={row.question}
          onChange={(event) => set("question", event.target.value)}
          className={FIELD}
        />
        {row.allPhotos.length > 0 && (
          <div>
            <p className="text-[12px] text-[var(--muted-foreground)]">
              跟题目一起显示的照片：点一下选上或取消（已选 {row.photos.length}{" "}
              张，AI 建议的已经选上）
            </p>
            <div className="mt-1 flex flex-wrap gap-2">
              {row.allPhotos.map((photo) => {
                const chosen = row.photos.some(
                  (p) => p.number === photo.number,
                );
                const url = photoUrl(userId, photo);
                return (
                  <figure key={photo.number} className="text-center">
                    <button
                      type="button"
                      aria-pressed={chosen}
                      aria-label={`照片${photo.number}`}
                      onClick={() => onChange(togglePhoto(row, photo))}
                      className={`relative block rounded-md border-2 ${
                        chosen
                          ? "border-[var(--primary)]"
                          : "border-transparent opacity-40 hover:opacity-70"
                      }`}
                    >
                      {/* eslint-disable-next-line @next/next/no-img-element -- authenticated API image */}
                      <img
                        src={url}
                        alt={`照片${photo.number}`}
                        className="h-24 rounded"
                      />
                      {chosen && (
                        <span className="absolute right-1 top-1 rounded-full bg-[var(--primary)] p-0.5 text-[var(--primary-foreground)]">
                          <Check size={12} />
                        </span>
                      )}
                    </button>
                    <figcaption className="text-[11px] text-[var(--muted-foreground)]">
                      照片{photo.number} ·{" "}
                      <a
                        href={url}
                        target="_blank"
                        rel="noreferrer"
                        className="underline"
                      >
                        看大图
                      </a>
                    </figcaption>
                  </figure>
                );
              })}
            </div>
          </div>
        )}
        {row.kind === "单选" &&
          row.options.map((option, index) => (
            <div key={letters[index]} className="flex items-center gap-2">
              <span className="w-4 text-sm">{letters[index]}</span>
              <input
                aria-label={`选项${letters[index]}`}
                value={option}
                onChange={(event) =>
                  set(
                    "options",
                    row.options.map((item, i) =>
                      i === index ? event.target.value : item,
                    ),
                  )
                }
                className={FIELD}
              />
            </div>
          ))}
        <div className="flex items-center gap-2">
          <span className="w-10 shrink-0 text-sm text-[var(--muted-foreground)]">
            答案
          </span>
          <input
            aria-label="答案"
            value={row.answer}
            onChange={(event) => set("answer", event.target.value)}
            className={FIELD}
          />
        </div>
        <textarea
          aria-label="解析"
          rows={2}
          value={row.explanation}
          onChange={(event) => set("explanation", event.target.value)}
          className={FIELD}
        />
      </div>
    </li>
  );
}
