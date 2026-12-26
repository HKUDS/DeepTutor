import { apiFetch, apiUrl } from "@/lib/api";
import { EXTENSION_ENDPOINTS } from "@/lib/settings-extensions";

export type ConsultSettings = {
  knowledge_bases: string[];
  consult_partner_id: string | null;
  subagent_consult_budget: number | null;
};

export type ConsultOptions = {
  settings: ConsultSettings;
  agents: Record<string, string>;
  partners: Record<string, string>;
  bounds: [number, number];
  system_budget: number;
};

export async function getChatConsult(): Promise<ConsultOptions> {
  const response = await apiFetch(apiUrl(EXTENSION_ENDPOINTS["chat-consult"]));
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  const data: ConsultOptions = await response.json();
  if (!Array.isArray(data?.settings?.knowledge_bases) || !data.agents ||
      !data.partners || !Array.isArray(data.bounds) || !Number.isInteger(data.system_budget)) {
    throw new Error("Invalid chat consultation settings");
  }
  return data;
}

export function unavailableConsult(options: ConsultOptions, choice = options.settings) {
  const ref = choice.knowledge_bases[0];
  return Boolean(
    (ref && !Object.hasOwn(options.agents, ref)) ||
    (choice.consult_partner_id && !Object.hasOwn(options.partners, choice.consult_partner_id))
  );
}

export type ConsultPreselect =
  | { kind: "none" }
  | { kind: "warning" }
  | { kind: "partner"; partnerId: string }
  | { kind: "knowledge-base"; ref: string };

/**
 * Decide how a fresh chat preselects the configured consult target. Kept in
 * this lazily imported module so the logic stays out of the initial bundle
 * of routes that embed the chat workspace.
 */
export function preselectConsult(
  options: ConsultOptions,
  agents: { ref: string }[],
  sameRef: (a: string, b: string) => boolean,
): ConsultPreselect {
  const choice = options.settings;
  const ref = choice.knowledge_bases[0];
  const agent = ref && agents.find((item) => sameRef(item.ref, ref));
  if (unavailableConsult(options) || (ref && !agent)) return { kind: "warning" };
  if (choice.consult_partner_id)
    return { kind: "partner", partnerId: choice.consult_partner_id };
  if (agent) return { kind: "knowledge-base", ref: agent.ref };
  return { kind: "none" };
}

export function applyConsultPreselect(
  options: ConsultOptions,
  agents: { ref: string }[],
  sameRef: (a: string, b: string) => boolean,
  apply: {
    warning: () => void;
    partner: (partnerId: string) => void;
    knowledgeBase: (ref: string) => void;
  },
): void {
  const preselect = preselectConsult(options, agents, sameRef);
  if (preselect.kind === "warning") apply.warning();
  else if (preselect.kind === "partner") apply.partner(preselect.partnerId);
  else if (preselect.kind === "knowledge-base") apply.knowledgeBase(preselect.ref);
}
