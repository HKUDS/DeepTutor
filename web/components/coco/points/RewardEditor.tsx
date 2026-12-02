"use client";

import { useState } from "react";

import { addReward, CocoRequestError, removeReward, updateReward, type Reward } from "../progress/api";
import { MUTED } from "./PointsSummary";

const INPUT = "rounded-md border border-[var(--border)] bg-[var(--background)] px-2 py-1";

interface RewardEditorProps {
  rewards: Reward[];
  onChanged: () => void;
}

/** The parent's reward list: add, rename/reprice, remove. */
export function RewardEditor({ rewards, onChanged }: RewardEditorProps) {
  const [error, setError] = useState("");
  async function attempt(work: () => Promise<unknown>): Promise<boolean> {
    setError("");
    try {
      await work();
      onChanged();
      return true;
    } catch (failure) {
      setError(failure instanceof CocoRequestError ? failure.message : "保存失败，请再试一次。");
      return false;
    }
  }
  return (
    <div className="mt-2">
      <ul className="flex flex-col gap-2">
        {rewards.map((reward) => (
          <RewardRow key={reward.reward_id} reward={reward} attempt={attempt} />
        ))}
      </ul>
      <NewReward attempt={attempt} />
      {error && (
        <p role="alert" className="mt-2 text-sm text-red-600">
          {error}
        </p>
      )}
    </div>
  );
}

type Attempt = (work: () => Promise<unknown>) => Promise<boolean>;

function RewardRow({ reward, attempt }: { reward: Reward; attempt: Attempt }) {
  const [title, setTitle] = useState(reward.title);
  const [cost, setCost] = useState(String(reward.cost));
  const changed = title !== reward.title || cost !== String(reward.cost);
  return (
    <li className="flex flex-wrap items-center gap-2 text-sm">
      <input aria-label="奖励名称" className={`${INPUT} flex-1`} value={title} onChange={(e) => setTitle(e.target.value)} />
      <input
        aria-label="所需积分"
        className={`${INPUT} w-24`}
        inputMode="numeric"
        value={cost}
        onChange={(e) => setCost(e.target.value)}
      />
      <span className={MUTED}>分</span>
      {changed && (
        <button
          type="button"
          className="text-[var(--primary)] underline"
          onClick={() => void attempt(() => updateReward(reward.reward_id, title, Number(cost)))}
        >
          保存
        </button>
      )}
      <button
        type="button"
        className="text-red-600 underline"
        onClick={() => void attempt(() => removeReward(reward.reward_id))}
      >
        删除
      </button>
    </li>
  );
}

function NewReward({ attempt }: { attempt: Attempt }) {
  const [title, setTitle] = useState("");
  const [cost, setCost] = useState("");
  async function add() {
    if (await attempt(() => addReward(title, Number(cost)))) {
      setTitle("");
      setCost("");
    }
  }
  return (
    <div className="mt-3 flex flex-wrap items-center gap-2 text-sm">
      <input
        aria-label="新奖励名称"
        className={`${INPUT} flex-1`}
        placeholder="新奖励，比如：周末多看 30 分钟动画片"
        value={title}
        onChange={(e) => setTitle(e.target.value)}
      />
      <input
        aria-label="新奖励所需积分"
        className={`${INPUT} w-24`}
        inputMode="numeric"
        placeholder="积分"
        value={cost}
        onChange={(e) => setCost(e.target.value)}
      />
      <button
        type="button"
        disabled={!title.trim() || !cost.trim()}
        onClick={() => void add()}
        className="rounded-lg bg-[var(--primary)] px-3 py-1 text-white disabled:opacity-40"
      >
        添加
      </button>
    </div>
  );
}
