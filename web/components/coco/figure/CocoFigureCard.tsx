"use client";

import { useMemo, useState } from "react";
import { PALETTE } from "../bars/BarsFigure";
import { StatusCard, StepNav } from "../StepControls";
import { layoutFigure } from "./layout";
import ShapeFigure from "./ShapeFigure";
import { parseFigureSpec, type FigureSpec } from "./spec";

export interface CocoFigureCardProps {
  /** Raw body of a ```coco-figure fenced block. */
  readonly raw: string;
  readonly className?: string;
}

function FigureStepper({ spec, className }: { spec: FigureSpec; className?: string }) {
  const [step, setStep] = useState(0);
  const total = spec.steps.length;
  const current = total === 0 ? -1 : Math.min(step, total - 1);
  const layout = useMemo(() => layoutFigure(spec, current), [spec, current]);
  const title = spec.title ?? "图";

  return (
    <figure
      className={`not-prose overflow-hidden rounded-xl border border-[var(--border)] bg-[var(--card)] ${className ?? ""}`}
      aria-label={title}
    >
      {spec.title && (
        <figcaption className="px-4 pt-3 text-sm font-semibold text-[var(--foreground)]">{spec.title}</figcaption>
      )}
      <div className="px-3 pt-2 pb-2">
        <ShapeFigure layout={layout} title={title} />
      </div>
      {total > 0 && (
        <div className="space-y-2 px-4 pb-3">
          <p className="text-[15px] leading-relaxed text-[var(--foreground)]" aria-live="polite">
            {total > 1 && (
              <span className="me-2 text-xs text-[var(--muted-foreground)]">
                第 {current + 1}/{total} 步
              </span>
            )}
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
      )}
    </figure>
  );
}

export default function CocoFigureCard({ raw, className }: CocoFigureCardProps) {
  const parsed = useMemo(() => parseFigureSpec(raw), [raw]);
  if (!parsed.ok) {
    const message = parsed.incomplete
      ? "正在画图…（回答结束后仍显示这里，说明图的数据不完整）"
      : `图暂时画不出来：${parsed.error}`;
    return <StatusCard message={message} raw={raw} className={className} />;
  }
  // New data (e.g. an edited or regenerated reply) starts again at step 1.
  return <FigureStepper key={raw} spec={parsed.spec} className={className} />;
}
