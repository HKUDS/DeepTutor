"use client";

/**
 * New-partner wizard: five full-page steps —
 * Identity → Soul → Mind (model + tools) → Library (assets) → Review.
 * One decision per screen; channels are connected after creation on the
 * partner's Channels tab.
 */

import { PageContainer, PageHeader } from '@/components/layout/FeaturePage'
import { useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ArrowLeft, ArrowRight, Check, Loader2, Sparkles } from "lucide-react";
import { useTranslation } from "react-i18next";
import {
  listLLMOptions,
  sameLLMSelection,
  type LLMOption,
} from "@/lib/llm-options";
import type { LLMSelection } from "@/features/chat/model/protocol";
import {
  createPartner,
  getToolOptions,
  type ToolOptions,
} from "@/lib/partners-api";
import AssetPicker from "@/components/partners/AssetPicker";
import PartnerReview from "@/components/partners/PartnerReview";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import {
  EMPTY_PARTNER_DRAFT,
  clearPartnerDraft,
  isEmptyPartnerDraft,
  partnerDraftScope,
  readPartnerDraft,
  writePartnerDraft,
  type PartnerWizardDraft,
} from "@/lib/partner-wizard-draft";
import { RECOVERY_PRINCIPAL_CHANGED } from "@/lib/recovery-principal";
import PartnerWorkspacePicker from "@/components/partners/PartnerWorkspacePicker";
import FaceEditor from "@/components/partners/FaceEditor";
import PartnerModelPicker from "@/components/partners/PartnerModelPicker";
import PartnerModelSelect from "@/components/partners/PartnerModelSelect";
import PartnerReplyLanguageSelect from "@/components/partners/PartnerReplyLanguageSelect";
import SoulPicker from "@/components/partners/SoulPicker";
import ToolPicker from "@/components/partners/ToolPicker";

type StepKey = "identity" | "soul" | "mind" | "library" | "review";

function subscribeDraftScope(onChange: () => void) {
  window.addEventListener(RECOVERY_PRINCIPAL_CHANGED, onChange);
  return () => window.removeEventListener(RECOVERY_PRINCIPAL_CHANGED, onChange);
}

