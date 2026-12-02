"use client";

import Link from "next/link";
import { CheckCircle2, CircleDashed, Flame, MessageCircleQuestion, PlayCircle } from "lucide-react";

import { practiceRoute, readingCollectionRoute } from "@/lib/learning-routes";

import type {
  EpisodeProgress,
  LessonProgress,
  PracticeSummary,
  ProgressReport,
  StudyDay,
} from "./api";
import { cheer, dateTime, daysAgo, nextStep, percent, weekday } from "./format";

interface ProgressViewProps {
  report: ProgressReport;
  /** Parent view: wrong answers and the questions she asked. */
  detail?: boolean;
}

const CARD = "rounded-xl border border-[var(--border)] bg-[var(--card)] p-4";
const MUTED = "text-[var(--muted-foreground)]";

export function ProgressView({ report, detail = false }: ProgressViewProps) {
  return (
    <div className="mt-6 flex flex-col gap-4">
      <StudySummary report={report} />
      {report.lessons.length === 0 ? (
        <p className={`text-sm ${MUTED}`}>还没有分配课程。</p>
      ) : (
        report.lessons.map((lesson) => (
          <LessonCard key={lesson.workspace_id} lesson={lesson} detail={detail} />
        ))
      )}
      {report.other_practice.total > 0 && (
        <section className={CARD}>
          <h2 className="text-base font-semibold">其他练习题</h2>
          <PracticeLine practice={report.other_practice} />
          {detail && <Mistakes practice={report.other_practice} />}
        </section>
      )}
    </div>
  );
}

function StudySummary({ report }: { report: ProgressReport }) {
  const last = daysAgo(report.last_studied_at);
  return (
    <section className={`${CARD} flex flex-wrap items-center justify-between gap-4`}>
      <div className="flex items-center gap-3">
        <Flame
          size={32}
          className={report.streak_days > 0 ? "text-orange-500" : MUTED}
          aria-hidden
        />
        <div>
          <p className="text-lg font-semibold">{cheer(report)}</p>
          <p className={`text-sm ${MUTED}`}>
            连续学习 {report.streak_days} 天{last ? ` · 最近一次：${last}` : ""}
          </p>
        </div>
      </div>
      <WeekDots days={report.recent_days} />
    </section>
  );
}

function WeekDots({ days }: { days: StudyDay[] }) {
  return (
    <ol className="flex gap-2" aria-label="最近 7 天">
      {days.map((day) => (
        <li key={day.date} className="flex flex-col items-center gap-1 text-xs">
          <span
            className={`h-6 w-6 rounded-full ${
              day.studied ? "bg-orange-400" : "border border-[var(--border)]"
            }`}
            title={`${day.date}${day.studied ? " 学习了" : ""}`}
          />
          <span className={MUTED}>{weekday(day.date)}</span>
        </li>
      ))}
    </ol>
  );
}

function LessonCard({ lesson, detail }: { lesson: LessonProgress; detail: boolean }) {
  const last = daysAgo(lesson.last_activity_at);
  return (
    <section className={CARD}>
      <header className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-base font-semibold">{lesson.title}</h2>
        {last && <span className={`text-xs ${MUTED}`}>最近学习：{last}</span>}
      </header>
      <div className="mt-3 grid grid-cols-3 gap-2 text-center">
        <Stat label="视频" value={`${lesson.videos_watched}/${lesson.videos_total} 集`} />
        <Stat
          label="练习做对"
          value={`${lesson.practice.mastered}/${lesson.practice.total} 题`}
        />
        <Stat label="问老师" value={`${lesson.questions_asked} 次`} />
      </div>
      <p className="mt-3 text-sm font-medium text-[var(--primary)]">👉 {nextStep(lesson)}</p>
      <ul className="mt-3 flex flex-col gap-2">
        {lesson.episodes.map((episode) => (
          <EpisodeRow key={episode.material_id} episode={episode} />
        ))}
      </ul>
      <div className="mt-3 flex flex-wrap gap-3 text-sm">
        <Link className="text-[var(--primary)] underline" href={readingCollectionRoute(lesson.workspace_id)}>
          看视频
        </Link>
        {lesson.practice.total > 0 && (
          <Link className="text-[var(--primary)] underline" href={practiceRoute()}>
            做练习
          </Link>
        )}
      </div>
      {lesson.practice.total > 0 && <PracticeLine practice={lesson.practice} />}
      {detail && <Mistakes practice={lesson.practice} />}
      {detail && <AskedQuestions lesson={lesson} />}
    </section>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-lg bg-[var(--muted)] px-2 py-2">
      <span className={`block text-xs ${MUTED}`}>{label}</span>
      <strong className="block text-base">{value}</strong>
    </div>
  );
}

