"use client";

import { useState } from "react";

import { CocoRequestError, fetchMyPoints, redeemReward, type Reward } from "../progress/api";
import { useLoad } from "../useLoad";
import { CARD, MUTED, PointsSummary, RedemptionLine } from "./PointsSummary";

/** Her points and the rewards she can exchange them for. */
export function LearnerPoints() {
  const points = useLoad(fetchMyPoints, "me");
  const [confirming, setConfirming] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");

  if (points.state !== "ready") {
    return points.state === "error" ? (
      <p className="mt-6 text-sm text-red-600">积分加载失败，请刷新页面再试。</p>
    ) : null;
  }
  const report = points.value;

  async function exchange(reward: Reward) {
    setBusy(true);
    setMessage("");
    try {
      await redeemReward(reward.reward_id);
      setMessage(`换好啦！「${reward.title}」等爸爸妈妈兑现。`);
    } catch (error) {
      setMessage(error instanceof CocoRequestError ? error.message : "没换成功，请再试一次。");
    } finally {
      setBusy(false);
      setConfirming(null);
      points.reload();
    }
  }

  return (
    <section className={`${CARD} mt-6`}>
      <PointsSummary report={report} title="我的积分" />
      <h3 className="mt-4 text-sm font-semibold">可以换的奖励</h3>
      {report.rewards.length === 0 ? (
        <p className={`mt-1 text-sm ${MUTED}`}>爸爸妈妈还没有放奖励，先攒着积分吧！</p>
      ) : (
        <ul className="mt-2 flex flex-col gap-2">
          {report.rewards.map((reward) => {
            const short = reward.cost - report.balance;
            return (
              <li key={reward.reward_id} className="flex flex-wrap items-center gap-2 text-sm">
                <span className="flex-1">
                  {reward.title}
                  <span className={`ml-2 ${MUTED}`}>{reward.cost} 分</span>
                </span>
                {short > 0 ? (
                  <span className={`text-xs ${MUTED}`}>还差 {short} 分</span>
                ) : confirming === reward.reward_id ? (
                  <>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void exchange(reward)}
                      className="rounded-lg bg-amber-500 px-3 py-1 text-white disabled:opacity-50"
                    >
                      确定用 {reward.cost} 分换
                    </button>
                    <button type="button" onClick={() => setConfirming(null)} className={`text-xs ${MUTED}`}>
                      先不换
                    </button>
                  </>
                ) : (
                  <button
                    type="button"
                    onClick={() => setConfirming(reward.reward_id)}
                    className="rounded-lg border border-amber-500 px-3 py-1 text-amber-600"
                  >
                    兑换
                  </button>
                )}
              </li>
            );
          })}
        </ul>
      )}
      {message && (
        <p role="status" className="mt-3 text-sm font-medium">
          {message}
        </p>
      )}
      {report.redemptions.length > 0 && (
        <details className="mt-3 text-sm">
          <summary className="cursor-pointer">我换过的奖励（{report.redemptions.length}）</summary>
          <ul className="mt-2 flex flex-col gap-1">
            {report.redemptions.map((redemption) => (
              <li key={redemption.redemption_id}>
                <RedemptionLine redemption={redemption} />
              </li>
            ))}
          </ul>
        </details>
      )}
    </section>
  );
}
