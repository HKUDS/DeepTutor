"use client";

/** Pieces shared by the step-by-step CoCo figures (`coco-bars`, `coco-figure`). */

const buttonClass =
  "rounded-lg border border-[var(--border)] px-3 py-1.5 text-sm text-[var(--foreground)] " +
  "transition-colors hover:bg-[var(--muted)] aria-disabled:cursor-not-allowed aria-disabled:opacity-40";

interface StatusCardProps {
  readonly message: string;
  readonly raw: string;
  readonly className?: string;
}

/** Shown while a figure is still streaming, or when its data is invalid. */
export function StatusCard({ message, raw, className }: StatusCardProps) {
  return (
    <div
      role="note"
      className={`rounded-xl border border-dashed border-[var(--border)] p-3 text-sm text-[var(--muted-foreground)] ${className ?? ""}`}
    >
      <p>{message}</p>
      <details className="mt-1">
        <summary className="cursor-pointer">查看原始数据</summary>
        <pre className="mt-1 max-h-48 overflow-auto whitespace-pre-wrap text-xs">{raw}</pre>
      </details>
    </div>
  );
}

interface StepButtonProps {
  readonly label: string;
  readonly enabled: boolean;
  readonly onPress: () => void;
  readonly className?: string;
}

/** aria-disabled (not `disabled`) keeps keyboard focus on the button at the ends. */
export function StepButton({ label, enabled, onPress, className }: StepButtonProps) {
  return (
    <button
      type="button"
      className={`${buttonClass} ${className ?? ""}`}
      aria-disabled={!enabled}
      onClick={() => {
        if (enabled) onPress();
      }}
    >
      {label}
    </button>
  );
}

interface StepNavProps {
  readonly current: number;
  readonly total: number;
  readonly onStep: (step: number) => void;
}

/** 上一步 / 下一步 / 全部显示. */
export function StepNav({ current, total, onStep }: StepNavProps) {
  const atEnd = current === total - 1;
  return (
    <div className="flex items-center gap-2 pt-1">
      <StepButton label="上一步" enabled={current > 0} onPress={() => onStep(current - 1)} />
      <StepButton label="下一步" enabled={!atEnd} onPress={() => onStep(current + 1)} />
      <StepButton label="全部显示" enabled={!atEnd} onPress={() => onStep(total - 1)} className="ms-auto" />
    </div>
  );
}
