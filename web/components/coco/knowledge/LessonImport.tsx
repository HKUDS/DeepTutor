"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Loader2,
  Play,
  RefreshCw,
  XCircle,
} from "lucide-react";
import LessonOptionsForm from "./LessonOptionsForm";
import RootSettings from "./RootSettings";
import {
  fetchLessons,
  runLessonStep,
  saveLessonOptions,
  type LessonList,
  type LessonOptions,
  type LessonRow,
  type LessonStep,
} from "./lessonApi";
import { StepIcon, stepNote, type ShownState } from "./StepIcon";
import { useLessonJob } from "./useLessonJob";

interface StepInfo {
  step: LessonStep;
  title: string;
  hint: string;
}

export const STEPS: StepInfo[] = [
  {
    step: "notes",
    title: "生成教学版",
    hint: "按讲解总表、配音和动画工程生成每集的教学版和台词时间。",
  },
  {
    step: "teacher",
    title: "整理教师版、教材和知识卡",
    hint: "调用 AI 识别图片，二十页左右约一块钱。完成后到 materials\\核对\\ 对照原图核对。",
  },
  {
    step: "kb",
    title: "更新知识库",
    hint: "只更新这一讲的文件夹，没变的内容直接用缓存。",
  },
  {
    step: "videos",
    title: "导入视频",
    hint: "把成片目录里渲染好的视频导入资料库，还没渲染的集会跳过。",
  },
  {
    step: "grant",
    title: "开通给学生",
    hint: "把这一讲的视频开通给「开通给」里选的账号，并建好文件夹。",
  },
  {
    step: "practice",
    title: "生成练习题",
    hint: "把课后练习抄成 csv；之后用学生账号登录，在「学习 → 练习」里导入。",
  },
];

function facts(row: LessonRow): string[] {
  const sources = [
    row.has_teacher_png ? "教师版" : "",
    row.has_textbook ? "教材" : "",
    row.has_card_png ? "知识卡" : "",
  ].filter(Boolean);
  const video = row.has_video
    ? [
        `讲解总表 ${row.sheets} 集${row.extras ? " + 额外视频清单" : ""}`,
        `教学版 ${row.notes} 份`,
        `成片已就绪 ${row.videos_ready} 集`,
      ]
    : ["没有视频，只整理资料"];
  return [
    ...video,
    sources.length ? `资料：${sources.join("、")}` : "资料：没找到",
    `整理稿 ${row.materials} 份`,
    row.in_kb ? `知识库里 ${row.in_kb} 个文件` : "还没进知识库",
  ];
}

const sameOptions = (a: LessonOptions, b: LessonOptions) =>
  JSON.stringify(a) === JSON.stringify(b);

