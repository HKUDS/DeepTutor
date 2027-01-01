"use client";

/** The wizard's last step: exactly what will be created, one edit away. */

import { useTranslation } from "react-i18next";
import type { ToolOptions } from "@/lib/partners-api";
import type { PartnerWizardDraft } from "@/lib/partner-wizard-draft";

export type ReviewStep = "identity" | "soul" | "mind" | "library";

interface Row {
  label: string;
  value: string;
  /** The individual names behind a count. */
  names?: string[];
  step?: ReviewStep;
}

export default function PartnerReview({
  draft,
  toolOptions,
  soulSummary,
  modelSummary,
  backupSummary,
  disabled,
  onEdit,
}: {
  draft: PartnerWizardDraft;
  toolOptions: ToolOptions | null;
  soulSummary: string;
  modelSummary: string;
  backupSummary: string;
  disabled?: boolean;
  onEdit: (step: ReviewStep) => void;
}) {
  const { t } = useTranslation();
  const { assets, tools, workspaceId } = draft;

  // Until edited, a partner gets every system and built-in tool, whether or
  // not the list could be loaded here.
  const toolRow = (
    label: string,
    picked: string[] | undefined,
    available: { name: string }[] | undefined,
  ): Row => {
    if (!picked || (available && picked.length === available.length && picked.length > 0)) {
      return { label, value: t("All"), names: available?.map((tool) => tool.name), step: "mind" };
    }
    return {
      label,
      value: picked.length ? String(picked.length) : t("None"),
      names: picked,
      step: "mind",
    };
  };
  const assetRow = (label: string, kind: keyof typeof assets): Row => ({
    label,
    value: assets[kind].length ? String(assets[kind].length) : t("None"),
    names: assets[kind].map((id) => draft.assetLabels[`${kind}:${id}`] ?? id),
    step: "library",
  });

  const rows: Row[] = [
    { label: t("Name"), value: draft.name.trim() || "—", step: "identity" },
    { label: t("Description"), value: draft.description.trim() || "—", step: "identity" },
    { label: t("Soul"), value: soulSummary, step: "soul" },
    { label: t("Model"), value: modelSummary, step: "mind" },
    { label: t("Backup model"), value: backupSummary, step: "mind" },
    toolRow(t("System tools"), tools?.enabled, toolOptions?.tools),
    toolRow(t("Built-in tools"), tools?.builtin, toolOptions?.builtin_tools),
    toolRow(t("MCP tools"), tools?.mcp ?? [], toolOptions?.mcp_tools),
    { label: t("Memory"), value: t("Always on") },
    {
      label: t("Workspace"),
      value: workspaceId ? draft.workspaceName : t("Partner private workspace"),
      step: "library",
    },
    ...(workspaceId
      ? [{ label: t("Library"), value: t("Live workspace resources"), step: "library" as const }]
      : [
          assetRow(t("Knowledge bases"), "knowledge_bases"),
          assetRow(t("Skills"), "skills"),
          assetRow(t("Notebooks"), "notebooks"),
        ]),
  ];

  const lacks = (name: string) => tools !== null && !tools.builtin.includes(name);
  const copied =
    assets.knowledge_bases.length + assets.skills.length + assets.notebooks.length;

  return (
    <div className="space-y-3">
      <dl className="divide-y divide-[var(--border)] rounded-2xl border border-[var(--border)]">
        {rows.map(({ label, value, names, step }) => (
          <div key={label} className="flex items-baseline gap-4 px-4 py-3">
            <dt className="w-28 shrink-0 text-[12.5px] text-[var(--muted-foreground)]">
              {label}
            </dt>
            <dd className="min-w-0 flex-1 text-[13.5px] text-[var(--foreground)] [overflow-wrap:anywhere]">
              {value}
              {names && names.length > 0 ? (
                <span className="mt-0.5 block text-[12px] text-[var(--muted-foreground)]">
                  {names.join(" · ")}
                </span>
              ) : null}
            </dd>
            {step ? (
              <button
                type="button"
                disabled={disabled}
                onClick={() => onEdit(step)}
                aria-label={`${t("Edit")}: ${label}`}
                className="shrink-0 rounded-md px-1.5 text-[12px] text-[var(--primary)] hover:underline disabled:opacity-40"
              >
                {t("Edit")}
              </button>
            ) : null}
          </div>
        ))}
      </dl>
      {!workspaceId && assets.knowledge_bases.length > 0 && lacks("rag") ? (
        <p className="text-[12.5px] text-[var(--foreground)]">
          {t("Knowledge bases are selected, but the rag tool is off, so this partner can't search them.")}
        </p>
      ) : null}
      {!workspaceId && assets.skills.length > 0 && lacks("read_skill") ? (
        <p className="text-[12.5px] text-[var(--foreground)]">
          {t("Skills are selected, but the read_skill tool is off, so this partner may not be able to open them.")}
        </p>
      ) : null}
      <p className="text-[12.5px] text-[var(--muted-foreground)]">
        {!workspaceId && copied > 0
          ? `${t("Selected items are copied into the partner's private workspace.")} `
          : ""}
        {t("You can connect Feishu, Telegram, Slack and more right after creating.")}
      </p>
    </div>
  );
}
