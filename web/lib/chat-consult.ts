import { apiFetch, apiUrl } from "@/lib/api";
import { EXTENSION_ENDPOINTS } from "@/lib/settings-extensions";

export type ConsultSettings = {
  knowledge_bases: string[];
  consult_partner_id: string | null;
  subagent_consult_budget: number | null;
};

export type ConsultOptions = {
  settings: ConsultSettings;
  persona?: string | null;
  persona_available?: boolean;
  agents: Record<string, string>;
  partners: Record<string, string>;
  bounds: [number, number];
  system_budget: number;
};

export async function getChatConsult(workspaceId?: string): Promise<ConsultOptions> {
  // An empty ID denotes General. Omit the parameter for account settings.
  const query = workspaceId === undefined ? "" : `?workspace_id=${encodeURIComponent(workspaceId)}`;
  const response = await apiFetch(apiUrl(EXTENSION_ENDPOINTS["chat-consult"] + query));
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
