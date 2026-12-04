import type { MultiUserResources } from "./types";

type LlmGrantEntry = Record<string, unknown>;
type AvailableLlmProfiles = MultiUserResources["models"]["llm"];

/**
 * Remove LLM grant entries (or individual model IDs) whose profile/model no
 * longer exists in the admin's current catalog resources.
 */
export function pruneStaleLlmModelGrants(
  llmGrants: LlmGrantEntry[],
  availableProfiles: AvailableLlmProfiles,
): LlmGrantEntry[] {
  const validModelsByProfile = new Map<string, Set<string>>();
  for (const profile of availableProfiles) {
    const modelIds = new Set(
      (profile.models || []).map((model) => model.model_id),
    );
    validModelsByProfile.set(profile.profile_id, modelIds);
  }

  const pruned: LlmGrantEntry[] = [];
  for (const item of llmGrants) {
    const profileId = String(item.profile_id || "");
    const validModels = validModelsByProfile.get(profileId);
    if (!validModels) continue;

    if (Array.isArray(item.model_ids)) {
      const activeIds = item.model_ids.filter(
        (id): id is string => typeof id === "string" && validModels.has(id),
      );
      if (activeIds.length > 0) {
        pruned.push({ ...item, model_ids: activeIds });
      }
    } else if (validModels.size > 0) {
      pruned.push({ ...item });
    }
  }
  return pruned;
}

/**
 * Count granted LLM models, ignoring stale references to models that were
 * deleted from the catalog once `availableProfiles` has loaded.
 */
export function countSelectedLlmModels(
  llmGrants: LlmGrantEntry[],
  availableProfiles?: AvailableLlmProfiles | null,
): number {
  const effectiveGrants = availableProfiles
    ? pruneStaleLlmModelGrants(llmGrants, availableProfiles)
    : llmGrants;
  return effectiveGrants.reduce((total, item) => {
    if (Array.isArray(item.model_ids)) return total + item.model_ids.length;
    return total + 1;
  }, 0);
}
