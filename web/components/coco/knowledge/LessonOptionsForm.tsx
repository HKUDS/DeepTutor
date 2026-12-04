"use client";

import FolderField from "./FolderField";
import type { LessonOptions } from "./lessonApi";

interface LessonOptionsFormProps {
  /** Lesson name without the grade, e.g. X0203三角形 (for the folder name). */
  lessonName: string;
  value: LessonOptions;
  defaults: LessonOptions;
  voices: string[];
  learners: string[];
  /** 整理稿 names that can be practice sources. */
  materialLabels: string[];
  /** What 「自动」 picks for this lesson. */
  autoPractice: string[];
  onChange: (value: LessonOptions) => void;
}

type FolderKey =
  | "source_dir"
  | "voice_root"
  | "video_dir"
  | "tsx_dir"
  | "teacher_dir"
  | "textbook_dir"
  | "practice_dir";

const FOLDERS: { key: FolderKey; label: string }[] = [
  { key: "source_dir", label: "课程目录" },
  { key: "voice_root", label: "配音目录" },
  { key: "video_dir", label: "成片目录" },
  { key: "tsx_dir", label: "动画工程目录" },
  { key: "teacher_dir", label: "教师版资料" },
  { key: "textbook_dir", label: "教材资料" },
  { key: "practice_dir", label: "练习题保存到" },
];

const inputClass =
  "min-w-0 flex-1 rounded-md border border-[var(--border)] bg-[var(--card)] px-2 py-1 text-[12px]";

function Row({
  label,
  children,
}: {
  label: string;
  children: React.ReactNode;
}) {
  return (
    <label className="flex items-center gap-2">
      <span className="w-28 shrink-0 text-[12px] text-[var(--muted-foreground)]">
        {label}
      </span>
      {children}
    </label>
  );
}

/** Every folder and name the steps use, pre-filled with the defaults. */
export default function LessonOptionsForm({
  lessonName,
  value,
  defaults,
  voices,
  learners,
  materialLabels,
  autoPractice,
  onChange,
}: LessonOptionsFormProps) {
  const chosen = value.practice_from
    .split(";")
    .map((part) => part.trim())
    .filter(Boolean);
  const togglePractice = (label: string) => {
    const next = chosen.includes(label)
      ? chosen.filter((item) => item !== label)
      : [...chosen, label];
    onChange({ ...value, practice_from: next.join(";") });
  };
  const practiceChoices = [
    ...new Set([...materialLabels.filter((l) => l !== "知识卡"), ...chosen]),
  ];
  const set = <K extends keyof LessonOptions>(key: K, next: LessonOptions[K]) =>
    onChange({ ...value, [key]: next });
  const setGrade = (grade: string) => {
    // A folder name still at its default follows the grade.
    const followed = value.folder === `${value.grade}·${lessonName}`;
    onChange({
      ...value,
      grade,
      folder: followed ? `${grade}·${lessonName}` : value.folder,
    });
  };
  const voiceChoices =
    voices.includes(value.voice) || !value.voice
      ? voices
      : [value.voice, ...voices];

  return (
    <div className="space-y-2" data-testid="coco-lesson-options">
      <Row label="年级">
        <input
          aria-label="年级"
          value={value.grade}
          onChange={(event) => setGrade(event.target.value)}
          className={inputClass}
        />
        {value.grade !== defaults.grade && (
          <button
            type="button"
            onClick={() => setGrade(defaults.grade)}
            className="shrink-0 text-[11px] text-[var(--muted-foreground)] underline"
          >
            恢复默认
          </button>
        )}
      </Row>
      {FOLDERS.map(({ key, label }) => (
        <FolderField
          key={key}
          label={label}
          value={value[key]}
          defaultValue={defaults[key]}
          multiple={key === "teacher_dir" || key === "textbook_dir"}
          allowFiles={key === "teacher_dir" || key === "textbook_dir"}
          onChange={(next) => set(key, next)}
        />
      ))}
      <p className="pl-[7.5rem] text-[11px] text-[var(--muted-foreground)]">
        年级：课程目录名里写错时改这里，按这个年级导入。教师版资料、教材资料可以填多个文件夹或
        png/jpg/pdf 文件，用 ;
        分隔，「浏览」里点一下就加上。有教师版时，教材资料默认空着（两者题目重复），需要就自己加上；每一项单独整理成一份。教师版那栏的文件夹不存在时不会用到。知识卡图片写课程目录里的文件名样式，*/
        表示下一层文件夹。
      </p>
      <Row label="配音名">
        <select
          aria-label="配音名"
          value={value.voice}
          onChange={(event) => set("voice", event.target.value)}
          className={inputClass}
        >
          <option value="">（和讲名相同）</option>
          {voiceChoices.map((name) => (
            <option key={name} value={name}>
              {name}
            </option>
          ))}
        </select>
      </Row>
      <Row label="还没配音的集">
        <span className="flex flex-1 items-center gap-1.5 text-[12px]">
          <input
            type="checkbox"
            aria-label="还没配音的集先跳过"
            checked={value.skip_missing_voice}
            onChange={(event) =>
              set("skip_missing_voice", event.target.checked)
            }
          />
          先跳过（配好音后再生成一次）
        </span>
      </Row>
      <Row label="知识卡图片">
        <input
          aria-label="知识卡图片"
          value={value.card_patterns}
          onChange={(event) => set("card_patterns", event.target.value)}
          className={inputClass}
        />
      </Row>
      <Row label="资料库文件夹名">
        <input
          aria-label="资料库文件夹名"
          value={value.folder}
          onChange={(event) => set("folder", event.target.value)}
          className={inputClass}
        />
      </Row>
      <div className="flex items-start gap-2" data-testid="coco-practice-from">
        <span className="w-28 shrink-0 pt-0.5 text-[12px] text-[var(--muted-foreground)]">
          练习题来源
        </span>
        <div className="flex flex-1 flex-wrap items-center gap-1.5 text-[12px]">
          <button
            type="button"
            aria-pressed={chosen.length === 0}
            onClick={() => onChange({ ...value, practice_from: "" })}
            className={`rounded-full border px-2 py-0.5 ${
              chosen.length === 0
                ? "border-[var(--primary)] bg-[var(--primary)] text-[var(--primary-foreground)]"
                : "border-[var(--border)]"
            }`}
          >
            自动（{autoPractice.length ? autoPractice.join("、") : "没有可用的"}
            ）
          </button>
          {practiceChoices.map((label) => (
            <button
              key={label}
              type="button"
              aria-pressed={chosen.includes(label)}
              onClick={() => togglePractice(label)}
              className={`rounded-full border px-2 py-0.5 ${
                chosen.includes(label)
                  ? "border-[var(--primary)] bg-[var(--primary)] text-[var(--primary-foreground)]"
                  : "border-[var(--border)]"
              }`}
            >
              {label}
            </button>
          ))}
          <span className="text-[11px] text-[var(--muted-foreground)]">
            有 Practice/Challenge 的只取这两部分；拓展题这类整份都是练习
          </span>
        </div>
      </div>
      <Row label="开通给">
        <select
          aria-label="开通给"
          value={value.learner}
          onChange={(event) => set("learner", event.target.value)}
          className={inputClass}
        >
          {(learners.includes(value.learner)
            ? learners
            : [value.learner, ...learners]
          ).map((name) => (
            <option key={name} value={name}>
              {name}
            </option>
          ))}
        </select>
      </Row>
    </div>
  );
}
