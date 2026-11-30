import type { GrantPayload, MultiUserResources } from "./types";

type ModelGrantEntry = GrantPayload["models"]["llm"][number];
type AssignableProfiles = MultiUserResources["models"]["llm"];

function entryProfileId(item: ModelGrantEntry): string {
  return String(item.profile_id || item.id || "");
}

function grantedModelIds(
  grant: GrantPayload,
  profileId: string,
): Set<string> {
  const ids = new Set<string>();
  for (const item of grant.models.llm) {
    if (entryProfileId(item) !== profileId) continue;
    if (!Array.isArray(item.model_ids)) continue;
    for (const id of item.model_ids) ids.add(String(id));
  }
  return ids;
}

/**
 * How many assignable models the grant covers. Only models still listed in
 * the admin catalog count, so a model deleted from Settings stops inflating
 * the badge even while its id lingers in the stored grant.
 */
export function countAssignedModels(
  grant: GrantPayload,
  profiles: AssignableProfiles | null | undefined,
): number {
  let total = 0;
  for (const profile of profiles ?? []) {
    const granted = grantedModelIds(grant, profile.profile_id);
    if (granted.size === 0) continue;
    for (const model of profile.models ?? []) {
      if (granted.has(model.model_id)) total += 1;
    }
  }
  return total;
}

/**
 * Drop model grants whose profile or model no longer exists in the admin
 * catalog. Entries without a ``model_ids`` list are kept as long as their
 * profile exists. Without a catalog to compare against (``null``) the grant
 * is returned as-is, so a failed resource fetch never wipes assignments.
 */
export function pruneUnavailableModelGrants(
  grant: GrantPayload,
  profiles: AssignableProfiles | null | undefined,
): GrantPayload {
  if (!profiles) return grant;
  const available = new Map<string, Set<string>>();
  for (const profile of profiles) {
    available.set(
      profile.profile_id,
      new Set((profile.models ?? []).map((model) => model.model_id)),
    );
  }
  const llm: ModelGrantEntry[] = [];
  for (const item of grant.models.llm) {
    const modelIds = available.get(entryProfileId(item));
    if (!modelIds) continue;
    if (!Array.isArray(item.model_ids)) {
      llm.push(item);
      continue;
    }
    const kept = item.model_ids.filter((id) => modelIds.has(String(id)));
    if (kept.length > 0) llm.push({ ...item, model_ids: kept });
  }
  return { ...grant, models: { ...grant.models, llm } };
}
