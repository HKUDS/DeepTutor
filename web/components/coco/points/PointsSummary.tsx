"use client";

import { Star } from "lucide-react";

import type { PointsReport, Redemption, RedemptionStatus } from "../progress/api";
import { dateTime } from "../progress/format";

export const CARD = "rounded-xl border border-[var(--border)] bg-[var(--card)] p-4";
export const MUTED = "text-[var(--muted-foreground)]";

const STATUS_TEXT: Record<RedemptionStatus, string> = {
  pending: "等爸爸妈妈兑现",
  fulfilled: "已兑现",
  refunded: "已退回，积分还给你了",
};

/** Balance and how it was earned: shared by the learner and the parent view. */
export function PointsSummary({ report, title }: { report: PointsReport; title: string }) {
  return (
    <div>
      <div className="flex items-center gap-3">
        <Star size={32} className="fill-amber-400 text-amber-400" aria-hidden />
        <div>
          <p className={`text-sm ${MUTED}`}>{title}</p>
          <p className="text-2xl font-bold" aria-label={`积分 ${report.balance}`}>
            {report.balance} 分
          </p>
        </div>
      </div>
      <ul className={`mt-3 grid grid-cols-1 gap-1 text-sm sm:grid-cols-3 ${MUTED}`}>
        {report.earned.items.map((item) => (
          <li key={item.kind}>
            {item.label} {item.count} × {item.each} = <strong>{item.points}</strong> 分
          </li>
        ))}
      </ul>
      {report.spent > 0 && (
        <p className={`mt-1 text-xs ${MUTED}`}>
          一共挣了 {report.earned.total} 分，换奖励用了 {report.spent} 分
        </p>
      )}
    </div>
  );
}

export function RedemptionLine({ redemption }: { redemption: Redemption }) {
  return (
    <span>
      {redemption.title}（{redemption.cost} 分）
      <span className={`ml-2 text-xs ${MUTED}`}>
        {dateTime(redemption.requested_at)} · {STATUS_TEXT[redemption.status]}
      </span>
    </span>
  );
}
