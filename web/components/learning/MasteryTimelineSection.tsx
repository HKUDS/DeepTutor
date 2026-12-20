"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import { AudioLines, BookMarked, Check, Layers, Sparkles, TriangleAlert } from "lucide-react";
import { useTranslation } from "react-i18next";

import { apiFetch, apiUrl } from "@/lib/api";
import {
  KnowledgeTimelinePanel,
  type TimelineCommitItem,
  type TimelineDiffHunk,
} from "@/components/learning/KnowledgeTimelinePanel";
import { useRealtimeStageLauncher } from "@/features/realtime-stage/RealtimeStageContext";
import {
  combineVibeArtifacts,
  listVibeArtifacts,
  type RetellDiffResult,
  type VibeArtifact,
} from "@/features/realtime-stage/vibeApi";

export interface ConstructModelCard {
  model_id: string;
  title: string;
  subject?: string;
  knowledge_id?: string;
  one_sentence?: string;
  recognition_cues?: string[];
  answer_structure?: string[];
  common_traps?: string[];
  status?: string;
}

export interface ConstructGapCard {
  gap_id: string;
  subject?: string;
  knowledge_id?: string;
  observable_problem?: string;
  hypotheses?: Array<{
    hypothesis?: string;
    label?: string;
    confidence?: number;
    status?: string;
  }>;
}

export interface MasteryTimelineSectionProps {
  subject?: string;
  topicTitle?: string;
  limit?: number;
}

type LedgerTab = "models" | "gaps" | "timeline";

function matchesSubject(itemSubject: string | undefined, targetSubject: string | undefined): boolean {
  if (!targetSubject || !targetSubject.trim()) return true;
  const candidate = (itemSubject || "").trim().toLowerCase();
  const target = targetSubject.trim().toLowerCase();
  if (target === "general") return !candidate || candidate === "general";
  if (!candidate || candidate === "general") return false;
  return candidate === target || candidate.includes(target) || target.includes(candidate);
}

function retellDiffFromArtifact(art: VibeArtifact): RetellDiffResult | null {
  const candidates: unknown[] = [];
  if (typeof art.content === "string" && art.content.trim().startsWith("{")) {
    try {
      candidates.push(JSON.parse(art.content));
    } catch {
      // fall back to metadata
    }
  }
  if (art.metadata?.retell_diff) {
    candidates.push(art.metadata.retell_diff);
  }
  for (const raw of candidates) {
    if (!raw || typeof raw !== "object") continue;
    const diff = raw as Partial<RetellDiffResult>;
    if (diff.learner_model && Array.isArray(diff.learner_model.nodes)) {
      return diff as RetellDiffResult;
    }
  }
  return null;
}