export default function LessonImport({ kbName }: { kbName: string }) {
  const [data, setData] = useState<LessonList | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [selected, setSelected] = useState("");
  const [form, setForm] = useState<LessonOptions | null>(null);
  const [showOptions, setShowOptions] = useState(false);
  const [force, setForce] = useState(false);
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(
    null,
  );

  const load = useCallback(async () => {
    try {
      const result = await fetchLessons(kbName);
      setData(result);
      setLoadError(null);
      return result;
    } catch (err) {
      setLoadError(err instanceof Error ? err.message : String(err));
      return null;
    }
  }, [kbName]);

  const {
    job,
    lines,
    error: pollError,
    follow,
  } = useLessonJob(() => void load());

  useEffect(() => {
    let alive = true;
    fetchLessons(kbName)
      .then((result) => {
        if (!alive) return;
        setData(result);
        setLoadError(null);
        if (result.running) follow(result.running);
      })
      .catch((err: unknown) => {
        if (alive)
          setLoadError(err instanceof Error ? err.message : String(err));
      });
    return () => {
      alive = false;
    };
  }, [kbName, follow]);

  const row = useMemo(
    () => data?.lessons.find((lesson) => lesson.key === selected) ?? null,
    [data, selected],
  );

  const choose = (key: string) => {
    setSelected(key);
    setMessage(null);
    setForm(
      data?.lessons.find((lesson) => lesson.key === key)?.options ?? null,
    );
  };

  const running = job?.state === "running";

  const shownState = (step: LessonStep): ShownState => {
    if (running && job?.lesson === row?.key && job?.step === step)
      return "running";
    return row?.steps?.[step]?.state ?? "pending";
  };

  const save = async () => {
    if (!row || !form) return;
    try {
      setForm(await saveLessonOptions(row.key, form));
      setMessage({ ok: true, text: "参数已保存" });
      void load();
    } catch (err) {
      setMessage({
        ok: false,
        text: err instanceof Error ? err.message : String(err),
      });
    }
  };

  const start = async (step: LessonStep) => {
    if (!row || !form || running) return;
    setMessage(null);
    try {
      follow(
        await runLessonStep({
          kb: kbName,
          lesson: row.key,
          step,
          options: form,
          force,
        }),
      );
    } catch (err) {
      setMessage({
        ok: false,
        text: err instanceof Error ? err.message : String(err),
      });
    }
  };

  if (loadError && !data) {
    return (
      <p className="text-[13px] text-red-600">读取讲次失败：{loadError}</p>
    );
  }
  if (!data) {
    return (
      <Loader2 className="h-4 w-4 animate-spin text-[var(--muted-foreground)]" />
    );
  }

  return (
    <div className="space-y-4 text-[13px]" data-testid="coco-lesson-import">
      <RootSettings
        key={`${data.douyin_root}|${data.extra_path}`}
        douyinRoot={data.douyin_root}
        extraPath={data.extra_path}
        onSaved={() => {
          setSelected("");
          setForm(null);
          void load();
        }}
      />
      {data.error && <p className="text-red-600">{data.error}</p>}

      <div className="flex flex-wrap items-center gap-2">
        <select
          aria-label="选择讲次"
          value={selected}
          onChange={(event) => choose(event.target.value)}
          className="min-w-[260px] rounded-md border border-[var(--border)] bg-[var(--card)] px-2 py-1.5"
        >
          <option value="">选择要导入的讲次…</option>
          {data.lessons.map((lesson) => (
            <option key={lesson.key} value={lesson.key}>
              {lesson.key}
              {lesson.in_kb ? "（已在知识库）" : ""}
            </option>
          ))}
        </select>
        <button
          type="button"
          onClick={() => void load()}
          className="inline-flex items-center gap-1 rounded-md px-2 py-1.5 text-[var(--muted-foreground)] hover:bg-[var(--muted)]"
        >
          <RefreshCw size={13} /> 刷新
        </button>
      </div>

      {row && form && (
        <>
          <ul className="flex flex-wrap gap-1.5">
            {facts(row).map((fact) => (
              <li
                key={fact}
                className="rounded-full bg-[var(--muted)] px-2 py-0.5 text-[11.5px]"
              >
                {fact}
              </li>
            ))}
          </ul>

          <section className="rounded-lg border border-[var(--border)] px-3 py-2">
            <button
              type="button"
              onClick={() => setShowOptions((open) => !open)}
              className="flex w-full items-center gap-1 text-left font-medium"
            >
              {showOptions ? (
                <ChevronDown size={14} />
              ) : (
                <ChevronRight size={14} />
              )}
              导入参数
              <span className="ml-2 text-[11.5px] font-normal text-[var(--muted-foreground)]">
                配音名：{form.voice || "（和讲名相同）"} · 开通给：
                {form.learner} · 文件夹：
                {form.folder}
                {sameOptions(form, row.defaults) ? " · 全部默认" : ""}
              </span>
            </button>
            {showOptions && (
              <div className="mt-2 space-y-2">
                <LessonOptionsForm
                  lessonName={row.name}
                  materialLabels={row.material_labels ?? []}
                  autoPractice={row.practice_sources ?? []}
                  value={form}
                  defaults={row.defaults}
                  voices={data.voices}
                  learners={data.learners}
                  onChange={setForm}
                />
                <div className="flex items-center gap-2 pl-[7.5rem] text-[11.5px]">
                  <button
                    type="button"
                    disabled={sameOptions(form, row.options)}
                    onClick={() => void save()}
                    className="rounded-md bg-[var(--primary)] px-2.5 py-1 text-[var(--primary-foreground)] disabled:opacity-40"
                  >
                    保存参数
                  </button>
                  <button
                    type="button"
                    disabled={sameOptions(form, row.defaults)}
                    onClick={() => setForm(row.defaults)}
                    className="rounded-md border border-[var(--border)] px-2.5 py-1 disabled:opacity-40"
                  >
                    全部恢复默认
                  </button>
                  <span className="text-[var(--muted-foreground)]">
                    运行步骤时也会自动保存。
                  </span>
                </div>
              </div>
            )}
          </section>

          <ol className="space-y-2">
            {STEPS.map((info, index) => {
              const state = shownState(info.step);
              const note = stepNote(row.steps?.[info.step], state);
              return (
                <li
                  key={info.step}
                  data-testid={`coco-step-${info.step}`}
                  data-state={state}
                  className={`flex items-start gap-3 rounded-lg border bg-[var(--card)] px-3 py-2.5 ${
                    state === "running"
                      ? "border-[var(--primary)]"
                      : "border-[var(--border)]"
                  }`}
                >
                  <span className="mt-0.5 flex w-5 shrink-0 justify-center">
                    <StepIcon index={index + 1} state={state} />
                  </span>
                  <div className="min-w-0 flex-1">
                    <div className="font-medium">{info.title}</div>
                    <div className="text-[11.5px] text-[var(--muted-foreground)]">
                      {info.hint}
                    </div>
                    {note && (
                      <div
                        className={`text-[11.5px] ${
                          state === "failed"
                            ? "text-red-600"
                            : state === "stale"
                              ? "text-amber-600"
                              : state === "running"
                                ? "text-[var(--primary)]"
                                : "text-emerald-700"
                        }`}
                      >
                        {note}
                      </div>
                    )}
                    {info.step === "teacher" && (
                      <label className="mt-1 flex items-center gap-1 text-[11.5px]">
                        <input
                          type="checkbox"
                          checked={force}
                          onChange={(e) => setForce(e.target.checked)}
                        />
                        重新整理（会覆盖已有整理稿和手工改动）
                      </label>
                    )}
                  </div>
                  <button
                    type="button"
                    disabled={running || state === "skip"}
                    onClick={() => void start(info.step)}
                    className="inline-flex shrink-0 items-center gap-1 rounded-md bg-[var(--primary)] px-2.5 py-1 text-[12px] text-[var(--primary-foreground)] disabled:opacity-40"
                  >
                    <Play size={12} /> {state === "done" ? "再运行" : "运行"}
                  </button>
                </li>
              );
            })}
          </ol>
        </>
      )}

      {message && (
        <p className={message.ok ? "text-emerald-600" : "text-red-600"}>
          {message.text}
        </p>
      )}
      {job && (
        <JobLog
          lesson={job.lesson}
          step={job.step}
          state={job.state}
          lines={lines}
          error={pollError}
        />
      )}
    </div>
  );
}

function JobLog({
  lesson,
  step,
  state,
  lines,
  error,
}: {
  lesson: string;
  step: LessonStep;
  state: "running" | "done" | "failed";
  lines: string[];
  error: string | null;
}) {
  const title = STEPS.find((info) => info.step === step)?.title ?? step;
  return (
    <section className="rounded-lg border border-[var(--border)]">
      <header className="flex items-center gap-2 border-b border-[var(--border)] px-3 py-1.5 text-[12px]">
        {state === "running" && <Loader2 size={13} className="animate-spin" />}
        {state === "done" && (
          <CheckCircle2 size={13} className="text-emerald-600" />
        )}
        {state === "failed" && <XCircle size={13} className="text-red-600" />}
        {lesson} · {title} ·{" "}
        {state === "running" ? "运行中" : state === "done" ? "完成" : "失败"}
      </header>
      <pre
        data-testid="coco-lesson-log"
        className="max-h-[360px] overflow-auto whitespace-pre-wrap px-3 py-2 font-mono text-[11.5px] leading-relaxed"
      >
        {lines.join("\n")}
      </pre>
      {error && (
        <p className="px-3 pb-2 text-[12px] text-red-600">
          读取进度失败：{error}
        </p>
      )}
    </section>
  );
}