function EpisodeRow({ episode }: { episode: EpisodeProgress }) {
  const Icon =
    episode.status === "watched" ? CheckCircle2 : episode.status === "started" ? PlayCircle : CircleDashed;
  const color =
    episode.status === "watched" ? "text-emerald-500" : episode.status === "started" ? "text-sky-500" : MUTED;
  return (
    <li className="flex items-center gap-2 text-sm">
      <Icon size={16} className={`shrink-0 ${color}`} aria-hidden />
      <span className="min-w-0 flex-1 truncate">{episode.title}</span>
      {episode.questions_asked > 0 && (
        <span className={`flex items-center gap-0.5 text-xs ${MUTED}`} title="问老师的次数">
          <MessageCircleQuestion size={12} aria-hidden />
          {episode.questions_asked}
        </span>
      )}
      <span
        className="h-1.5 w-20 overflow-hidden rounded-full bg-[var(--muted)]"
        role="progressbar"
        aria-valuenow={percent(episode.watched_fraction)}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-label={`${episode.title} 看了 ${percent(episode.watched_fraction)}%`}
      >
        <span
          className={`block h-full ${episode.status === "watched" ? "bg-emerald-500" : "bg-sky-500"}`}
          style={{ width: `${percent(episode.watched_fraction)}%` }}
        />
      </span>
      <span className={`w-9 text-right text-xs ${MUTED}`}>{percent(episode.watched_fraction)}%</span>
    </li>
  );
}

function PracticeLine({ practice }: { practice: PracticeSummary }) {
  return (
    <p className={`mt-2 text-sm ${MUTED}`}>
      练习：共 {practice.total} 题，做过 {practice.attempted} 题，做对 {practice.mastered} 题
      {practice.needs_practice > 0 ? `，还有 ${practice.needs_practice} 题要再练` : ""}
    </p>
  );
}

function Mistakes({ practice }: { practice: PracticeSummary }) {
  const mistakes = practice.mistakes ?? [];
  return (
    <details className="mt-3 text-sm">
      <summary className="cursor-pointer font-medium">错过的题（{mistakes.length}）</summary>
      {mistakes.length === 0 ? (
        <p className={`mt-2 ${MUTED}`}>还没有做错过的题。</p>
      ) : (
        <ul className="mt-2 flex flex-col gap-3">
          {mistakes.map((mistake) => (
            <li key={mistake.entry_id} className="rounded-lg border border-[var(--border)] p-3">
              <p className="whitespace-pre-wrap">{mistake.question}</p>
              <p className="mt-1 whitespace-pre-wrap">
                <span className={MUTED}>她最近的答案：</span>
                {mistake.last_answer || "（没写）"}
              </p>
              {mistake.last_work && (
                <p className="mt-1 whitespace-pre-wrap">
                  <span className={MUTED}>她的过程：</span>
                  {mistake.last_work}
                </p>
              )}
              <p className="mt-1 whitespace-pre-wrap">
                <span className={MUTED}>正确答案：</span>
                {mistake.correct_answer}
              </p>
              <p className={`mt-1 text-xs ${MUTED}`}>
                错了 {mistake.wrong_times} 次 · {mistake.mastered_now ? "现在已经会了" : "还没掌握"} ·{" "}
                {dateTime(mistake.last_at)}
              </p>
            </li>
          ))}
        </ul>
      )}
    </details>
  );
}

function AskedQuestions({ lesson }: { lesson: LessonProgress }) {
  const questions = lesson.recent_questions ?? [];
  return (
    <details className="mt-3 text-sm">
      <summary className="cursor-pointer font-medium">问过老师的问题（最近 {questions.length} 条）</summary>
      {questions.length === 0 ? (
        <p className={`mt-2 ${MUTED}`}>还没有问过问题。</p>
      ) : (
        <ul className="mt-2 flex flex-col gap-2">
          {questions.map((question) => (
            <li key={`${question.at}-${question.text}`}>
              <span className={`text-xs ${MUTED}`}>
                {dateTime(question.at)}
                {question.episode ? ` · ${question.episode}` : ""}
              </span>
              <p className="whitespace-pre-wrap">{question.text}</p>
            </li>
          ))}
        </ul>
      )}
    </details>
  );
}
