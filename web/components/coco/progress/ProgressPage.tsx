"use client";

import { useState } from "react";

import { FeaturePage, PageHeader } from "@/components/layout/FeaturePage";
import { useAuthStatus } from "@/hooks/useAuthStatus";

import { ChatPractice } from "../chatpractice/ChatPractice";
import { HomeworkAssign } from "../homework/HomeworkAssign";
import { LearnerPoints } from "../points/LearnerPoints";
import { ParentPoints } from "../points/ParentPoints";
import { useLoad, type Load } from "../useLoad";
import {
  fetchLearnerProgress,
  fetchLearners,
  fetchMyProgress,
  type LearnerAccount,
} from "./api";
import { ProgressView } from "./ProgressView";

function Status({ result }: { result: Load<unknown> }) {
  if (result.state === "loading") {
    return <p className="mt-8 text-sm text-[var(--muted-foreground)]">正在加载…</p>;
  }
  return <p className="mt-8 text-sm text-red-600">加载失败，请刷新页面再试。</p>;
}

function MyProgress() {
  const result = useLoad(fetchMyProgress, "me");
  return (
    <>
      <LearnerPoints />
      {result.state === "ready" ? <ProgressView report={result.value} /> : <Status result={result} />}
    </>
  );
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
      <ParentPoints userId={userId} />
      <HomeworkAssign userId={userId} />
      <ChatPractice userId={userId} />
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
