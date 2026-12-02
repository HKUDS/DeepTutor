"use client";

import { useEffect, useState } from "react";

import { FeaturePage, PageHeader } from "@/components/layout/FeaturePage";
import { useAuthStatus } from "@/hooks/useAuthStatus";

import {
  fetchLearnerProgress,
  fetchLearners,
  fetchMyProgress,
  type LearnerAccount,
} from "./api";
import { ProgressView } from "./ProgressView";

type Load<T> = { state: "loading" } | { state: "error" } | { state: "ready"; value: T };

/** Run `load` whenever `key` changes; stale responses are dropped. */
function useLoad<T>(load: () => Promise<T>, key: string): Load<T> {
  const [result, setResult] = useState<Load<T>>({ state: "loading" });
  useEffect(() => {
    let alive = true;
    setResult({ state: "loading" });
    load()
      .then((value) => alive && setResult({ state: "ready", value }))
      .catch(() => alive && setResult({ state: "error" }));
    return () => {
      alive = false;
    };
    // `load` is rebuilt every render; `key` is what identifies the request.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);
  return result;
}

function Status({ result }: { result: Load<unknown> }) {
  if (result.state === "loading") {
    return <p className="mt-8 text-sm text-[var(--muted-foreground)]">正在加载…</p>;
  }
  return <p className="mt-8 text-sm text-red-600">加载失败，请刷新页面再试。</p>;
}

function MyProgress() {
  const result = useLoad(fetchMyProgress, "me");
  return result.state === "ready" ? <ProgressView report={result.value} /> : <Status result={result} />;
}

function LearnerReport({ userId }: { userId: string }) {
  const result = useLoad(() => fetchLearnerProgress(userId), userId);
  return result.state === "ready" ? <ProgressView report={result.value} detail /> : <Status result={result} />;
}

function ParentProgress() {
  const learners = useLoad(fetchLearners, "learners");
  const [chosen, setChosen] = useState<string | null>(null);
  if (learners.state !== "ready") return <Status result={learners} />;
  const accounts: LearnerAccount[] = learners.value;
  if (accounts.length === 0) {
    return <p className="mt-8 text-sm text-[var(--muted-foreground)]">还没有学生账号。</p>;
  }
  const userId = chosen ?? accounts[0].user_id;
  return (
    <>
      {accounts.length > 1 && (
        <label className="mt-6 flex items-center gap-2 text-sm">
          学生
          <select
            className="rounded-md border border-[var(--border)] bg-[var(--background)] px-2 py-1"
            value={userId}
            onChange={(event) => setChosen(event.target.value)}
          >
            {accounts.map((account) => (
              <option key={account.user_id} value={account.user_id}>
                {account.username}
              </option>
            ))}
          </select>
        </label>
      )}
      <LearnerReport userId={userId} />
    </>
  );
}

export function ProgressPage() {
  const auth = useAuthStatus();
  const parent = auth.enabled && auth.isAdmin;
  return (
    <FeaturePage>
      <PageHeader
        title="学习进度"
        description={parent ? "孩子每一讲的视频、练习和提问情况。" : "看看自己每一讲学到哪里啦。"}
      />
      {auth.loading ? <Status result={{ state: "loading" }} /> : parent ? <ParentProgress /> : <MyProgress />}
    </FeaturePage>
  );
}
