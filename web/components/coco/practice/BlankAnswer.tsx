"use client";

import { joinBlanks, splitBlanks } from "./blanks";

interface BlankAnswerProps {
  count: number;
  answer: string;
  onAnswerChange: (answer: string) => void;
  work: string;
  onWorkChange: (work: string) => void;
  disabled: boolean;
}

/**
 * CoCo: one box per blank for the final result, and a separate box for the
 * working. Only the result boxes are graded; the working is kept for the
 * parent and for the AI tutor.
 */
export function BlankAnswer({
  count,
  answer,
  onAnswerChange,
  work,
  onWorkChange,
  disabled,
}: BlankAnswerProps) {
  const values = splitBlanks(answer, count);
  const update = (index: number, value: string) =>
    onAnswerChange(joinBlanks(values.map((old, i) => (i === index ? value : old))));
  return (
    <div className="mt-6 space-y-4">
      <div className="flex flex-wrap gap-3">
        {values.map((value, index) => (
          <label key={index} className="block text-sm font-medium">
            {count > 1 ? `第 ${index + 1} 空` : "答案"}
            <input
              value={value}
              onChange={(event) => update(index, event.target.value)}
              disabled={disabled}
              maxLength={200}
              placeholder="只写最后的结果，比如 36"
              className="mt-2 block w-56 rounded-xl border border-border bg-background p-3 font-normal outline-none focus:border-primary"
            />
          </label>
        ))}
      </div>
      <label className="block text-sm font-medium">
        解题过程（可以不写）
        <textarea
          value={work}
          onChange={(event) => onWorkChange(event.target.value)}
          disabled={disabled}
          maxLength={20000}
          rows={4}
          placeholder="把算式写在这里，比如 180 ÷ 5 = 36"
          className="mt-2 block w-full resize-y rounded-xl border border-border bg-background p-3 font-normal outline-none focus:border-primary"
        />
      </label>
    </div>
  );
}
