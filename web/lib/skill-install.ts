import type { StreamEvent } from "@/features/chat/model/protocol";
import { apiFetch, apiUrl, asJsonOrThrow } from "@/lib/api";
import { invalidateSkillsCache } from "@/lib/skills-api";
import { toolResultMetadata } from "@/lib/tool-event";

/**
 * A skill the assistant found in an attachment and offers to install.
 *
 * `propose_skill_install` (see `deeptutor/tools/skill_install.py`) emits it on
 * its tool result. It names the stored attachment; the files themselves are
 * read by the server when the user presses Install.
 */
export interface SkillInstallOffer {
  sessionId: string;
  workspaceId: string;
  attachmentId: string;
  folder: string;
  renameTo: string;
  fallbackDescription: string;
  name: string;
  description: string;
  fileCount: number;
  scriptCount: number;
  skipped: string[];
}

function text(value: unknown): string {
  return typeof value === "string" ? value : "";
}

function count(value: unknown): number {
  return typeof value === "number" && value > 0 ? value : 0;
}

function asOffer(raw: unknown): SkillInstallOffer | null {
  if (!raw || typeof raw !== "object") return null;
  const row = raw as Record<string, unknown>;
  const offer = {
    sessionId: text(row.session_id),
    workspaceId: text(row.workspace_id),
    attachmentId: text(row.attachment_id),
    folder: text(row.folder),
    renameTo: text(row.rename_to),
    fallbackDescription: text(row.fallback_description),
    name: text(row.name),
    description: text(row.description),
    fileCount: count(row.file_count),
    scriptCount: count(row.script_count),
    skipped: Array.isArray(row.skipped) ? row.skipped.map(text).filter(Boolean) : [],
  };
  return offer.sessionId && offer.attachmentId && offer.name ? offer : null;
}

/** Every skill offered in a message. A corrected offer replaces the earlier one. */
export function extractSkillInstallOffers(
  events: StreamEvent[] | undefined,
): SkillInstallOffer[] {
  const offers = new Map<string, SkillInstallOffer>();
  for (const event of events ?? []) {
    if (event.type !== "tool_result") continue;
    const offer = asOffer(toolResultMetadata(event.metadata)?.skill_install);
    if (offer) offers.set(`${offer.attachmentId}/${offer.folder}`, offer);
  }
  return [...offers.values()];
}

/** Install the offered skill. Resolves to "exists" when the name is taken. */
export async function installOfferedSkill(
  offer: SkillInstallOffer,
  replace: boolean,
): Promise<"exists" | { addedToWorkspace: boolean }> {
  const session = encodeURIComponent(offer.sessionId);
  const attachment = encodeURIComponent(offer.attachmentId);
  const workspace = encodeURIComponent(offer.workspaceId);
  const response = await apiFetch(
    apiUrl(
      `/api/sessions/${session}/attachments/${attachment}/skill?dt_workspace=${workspace}`,
    ),
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        folder: offer.folder,
        rename_to: offer.renameTo,
        fallback_description: offer.fallbackDescription,
        replace,
      }),
    },
  );
  if (response.status === 409) return "exists";
  const data = await asJsonOrThrow(response);
  invalidateSkillsCache();
  return { addedToWorkspace: Boolean(data?.added_to_workspace) };
}
