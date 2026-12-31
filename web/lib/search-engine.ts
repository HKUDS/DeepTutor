import type { CatalogProfile, ProviderOption } from "./model-catalog-types";
import { formatProviderLabel } from "./provider-branding";
import type { ProviderSource } from "./provider-registry";

/**
 * The engine a search configuration is set to use, in the order the backend's
 * `resolve_profile_provider` decides it. An account name such as "Default Search
 * Provider" says nothing about which engine is behind it. This is the configured
 * engine; a failed or incomplete one can still fall back when a search runs.
 */
export function searchEngine(
  profile: CatalogProfile,
  provider: ProviderSource | undefined,
  options: ProviderOption[] | undefined,
  language: string,
): { id: string; label: string } | undefined {
  const override = provider?.source.service_overrides?.search;
  const id =
    (override?.enabled && override.binding) ||
    (profile.provider_ref
      ? provider && (profile.provider_ref.binding || provider.provider)
      : profile.provider);
  if (!id) return undefined;
  const label = options?.find((option) => option.value === id)?.label || id;
  return { id, label: formatProviderLabel(id, label, language) };
}

export function withEngine(name: string, engine?: { label: string }): string {
  return !engine || name.toLowerCase().includes(engine.label.toLowerCase())
    ? name
    : `${name} · ${engine.label}`;
}
