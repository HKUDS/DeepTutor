"use client";

import { useState } from "react";

import { CocoRequestError, decideRedemption, fetchLearnerPoints } from "../progress/api";
import { useLoad } from "../useLoad";
import { CARD, MUTED, PointsSummary, RedemptionLine } from "./PointsSummary";
import { RewardEditor } from "./RewardEditor";

/** A learner's points as the parent sees them: pending exchanges and the reward list. */
export function ParentPoints({ userId }: { userId: string }) {
  const points = useLoad(() => fetchLearnerPoints(userId), userId);
  const [error, setError] = useState("");

  if (points.state !== "ready") {
    return points.state === "error" ? (
      <p className="mt-6 text-sm text-red-600">积分加载失败，请刷新页面再试。</p>
    ) : null;
  }
  const report = points.value;
  const pending = report.redemptions.filter((row) => row.status === "pending");
  const decided = report.redemptions.filter((row) => row.status !== "pending");

  async function decide(redemptionId: string, status: "fulfilled" | "refunded") {
    setError("");
    try {
      await decideRedemption(userId, redemptionId, status);
    } catch (failure) {
      setError(failure instanceof CocoRequestError ? failure.message : "操作失败，请再试一次。");
    }
    points.reload();
  }

  return (
    <section className={`${CARD} mt-6`}>
      <PointsSummary report={report} title="她的积分" />
      <h3 className="mt-4 text-sm font-semibold">等你兑现（{pending.length}）</h3>
      {pending.length === 0 ? (
        <p className={`mt-1 text-sm ${MUTED}`}>没有等待兑现的奖励。</p>
      ) : (
        <ul className="mt-2 flex flex-col gap-2">
          {pending.map((row) => (
            <li key={row.redemption_id} className="flex flex-wrap items-center gap-3 text-sm">
              <span className="flex-1">
                <RedemptionLine redemption={row} />
              </span>
              <button
                type="button"
                onClick={() => void decide(row.redemption_id, "fulfilled")}
                className="rounded-lg bg-emerald-600 px-3 py-1 text-white"
              >
                已兑现
              </button>
              <button
                type="button"
                onClick={() => void decide(row.redemption_id, "refunded")}
                className="text-red-600 underline"
              >
                退回积分
              </button>
            </li>
          ))}
        </ul>
      )}
      {error && (
        <p role="alert" className="mt-2 text-sm text-red-600">
          {error}
        </p>
      )}
      {decided.length > 0 && (
        <details className="mt-3 text-sm">
          <summary className="cursor-pointer">兑换记录（{decided.length}）</summary>
          <ul className="mt-2 flex flex-col gap-1">
            {decided.map((row) => (
              <li key={row.redemption_id}>
                <RedemptionLine redemption={row} />
              </li>
            ))}
          </ul>
        </details>
      )}
      <details className="mt-3 text-sm">
        <summary className="cursor-pointer font-semibold">奖励清单（{report.rewards.length}）</summary>
        <RewardEditor rewards={report.rewards} onChanged={points.reload} />
      </details>
    </section>
  );
}
