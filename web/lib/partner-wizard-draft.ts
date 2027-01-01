/**
 * An unfinished New partner form, kept in this browser until the partner is
 * created. Every way out of the wizard (the back link, the sidebar, browser
 * Back, a reload, a closed tab) then leads back to the same answers.
 *
 * Scoped to the signed-in account; nothing is stored before it is known.
 */
import type { LLMSelection } from "@/features/chat/model/protocol";
import type { SoulSpec } from "@/lib/partners-api";
import { recoveryPrincipal } from "@/lib/recovery-principal";
import {
  browserStorage,
  dynamicStorageKey,
  type StorageKey,
} from "@/shared/storage";

export interface PartnerWizardDraft {
  name: string;
  description: string;
  face: { emoji: string; color: string; avatar: string };
  language: string;
  soul: SoulSpec;
  selection: LLMSelection | null;
  backupSelection: LLMSelection | null;
  workspaceId: string;
  workspaceName: string;
  assets: { knowledge_bases: string[]; skills: string[]; notebooks: string[] };
  /** Names for the ids in ``assets``, so Review can say what is copied. */
  assetLabels: Record<string, string>;
  /** Skills start preselected once; clearing them must stick afterwards. */
  assetsTouched: boolean;
  /** Null until edited: the partner then follows the defaults. */
  tools: { enabled: string[]; builtin: string[]; mcp: string[] } | null;
  stepIndex: number;
  furthestStep: number;
}

export const EMPTY_PARTNER_DRAFT: PartnerWizardDraft = {
  name: "",
  description: "",
  face: { emoji: "", color: "", avatar: "" },
  language: "",
  soul: { source: "default" },
  selection: null,
  backupSelection: null,
  workspaceId: "",
  workspaceName: "",
  assets: { knowledge_bases: [], skills: [], notebooks: [] },
  assetLabels: {},
  assetsTouched: false,
  tools: null,
  stepIndex: 0,
  furthestStep: 0,
};

const isRecord = (value: unknown): value is Record<string, unknown> =>
  !!value && typeof value === "object" && !Array.isArray(value);
const isNames = (value: unknown): value is string[] =>
  Array.isArray(value) && value.every((item) => typeof item === "string");
const isSelection = (value: unknown) => value === null || isRecord(value);
const isStep = (value: unknown) =>
  Number.isInteger(value) && (value as number) >= 0 && (value as number) <= 4;

function isPartnerDraft(value: unknown): value is PartnerWizardDraft {
  if (!isRecord(value)) return false;
  const { face, soul, assets, tools } = value;
  return (
    ["name", "description", "language", "workspaceId", "workspaceName"].every(
      (key) => typeof value[key] === "string",
    ) &&
    isRecord(face) &&
    [face.emoji, face.color, face.avatar].every((v) => typeof v === "string") &&
    isRecord(soul) &&
    ["default", "library", "persona", "custom"].includes(String(soul.source)) &&
    isSelection(value.selection) &&
    isSelection(value.backupSelection) &&
    isRecord(assets) &&
    [assets.knowledge_bases, assets.skills, assets.notebooks].every(isNames) &&
    isRecord(value.assetLabels) &&
    typeof value.assetsTouched === "boolean" &&
    (tools === null ||
      (isRecord(tools) &&
        [tools.enabled, tools.builtin, tools.mcp].every(isNames))) &&
    isStep(value.stepIndex) &&
    isStep(value.furthestStep)
  );
}

/** Whose draft this is, or null while the account is still unknown. */
export function partnerDraftScope(): string | null {
  const principal = recoveryPrincipal();
  return principal === null ? null : encodeURIComponent(principal);
}

const draftKey = (scope: string): StorageKey<PartnerWizardDraft | null> =>
  dynamicStorageKey(
    {
      scope: "local",
      version: 1,
      fallback: null,
      validate: (value): value is PartnerWizardDraft | null =>
        isPartnerDraft(value),
    },
    `partner-wizard-draft:${scope}`,
  );

/** Moving between steps is not input, so an untouched form stays empty. */
export function isEmptyPartnerDraft(draft: PartnerWizardDraft): boolean {
  const { name, description, ...rest } = draft;
  const { name: _n, description: _d, ...blank } = EMPTY_PARTNER_DRAFT;
  const position = { stepIndex: 0, furthestStep: 0 };
  return (
    !name.trim() &&
    !description.trim() &&
    JSON.stringify({ ...rest, ...position }) === JSON.stringify(blank)
  );
}

export function readPartnerDraft(scope: string): PartnerWizardDraft | null {
  return browserStorage.read(draftKey(scope));
}

/** False when the browser refused to keep it (storage full or blocked). */
export function writePartnerDraft(
  scope: string,
  draft: PartnerWizardDraft,
): boolean {
  return isEmptyPartnerDraft(draft)
    ? browserStorage.remove(draftKey(scope))
    : browserStorage.write(draftKey(scope), draft);
}

export function clearPartnerDraft(scope: string): void {
  browserStorage.remove(draftKey(scope));
}