export function MasteryTimelineSection({
  subject,
  topicTitle,
  limit = 20,
}: MasteryTimelineSectionProps) {
  const { t } = useTranslation();
  const { isOpen: stageOpen, openRealtimeStage } = useRealtimeStageLauncher();
  const [activeTab, setActiveTab] = useState<LedgerTab>("models");
  const [commits, setCommits] = useState<TimelineCommitItem[]>([]);
  const [models, setModels] = useState<ConstructModelCard[]>([]);
  const [gaps, setGaps] = useState<ConstructGapCard[]>([]);
  const [artifacts, setArtifacts] = useState<VibeArtifact[]>([]);
  const [selectedArtifactIds, setSelectedArtifactIds] = useState<string[]>([]);
  const [combining, setCombining] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [reloadNonce, setReloadNonce] = useState(0);
  const effectiveSubject = (subject || topicTitle || "").trim() || undefined;
  const [prevStageOpen, setPrevStageOpen] = useState(stageOpen);
  const [prevSubject, setPrevSubject] = useState(effectiveSubject);

  // Auto-refresh Space 2 ledger whenever Space 1 live voice studio closes
  if (prevStageOpen !== stageOpen) {
    setPrevStageOpen(stageOpen);
    if (prevStageOpen && !stageOpen) {
      setReloadNonce((n) => n + 1);
    }
  }

  if (prevSubject !== effectiveSubject) {
    setPrevSubject(effectiveSubject);
    setSelectedArtifactIds([]);
  }

  useEffect(() => {
    if (!notice) return undefined;
    const timer = window.setTimeout(() => setNotice(null), 3200);
    return () => window.clearTimeout(timer);
  }, [notice]);

  useEffect(() => {
    let cancelled = false;
    async function loadLedger() {
      try {
        const qs = new URLSearchParams({ limit: String(limit) });
        if (effectiveSubject) qs.set("subject", effectiveSubject);

        const [timelineRes, modelsRes, gapsRes, vibeArts] = await Promise.all([
          apiFetch(apiUrl(`/api/mastery-paths/construct/timeline?${qs.toString()}`)),
          apiFetch(apiUrl("/api/mastery-paths/construct/cards?kind=models")).catch(() => null),
          apiFetch(apiUrl("/api/mastery-paths/construct/cards?kind=gaps")).catch(() => null),
          listVibeArtifacts().catch(() => [] as VibeArtifact[]),
        ]);

        if (cancelled) return;

        if (timelineRes.ok) {
          const data = (await timelineRes.json()) as { commits?: TimelineCommitItem[] };
          setCommits(Array.isArray(data.commits) ? data.commits : []);
          setError(null);
        } else {
          setError(t("Failed to load learning timeline."));
        }

        if (modelsRes?.ok) {
          const data = (await modelsRes.json()) as { cards?: ConstructModelCard[] };
          setModels(Array.isArray(data.cards) ? data.cards : []);
        }
        if (gapsRes?.ok) {
          const data = (await gapsRes.json()) as { cards?: ConstructGapCard[] };
          setGaps(Array.isArray(data.cards) ? data.cards : []);
        }
        setArtifacts(Array.isArray(vibeArts) ? vibeArts : []);
      } catch {
        if (!cancelled) {
          setError(t("Failed to load learning timeline."));
        }
      }
    }
    void loadLedger();
    return () => {
      cancelled = true;
    };
  }, [effectiveSubject, limit, reloadNonce, t]);

  const scopedModels = useMemo(
    () => models.filter((card) => matchesSubject(card.subject, effectiveSubject)),
    [effectiveSubject, models],
  );
  const scopedGaps = useMemo(
    () => gaps.filter((card) => matchesSubject(card.subject, effectiveSubject)),
    [effectiveSubject, gaps],
  );
  const scopedArtifacts = useMemo(
    () => artifacts.filter((art) => matchesSubject(art.subject, effectiveSubject)),
    [artifacts, effectiveSubject],
  );
  const modelArtifacts = useMemo(
    () =>
      scopedArtifacts.filter(
        (art) =>
          art.layer !== "L3_retell" &&
          art.title !== "free_board" &&
          art.title !== "free_whiteboard",
      ),
    [scopedArtifacts],
  );
  const retellArtifacts = useMemo(
    () => scopedArtifacts.filter((art) => art.layer === "L3_retell"),
    [scopedArtifacts],
  );

  const handleInspectDiff = useCallback(
    async (commitId: string): Promise<TimelineDiffHunk[]> => {
      const qs = new URLSearchParams({ commit_id: commitId });
      const res = await apiFetch(
        apiUrl(`/api/mastery-paths/construct/diff?${qs.toString()}`),
      );
      if (!res.ok) return [];
      const data = (await res.json()) as { hunks?: TimelineDiffHunk[] };
      return Array.isArray(data.hunks) ? data.hunks : [];
    },
    [],
  );

  const handleRevertCommit = useCallback(
    async (commitId: string): Promise<void> => {
      try {
        const res = await apiFetch(apiUrl("/api/mastery-paths/construct/revert"), {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            commit_id: commitId,
            reason: "Reverted from knowledge ledger",
          }),
        });
        if (!res.ok) {
          setError(t("Failed to load learning timeline."));
          return;
        }
        setError(null);
        setReloadNonce((n) => n + 1);
      } catch {
        setError(t("Failed to load learning timeline."));
      }
    },
    [t],
  );

  const handleCombineSelected = useCallback(async () => {
    if (selectedArtifactIds.length < 2 || combining) return;
    setCombining(true);
    try {
      await combineVibeArtifacts(
        selectedArtifactIds,
        effectiveSubject ? `${effectiveSubject} · 考前组合复习卡` : "考前组合复习卡",
      );
      setSelectedArtifactIds([]);
      setError(null);
      setNotice("已生成组合复习卡");
      setReloadNonce((n) => n + 1);
    } catch (err) {
      setError(err instanceof Error ? err.message : t("Failed to load learning timeline."));
    } finally {
      setCombining(false);
    }
  }, [combining, effectiveSubject, selectedArtifactIds, t]);

  const totalModelCount = scopedModels.length + modelArtifacts.length;
  const totalGapCount = scopedGaps.length + retellArtifacts.length;

  return (
    <section
      data-testid="knowledge-ledger-section"
      className="dt-panel flex min-w-0 flex-col gap-4 overflow-hidden p-4"
    >
      <div className="flex items-center justify-between gap-2">
        <div>
          <h3 className="text-[13.5px] font-semibold text-[var(--foreground)]">
            {t("Knowledge ledger")}
          </h3>
          {effectiveSubject ? (
            <p className="text-[11px] text-[var(--muted-foreground)]">
              {t("Scoped to {{subject}}", { subject: effectiveSubject })}
            </p>
          ) : null}
        </div>
        {totalModelCount > 0 ? (
          <button
            type="button"
            data-testid="ledger-voice-quiz-button"
            onClick={() => {
              const titles = [
                ...scopedModels.map((m) => m.title),
                ...modelArtifacts.map((a) => a.title),
              ].slice(0, 4);
              openRealtimeStage({
                topic: effectiveSubject || titles[0] || "模型卡抽查",
                subject: effectiveSubject || "general",
                mode: "review",
                initialPrompt: `请针对我的「${titles.join("、")}」模型卡，开始一次 3 分钟语音抽查，先抛第一个检验问题。`,
              });
            }}
            className="inline-flex shrink-0 items-center gap-1 rounded-full bg-[var(--primary)]/12 px-2.5 py-1 text-[11.5px] font-medium text-[var(--primary)] transition-colors hover:bg-[var(--primary)]/20"
          >
            <AudioLines size={12} />
            <span>{t("3-min voice check")}</span>
          </button>
        ) : null}
      </div>

      {/* Segmented tabs: Model Cards | Gaps & Retell | Footprints */}
      <div className="grid min-w-0 grid-cols-3 gap-1 overflow-hidden rounded-xl bg-[var(--muted)]/60 p-1">
        {(
          [
            ["models", BookMarked, t("Model cards"), totalModelCount],
            ["gaps", TriangleAlert, t("Gaps & Retell"), totalGapCount],
            ["timeline", Layers, t("Footprints"), commits.length],
          ] as const
        ).map(([id, Icon, label, count]) => (
          <button
            key={id}
            type="button"
            data-testid={`ledger-tab-${id}`}
            onClick={() => setActiveTab(id)}
            className={`inline-flex min-w-0 items-center justify-center gap-1 overflow-hidden rounded-lg px-1.5 py-1.5 text-[11px] font-medium transition-colors whitespace-nowrap ${
              activeTab === id
                ? "bg-[var(--card)] text-[var(--foreground)] shadow-xs"
                : "text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
            }`}
          >
            <Icon size={11} className="shrink-0" />
            <span className="truncate">{label}</span>
            {count > 0 ? (
              <span className="text-[10px] tabular-nums opacity-70">{count}</span>
            ) : null}
          </button>
        ))}
      </div>

      {notice ? (
        <p className="rounded-lg bg-emerald-500/10 px-3 py-1.5 text-[11.5px] text-emerald-700 dark:text-emerald-300">
          {notice}
        </p>
      ) : null}
      {error ? (
        <p className="text-[11.5px] text-rose-600 dark:text-rose-400">{error}</p>
      ) : null}

      {/* Tab 1: Reusable Model Cards + Whiteboard Artifacts */}
      {activeTab === "models" ? (
        <div className="space-y-2.5" data-testid="ledger-models-list">
          {selectedArtifactIds.length >= 2 ? (
            <button
              type="button"
              disabled={combining}
              onClick={() => void handleCombineSelected()}
              data-testid="combine-artifacts-button"
              className="flex w-full items-center justify-center gap-1.5 rounded-xl bg-[var(--primary)] px-3 py-2 text-[12px] font-medium text-[var(--primary-foreground)] hover:opacity-90 disabled:opacity-50"
            >
              <Sparkles size={13} />
              <span>
                {combining
                  ? t("Combining…")
                  : t("Combine {{count}} cards into review deck", {
                      count: selectedArtifactIds.length,
                    })}
              </span>
            </button>
          ) : null}

          {totalModelCount === 0 ? (
            <p className="rounded-xl border border-dashed border-[var(--border)] px-3.5 py-4 text-center text-[12px] text-[var(--muted-foreground)]">
              {t("Solved model cards and whiteboard snapshots will appear here automatically.")}
            </p>
          ) : (
            <>
              {scopedModels.map((card) => (
                <article
                  key={card.model_id}
                  className="rounded-xl border border-[var(--border)] bg-[var(--background)]/55 p-3"
                >
                  <div className="flex items-start justify-between gap-2">
                    <h4 className="text-[13px] font-semibold text-[var(--foreground)]">
                      {card.title}
                    </h4>
                    <button
                      type="button"
                      onClick={() =>
                        openRealtimeStage({
                          topic: card.title,
                          subject: card.subject || effectiveSubject || "general",
                          kpId: card.knowledge_id,
                          mode: "review",
                          initialPrompt: `请用白板和语音带我重温解题模型「${card.title}」：${card.one_sentence || ""}，并出一道辨析快检题。`,
                        })
                      }
                      className="inline-flex shrink-0 items-center gap-1 rounded-full border border-[var(--border)] px-2 py-0.5 text-[11px] font-medium text-[var(--primary)] hover:bg-[var(--primary)]/10"
                    >
                      <AudioLines size={11} />
                      <span>{t("Quiz me")}</span>
                    </button>
                  </div>
                  {card.one_sentence ? (
                    <p className="mt-1 text-[12px] leading-relaxed text-[var(--muted-foreground)]">
                      {card.one_sentence}
                    </p>
                  ) : null}
                  {card.common_traps && card.common_traps.length > 0 ? (
                    <p className="mt-1.5 text-[11px] text-amber-700 dark:text-amber-300">
                      {t("Common trap")}: {card.common_traps[0]}
                    </p>
                  ) : null}
                </article>
              ))}

              {modelArtifacts.map((art) => {
                const checked = selectedArtifactIds.includes(art.id);
                const hasInteractiveHtml =
                  art.kind === "interactive_sandbox" ||
                  Boolean(art.content && /<html|<!doctype\s+html|<svg/i.test(art.content));
                return (
                  <article
                    key={art.id}
                    className="rounded-xl border border-[var(--border)] bg-[var(--background)]/55 p-3"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <button
                        type="button"
                        onClick={() =>
                          setSelectedArtifactIds((prev) =>
                            prev.includes(art.id)
                              ? prev.filter((id) => id !== art.id)
                              : [...prev, art.id],
                          )
                        }
                        className="flex min-w-0 items-start gap-2 text-left"
                      >
                        <span
                          className={`mt-0.5 inline-flex h-4 w-4 shrink-0 items-center justify-center rounded border ${
                            checked
                              ? "border-[var(--primary)] bg-[var(--primary)] text-[var(--primary-foreground)]"
                              : "border-[var(--border)]"
                          }`}
                        >
                          {checked ? <Check size={10} /> : null}
                        </span>
                        <span className="truncate text-[13px] font-medium text-[var(--foreground)]">
                          {art.title}
                        </span>
                        {hasInteractiveHtml ? (
                          <span className="shrink-0 rounded-full bg-[var(--primary)]/10 px-1.5 py-0.5 text-[10px] font-medium text-[var(--primary)]">
                            {t("Interactive board")}
                          </span>
                        ) : null}
                      </button>
                      <button
                        type="button"
                        onClick={() =>
                          openRealtimeStage({
                            topic: art.title,
                            subject: art.subject || effectiveSubject || "general",
                            mode: "lesson",
                            initialSandboxHtml: hasInteractiveHtml ? art.content : undefined,
                            initialSandboxSceneId: hasInteractiveHtml ? art.id : undefined,
                            initialPrompt: `请结合我沉淀的卡片「${art.title}」在白板上再讲一遍核心思路。`,
                          })
                        }
                        className="inline-flex shrink-0 items-center gap-1 rounded-full border border-[var(--border)] px-2 py-0.5 text-[11px] font-medium text-[var(--primary)] hover:bg-[var(--primary)]/10"
                      >
                        <AudioLines size={11} />
                        <span>{t("Replay")}</span>
                      </button>
                    </div>
                    {art.steps.length > 0 ? (
                      <p className="mt-1.5 line-clamp-2 text-[11.5px] text-[var(--muted-foreground)]">
                        {art.steps
                          .slice(0, 2)
                          .map((s) => (typeof s === "string" ? s : String(s.label || s.text || "")))
                          .filter(Boolean)
                          .join(" → ")}
                      </p>
                    ) : null}
                  </article>
                );
              })}
            </>
          )}
        </div>
      ) : null}

      {/* Tab 2: Differential Diagnosis Gaps & Feynman Retell Dual-Model Comparisons */}
      {activeTab === "gaps" ? (
        <div className="space-y-2.5" data-testid="ledger-gaps-list">
          {totalGapCount === 0 ? (
            <p className="rounded-xl border border-dashed border-[var(--border)] px-3.5 py-4 text-center text-[12px] text-[var(--muted-foreground)]">
              {t("Diagnosed misconceptions and Feynman retell comparisons will appear here.")}
            </p>
          ) : (
            <>
              {scopedGaps.map((gap) => (
                <article
                  key={gap.gap_id}
                  className="rounded-xl border border-rose-500/25 bg-rose-500/[0.04] p-3"
                >
                  <div className="flex items-start justify-between gap-2">
                    <h4 className="text-[12.5px] font-semibold text-[var(--foreground)]">
                      {gap.observable_problem || t("Concept gap")}
                    </h4>
                    <button
                      type="button"
                      onClick={() =>
                        openRealtimeStage({
                          topic: gap.observable_problem || effectiveSubject || "错因纠偏",
                          subject: gap.subject || effectiveSubject || "general",
                          kpId: gap.knowledge_id,
                          mode: "review",
                          initialPrompt: `请针对我的这个易错诊断「${gap.observable_problem || ""}」，用语音和白板帮我辨析并做一次快检。`,
                        })
                      }
                      className="inline-flex shrink-0 items-center gap-1 rounded-full border border-[var(--border)] bg-[var(--card)] px-2 py-0.5 text-[11px] font-medium text-[var(--primary)] hover:bg-[var(--primary)]/10"
                    >
                      <AudioLines size={11} />
                      <span>{t("Fix by voice")}</span>
                    </button>
                  </div>
                  {gap.hypotheses && gap.hypotheses.length > 0 ? (
                    <ul className="mt-1.5 space-y-1 text-[11.5px] text-[var(--muted-foreground)]">
                      {gap.hypotheses.slice(0, 2).map((h, idx) => (
                        <li key={idx} className="truncate">
                          · {h.hypothesis || h.label}
                        </li>
                      ))}
                    </ul>
                  ) : null}
                </article>
              ))}

              {retellArtifacts.map((art) => {
                const diff = retellDiffFromArtifact(art);
                return (
                  <article
                    key={art.id}
                    className="rounded-xl border border-[var(--border)] bg-[var(--background)]/55 p-3"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <h4 className="truncate text-[12.5px] font-semibold text-[var(--foreground)]">
                        {art.title}
                      </h4>
                      <span className="shrink-0 rounded-full bg-[var(--primary)]/10 px-2 py-0.5 text-[10.5px] font-medium text-[var(--primary)]">
                        {t("Retell compare")}
                      </span>
                    </div>
                    {diff ? (
                      <div className="mt-2 grid grid-cols-2 gap-2 text-[11px]">
                        <div className="rounded-lg border border-rose-500/25 bg-rose-500/[0.04] p-2">
                          <div className="font-medium text-[var(--foreground)]">{t("Your model")}</div>
                          <p className="mt-0.5 line-clamp-2 text-[var(--muted-foreground)]">
                            {diff.learner_model.nodes
                              .map((n) => (n.is_empty_box ? "（遗漏）" : n.label))
                              .join(" · ")}
                          </p>
                        </div>
                        <div className="rounded-lg border border-amber-500/30 bg-amber-500/[0.05] p-2">
                          <div className="font-medium text-[var(--foreground)]">{t("Corrected")}</div>
                          <p className="mt-0.5 line-clamp-2 text-[var(--muted-foreground)]">
                            {(diff.corrected_model?.nodes ?? diff.learner_model.nodes)
                              .map((n) => n.expected_label || n.label)
                              .join(" · ")}
                          </p>
                        </div>
                      </div>
                    ) : null}
                  </article>
                );
              })}
            </>
          )}
        </div>
      ) : null}

      {/* Tab 3: Human-Readable Subject-Filtered Footprints */}
      {activeTab === "timeline" ? (
        <KnowledgeTimelinePanel
          commits={commits}
          labels={{
            heading: "",
            emptyState: t("No learning footprints yet for this subject."),
            diffButton: t("Inspect changes"),
            revertButton: t("Undo record"),
          }}
          onInspectDiff={handleInspectDiff}
          onRevertCommit={handleRevertCommit}
        />
      ) : null}
    </section>
  );
}
