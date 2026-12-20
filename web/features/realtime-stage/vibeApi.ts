import { apiFetch, apiUrl } from "@/lib/api";

export type ArtifactLayer = "L0_map" | "L1_model" | "L2_practice" | "L3_retell";

export interface VibeBranch {
  name: string;
  head_commit_id: string;
  parent_branch: string | null;
  parent_commit_id: string | null;
  anchor_step: number | string | null;
  concept: string;
  created_at: number;
}

export interface VibeArtifact {
  id: string;
  title: string;
  subject: string;
  kp_id: string;
  layer: ArtifactLayer;
  kind: string;
  terms: string[];
  steps: Array<Record<string, unknown> | string>;
  content?: string;
  branch_name: string;
  parent_artifact_ids: string[];
  metadata: Record<string, unknown>;
  created_at: number;
}

export interface RetellNode {
  node_id: string;
  slot_index: number;
  label: string;
  status: "correct" | "error" | "missing" | "corrected";
  color: "default" | "red" | "yellow";
  border_style: "solid" | "dashed";
  is_empty_box: boolean;
  note: string;
  expected_label: string | null;
}

export interface RetellDiffResult {
  is_mastered: boolean;
  learner_model: { role: string; title: string; nodes: RetellNode[] };
  corrected_model: { role: string; title: string; nodes: RetellNode[] } | null;
  error_count: number;
  missing_count: number;
  matched_count: number;
  summary: string;
}

async function readJson<T>(res: Response, fallback: string): Promise<T> {
  if (!res.ok) {
    let msg = fallback;
    try {
      const body = (await res.json()) as { detail?: string };
      if (body.detail) msg = body.detail;
    } catch {
      // keep fallback
    }
    throw new Error(msg);
  }
  return (await res.json()) as T;
}

export async function listVibeBranches(): Promise<VibeBranch[]> {
  const res = await apiFetch(apiUrl("/api/mastery-paths/vibe/branches"));
  const data = await readJson<{ branches: VibeBranch[] }>(res, "加载分支失败");
  return data.branches;
}

export async function forkVibeBranch(input: {
  name: string;
  concept: string;
  anchor_step?: number | string | null;
  subject?: string;
}): Promise<VibeBranch> {
  const res = await apiFetch(apiUrl("/api/mastery-paths/vibe/branches/fork"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
  const data = await readJson<{ branch: VibeBranch }>(res, "创建分支失败");
  return data.branch;
}

export async function mergeVibeBranch(source_branch: string, summary: string): Promise<void> {
  const res = await apiFetch(apiUrl("/api/mastery-paths/vibe/branches/merge"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ source_branch, target_branch: "main", summary }),
  });
  await readJson(res, "合并分支失败");
}

export async function promoteVibeBranch(branch: string): Promise<void> {
  const res = await apiFetch(apiUrl("/api/mastery-paths/vibe/branches/promote"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ branch, target_main: "main" }),
  });
  await readJson(res, "升格主干失败");
}

export async function listVibeArtifacts(layer?: ArtifactLayer | ""): Promise<VibeArtifact[]> {
  const qs = layer ? `?layer=${encodeURIComponent(layer)}` : "";
  const res = await apiFetch(apiUrl(`/api/mastery-paths/vibe/artifacts${qs}`));
  const data = await readJson<{ artifacts: VibeArtifact[] }>(res, "加载收藏夹失败");
  return data.artifacts;
}

export async function saveVibeArtifact(input: {
  title: string;
  layer: ArtifactLayer;
  subject?: string;
  kind?: string;
  terms?: string[];
  steps?: Array<Record<string, unknown> | string>;
  content?: string;
  branch_name?: string;
}): Promise<VibeArtifact> {
  const res = await apiFetch(apiUrl("/api/mastery-paths/vibe/artifacts"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
  const data = await readJson<{ artifact: VibeArtifact }>(res, "保存卡片失败");
  return data.artifact;
}

export async function combineVibeArtifacts(source_ids: string[], title: string): Promise<VibeArtifact> {
  const res = await apiFetch(apiUrl("/api/mastery-paths/vibe/artifacts/combine"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ source_ids, title }),
  });
  const data = await readJson<{ artifact: VibeArtifact }>(res, "组合复习卡失败");
  return data.artifact;
}

export async function extractVibeArtifact(source_id: string, step_indices: number[]): Promise<VibeArtifact> {
  const res = await apiFetch(apiUrl("/api/mastery-paths/vibe/artifacts/extract"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ source_id, step_indices }),
  });
  const data = await readJson<{ artifact: VibeArtifact }>(res, "提取卡片失败");
  return data.artifact;
}

export async function runVibeRetellDiff(input: {
  title: string;
  reference_artifact_id?: string;
  reference_steps?: Array<Record<string, unknown> | string>;
  learner_steps: Array<Record<string, unknown> | string>;
  subject?: string;
  branch_name?: string;
  save_as_l3?: boolean;
}): Promise<{ diff: RetellDiffResult; artifact: VibeArtifact | null }> {
  const res = await apiFetch(apiUrl("/api/mastery-paths/vibe/retell-diff"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
  return readJson(res, "生成复述对比失败");
}
