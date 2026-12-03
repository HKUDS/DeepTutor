"use client";

import { useMemo, useState } from "react";
import BarsFigure, { PALETTE } from "./BarsFigure";
import { layoutFigure } from "./layout";
import { parseBarsSpec, type BarsSpec } from "./spec";
import { StatusCard, StepNav } from "../StepControls";

export interface CocoBarsCardProps {
  /** Raw body of a ```coco-bars fenced block. */
  readonly raw: string;
  readonly className?: string;
}

interface StepperProps {
  readonly spec: BarsSpec;
  readonly className?: string;
}

function BarsStepper({ spec, className }: StepperProps) {
  const [step, setStep] = useState(0);
  const total = spec.steps.length;
  const current = Math.min(step, total - 1);
  const layout = useMemo(() => layoutFigure(spec, current), [spec, current]);
  const title = spec.title ?? "柱形图";

  return (
    <figure
      className={`not-prose overflow-hidden rounded-xl border border-[var(--border)] bg-[var(--card)] ${className ?? ""}`}
      aria-label={title}
    >
      {spec.title && (
        <figcaption className="px-4 pt-3 text-sm font-semibold text-[var(--foreground)]">{spec.title}</figcaption>
      )}
      <div className="px-3 pt-2">
        <BarsFigure layout={layout} title={title} />
      </div>
      <div className="space-y-2 px-4 py-3">
        <p className="text-[15px] leading-relaxed text-[var(--foreground)]" aria-live="polite">
          <span className="me-2 text-xs text-[var(--muted-foreground)]">
            第 {current + 1}/{total} 步
          </span>
          {spec.steps[current].say}
        </p>
        {layout.formulas.length > 0 && (
          <ul className="space-y-0.5 font-mono text-sm" style={{ color: PALETTE.blue }} aria-label="算式">
            {layout.formulas.map((f, i) => (
              <li key={i}>{f}</li>
            ))}
          </ul>
        )}
        {total > 1 && <StepNav current={current} total={total} onStep={setStep} />}
      </div>
    </figure>
  );
}

export default function CocoBarsCard({ raw, className }: CocoBarsCardProps) {
  const parsed = useMemo(() => parseBarsSpec(raw), [raw]);
  if (!parsed.ok) {
    const message = parsed.incomplete
      ? "正在画图…（回答结束后仍显示这里，说明图的数据不完整）"
      : `柱形图暂时画不出来：${parsed.error}`;
    return <StatusCard message={message} raw={raw} className={className} />;
  }
  // New data (e.g. an edited or regenerated reply) starts again at step 1.
  return <BarsStepper key={raw} spec={parsed.spec} className={className} />;
}