export default function NewPartnerPage() {
  const router = useRouter();
  const { t } = useTranslation();

  const steps: { key: StepKey; label: string }[] = [
    { key: "identity", label: t("Identity") },
    { key: "soul", label: t("Soul") },
    { key: "mind", label: t("Mind") },
    { key: "library", label: t("Library") },
    { key: "review", label: t("Review") },
  ];

  // ── form state, saved in this browser as it changes ───────────
  const scope = useSyncExternalStore(
    subscribeDraftScope,
    partnerDraftScope,
    () => null,
  );
  const [draft, setDraft] = useState<PartnerWizardDraft>(EMPTY_PARTNER_DRAFT);
  const [draftOwner, setDraftOwner] = useState<string | null>(null);
  const [draftNotice, setDraftNotice] = useState<
    "restored" | "saved" | "unsaved" | null
  >(null);
  const [confirmingDiscard, setConfirmingDiscard] = useState(false);
  if (scope && scope !== draftOwner) {
    setDraftOwner(scope);
    // Input typed before the account was known is newer than the saved draft;
    // input belonging to another account is not this one's to keep.
    if (draftOwner || isEmptyPartnerDraft(draft)) {
      const saved = readPartnerDraft(scope);
      setDraft(saved ?? EMPTY_PARTNER_DRAFT);
      setDraftNotice(saved ? "restored" : null);
    }
  }
  // An avatar or the skill list can land after more typing; merge into the
  // newest draft, not the one its handler was created with.
  const latestDraft = useRef(draft);
  useEffect(() => {
    latestDraft.current = draft;
  }, [draft]);
  const updateDraft = (patch: Partial<PartnerWizardDraft>) => {
    const next = { ...latestDraft.current, ...patch };
    latestDraft.current = next;
    setDraft(next);
    const kept = scope !== null && writePartnerDraft(scope, next);
    if (isEmptyPartnerDraft(next)) setDraftNotice(null);
    else if (!kept) setDraftNotice("unsaved");
    else if (draftNotice !== "restored") setDraftNotice("saved");
  };
  const discardDraft = () => {
    if (scope) clearPartnerDraft(scope);
    setDraft(EMPTY_PARTNER_DRAFT);
    setDraftNotice(null);
    setConfirmingDiscard(false);
  };
  // Only a draft the browser refused to keep is lost by closing the tab.
  useEffect(() => {
    if (draftNotice !== "unsaved") return;
    const warn = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [draftNotice]);

  const {
    name,
    description,
    face,
    language,
    soul,
    selection,
    backupSelection,
    workspaceId,
    assets,
    stepIndex,
    furthestStep,
  } = draft;
  const step = steps[stepIndex].key;

  const [llmOptions, setLLMOptions] = useState<LLMOption[]>([]);
  const [activeLLMDefault, setActiveLLMDefault] = useState<LLMSelection | null>(
    null,
  );
  const [llmLoading, setLLMLoading] = useState(true);
  const [llmError, setLLMError] = useState(false);

  const [toolOptions, setToolOptions] = useState<ToolOptions | null>(null);
  // Untouched means everything except MCP: those tools reach host-side
  // capabilities, so a new partner gets them only by an explicit pick here.
  const tools = draft.tools ?? {
    enabled: toolOptions?.tools.map((tool) => tool.name) ?? [],
    builtin: toolOptions?.builtin_tools.map((tool) => tool.name) ?? [],
    mcp: [],
  };

  const [creating, setCreating] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    void (async () => {
      try {
        const payload = await listLLMOptions();
        setLLMOptions(payload.options);
        setActiveLLMDefault(payload.active);
      } catch {
        setLLMError(true);
      } finally {
        setLLMLoading(false);
      }
    })();
    void getToolOptions()
      .then(setToolOptions)
      .catch(() => {});
  }, []);

  const canContinue = step !== "identity" || Boolean(name.trim());

  const goTo = (index: number) => {
    const next = Math.min(Math.max(index, 0), steps.length - 1);
    updateDraft({
      stepIndex: next,
      furthestStep: Math.max(furthestStep, next),
    });
  };
  const goNext = () => {
    if (!canContinue) return;
    goTo(stepIndex + 1);
  };

  const submit = async () => {
    if (!name.trim()) return;
    setCreating(true);
    setError("");
    try {
      const result = await createPartner({
        name: name.trim(),
        description: description.trim() || undefined,
        soul,
        llm_selection: selection,
        backup_llm_selection: backupSelection,
        language: language || undefined,
        emoji: face.emoji || undefined,
        color: face.color || undefined,
        avatar: face.avatar || undefined,
        // Untouched = default-everything → persist as null so newly
        // configured tools are picked up automatically later.
        enabled_tools: draft.tools?.enabled ?? null,
        builtin_tools: draft.tools?.builtin ?? null,
        // Never null for MCP: the list stays explicit so a server configured
        // later is not silently inherited by this partner.
        mcp_tools: tools.mcp,
        workspace_id: workspaceId,
        assets: workspaceId ? undefined : assets,
        start: true,
      });
      if (scope) clearPartnerDraft(scope);
      // Land in the chat tab — the partner is ready to talk to right away
      // (any provisioning misses are visible on the Configure tab's library).
      router.push(`/partners/${result.partner_id}`);
    } catch (e) {
      setError(e instanceof Error ? e.message : t("Create failed"));
      setCreating(false);
    }
  };

  // ── review summary helpers ────────────────────────────────────
  const soulSummary = useMemo(() => {
    switch (soul.source) {
      case "library":
        return `${t("Soul library")} · ${soul.id ?? ""}`;
      case "persona":
        return `${t("Clone a persona")} · ${soul.id ?? ""}`;
      case "custom":
        return t("Write your own");
      default:
        return t("Default soul");
    }
  }, [soul, t]);

  const describeSelection = useMemo(
    () =>
      (candidate: LLMSelection | null, noneText: string): string => {
        if (!candidate) return noneText;
        const option = llmOptions.find((opt) =>
          sameLLMSelection(opt, candidate),
        );
        return option ? option.model_name || option.model : candidate.model_id;
      },
    [llmOptions],
  );
  const modelSummary = describeSelection(selection, t("System default"));
  const backupSummary = describeSelection(backupSelection, t("No backup"));

  const stepTitle: Record<StepKey, { title: string; subtitle: string }> = {
    identity: {
      title: t("Who is this partner?"),
      subtitle: t("A name and a face — everything else can change later."),
    },
    soul: {
      title: t("Give it a soul"),
      subtitle: t(
        "Who this partner is. Start from a template, clone a chat persona, or write it yourself.",
      ),
    },
    mind: {
      title: t("Shape its mind"),
      subtitle: t("The model it thinks with and the tools it may use."),
    },
    library: {
      title: t("Hand over some knowledge"),
      subtitle: t(
        "Choose a shared workspace or copy resources into a private workspace.",
      ),
    },
    review: {
      title: t("Ready to meet {{name}}?", {
        name: name.trim() || t("your partner"),
      }),
      subtitle: t("Almost there — check the essentials before creating."),
    },
  };

  return (
    <div className="flex h-full flex-col">
      {/* Top bar: back link + step indicator */}
      <div className="flex items-center justify-between gap-x-4 px-6 pt-5">
        <Link
          href="/partners"
          data-bar-shows
          className="inline-flex items-center gap-1.5 text-[13px] text-[var(--muted-foreground)] transition-colors hover:text-[var(--foreground)]"
        >
          <ArrowLeft className="h-4 w-4" />
          {t("Partners")}
        </Link>
        <ol className="flex items-center gap-1.5">
          {steps.map(({ key, label }, index) => {
            const stateClass =
              index === stepIndex
                ? "border-[var(--primary)] bg-[var(--primary)] text-[var(--primary-foreground)]"
                : index < stepIndex
                  ? "border-[var(--primary)] text-[var(--primary)]"
                  : "border-[var(--border)] text-[var(--muted-foreground)]";
            return (
              <li key={key} className="flex items-center gap-1.5">
                {index > 0 && (
                  <span
                    className={`h-px w-5 transition-colors ${
                      index <= stepIndex
                        ? "bg-[var(--primary)]/40"
                        : "bg-[var(--border)]"
                    }`}
                  />
                )}
                <button
                  type="button"
                  disabled={creating || index > furthestStep || (index > 0 && !name.trim())}
                  onClick={() => goTo(index)}
                  className="group flex items-center gap-1.5 disabled:cursor-default"
                  aria-label={label}
                >
                  <span
                    className={`flex h-6 w-6 items-center justify-center rounded-full border text-[11px] font-semibold transition-all duration-200 group-enabled:group-hover:scale-105 ${stateClass}`}
                  >
                    {index < stepIndex ? (
                      <Check className="h-3.5 w-3.5" strokeWidth={3} />
                    ) : (
                      index + 1
                    )}
                  </span>
                  <span
                    className={`hidden text-[12.5px] transition-colors sm:block ${
                      index === stepIndex
                        ? "font-medium text-[var(--foreground)]"
                        : "text-[var(--muted-foreground)] group-enabled:group-hover:text-[var(--foreground)]"
                    }`}
                  >
                    {label}
                  </span>
                </button>
              </li>
            );
          })}
        </ol>
        <span className="w-16" />
      </div>
      {/* Always takes its line, so the form doesn't jump on the first keystroke. */}
      <div className="flex min-h-[34px] items-center justify-center px-6 pt-3 text-center text-[12px] text-[var(--muted-foreground)]">
        {draftNotice === "saved" ? (
          <span>{t("Draft saved")}</span>
        ) : draftNotice === "restored" ? (
          <div role="status" className="flex flex-wrap items-center justify-center gap-x-2">
            {t("Draft restored")}
            <button
              type="button"
              disabled={creating}
              onClick={() => setConfirmingDiscard(true)}
              className="rounded-md px-1.5 py-0.5 font-medium underline-offset-2 hover:text-[var(--foreground)] hover:underline disabled:opacity-40"
            >
              {t("Start over")}
            </button>
          </div>
        ) : draftNotice === "unsaved" ? (
          <p role="alert" className="text-[var(--destructive)]">
            {t("This browser could not save the draft. It will be lost if you leave this page.")}
          </p>
        ) : null}
      </div>
      <ConfirmDialog
        open={confirmingDiscard}
        title={t("Discard this draft?")}
        confirmLabel={t("Start over")}
        tone="danger"
        onConfirm={discardDraft}
        onCancel={() => setConfirmingDiscard(false)}
      >
        {t("This clears what you entered and cannot be undone.")}
      </ConfirmDialog>

      {/* Step body */}
      <div className="min-h-0 flex-1 overflow-y-auto">
        <PageContainer key={step} className="animate-fade-in">
          <div className="mx-auto w-full max-w-2xl">
            <PageHeader title={stepTitle[step].title} description={stepTitle[step].subtitle} />

          {step === "identity" && (
            <div className="space-y-5">
              <div>
                <label className="mb-1.5 block text-[13px] font-medium">
                  {t("Name")}
                </label>
                <input
                  value={name}
                  onChange={(e) => updateDraft({ name: e.target.value })}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") goNext();
                  }}
                  placeholder={t("e.g. Ada")}
                  autoFocus
                  className="w-full rounded-xl border border-[var(--border)] bg-transparent px-3.5 py-2.5 text-[14px] outline-none transition-colors focus:border-[var(--ring)]"
                />
              </div>
              <div>
                <label className="mb-1.5 block text-[13px] font-medium">
                  {t("Description")}
                </label>
                <input
                  value={description}
                  onChange={(e) => updateDraft({ description: e.target.value })}
                  placeholder={t("What is this partner for?")}
                  className="w-full rounded-xl border border-[var(--border)] bg-transparent px-3.5 py-2.5 text-[14px] outline-none transition-colors focus:border-[var(--ring)]"
                />
              </div>
              <div>
                <label className="mb-2 block text-[13px] font-medium">
                  {t("Face")}
                </label>
                <FaceEditor name={name} value={face} onChange={(next) => updateDraft({ face: next })} />
              </div>
              <div>
                <label className="mb-1.5 block text-[13px] font-medium">
                  {t("Reply language")}
                </label>
                <PartnerReplyLanguageSelect
                  value={language}
                  onChange={(next) => updateDraft({ language: next })}
                  className="w-48 rounded-xl border border-[var(--border)] bg-transparent px-3 py-2 text-[14px] outline-none transition-colors focus:border-[var(--ring)]"
                />
              </div>
            </div>
          )}

          {step === "soul" && <SoulPicker value={soul} onChange={(next) => updateDraft({ soul: next })} />}

          {step === "mind" && (
            <div className="space-y-6">
              <div>
                <h3 className="mb-2 text-[13px] font-medium text-[var(--muted-foreground)]">
                  {t("Primary model")}
                </h3>
                <PartnerModelPicker
                  options={llmOptions}
                  activeDefault={activeLLMDefault}
                  value={selection}
                  loading={llmLoading}
                  error={llmError}
                  onChange={(next) => updateDraft({ selection: next })}
                />
              </div>
              <div>
                <h3 className="mb-2 text-[13px] font-medium text-[var(--muted-foreground)]">
                  {t("Backup model")}
                </h3>
                <PartnerModelSelect
                  options={llmOptions}
                  activeDefault={activeLLMDefault}
                  value={backupSelection}
                  loading={llmLoading}
                  error={llmError}
                  noneLabel={t("No backup")}
                  noneDetail={t("Failed turns are not retried.")}
                  onChange={(next) => updateDraft({ backupSelection: next })}
                />
              </div>
              <ToolPicker
                options={toolOptions}
                enabledTools={tools.enabled}
                builtinTools={tools.builtin}
                mcpTools={tools.mcp}
                onChangeEnabledTools={(enabled) =>
                  updateDraft({ tools: { ...tools, enabled } })
                }
                onChangeBuiltinTools={(builtin) =>
                  updateDraft({ tools: { ...tools, builtin } })
                }
                onChangeMcpTools={(mcp) =>
                  updateDraft({ tools: { ...tools, mcp } })
                }
              />
            </div>
          )}

          {step === "library" && (
            <div className="space-y-6">
              <PartnerWorkspacePicker
                value={workspaceId}
                onChange={(id, label) => {
                  updateDraft({ workspaceId: id, workspaceName: label });
                }}
              />
              {!workspaceId && (
                <AssetPicker
                  value={assets}
                  onChange={(next, labels) =>
                    updateDraft({
                      assets: next,
                      assetLabels: { ...draft.assetLabels, ...labels },
                      assetsTouched: true,
                    })
                  }
                  preselectAllSkills={!draft.assetsTouched}
                />
              )}
            </div>
          )}

          {step === "review" && (
            <div className="space-y-3">
              <PartnerReview
                draft={draft}
                toolOptions={toolOptions}
                soulSummary={soulSummary}
                modelSummary={modelSummary}
                backupSummary={backupSummary}
                disabled={creating}
                onEdit={(target) =>
                  goTo(steps.findIndex(({ key }) => key === target))
                }
              />
              {error && (
                <p className="rounded-lg border border-[var(--destructive)] bg-[var(--secondary)] px-3 py-2 text-[13px] text-[var(--destructive)]">
                  {error}
                </p>
              )}
            </div>
          )}
          </div>
        </PageContainer>
      </div>

      {/* Footer actions */}
      <div className="border-t border-[var(--border)]">
        <PageContainer spacing="toolbar">
        <div className="mx-auto flex w-full max-w-2xl items-center justify-between">
          <button
            type="button"
            onClick={() => goTo(stepIndex - 1)}
            disabled={creating || stepIndex === 0}
            className="inline-flex items-center gap-1.5 rounded-xl px-3 py-2 text-[13.5px] text-[var(--muted-foreground)] transition-colors hover:text-[var(--foreground)] disabled:invisible"
          >
            <ArrowLeft className="h-4 w-4" />
            {t("Back")}
          </button>
          {step === "review" ? (
            <button
              type="button"
              onClick={() => void submit()}
              disabled={creating || !name.trim()}
              className="inline-flex items-center gap-2 rounded-xl bg-[var(--primary)] px-5 py-2.5 text-[13.5px] font-medium text-[var(--primary-foreground)] shadow-sm transition-all duration-150 hover:opacity-90 active:scale-[0.98] disabled:opacity-40"
            >
              {creating ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : (
                <Sparkles className="h-4 w-4" />
              )}
              {t("Create partner")}
            </button>
          ) : (
            <button
              type="button"
              onClick={goNext}
              disabled={!canContinue}
              className="inline-flex items-center gap-2 rounded-xl bg-[var(--primary)] px-5 py-2.5 text-[13.5px] font-medium text-[var(--primary-foreground)] shadow-sm transition-all duration-150 hover:opacity-90 active:scale-[0.98] disabled:opacity-40"
            >
              {t("Continue")}
              <ArrowRight className="h-4 w-4" />
            </button>
          )}
        </div>
        </PageContainer>
      </div>
    </div>
  );
}
