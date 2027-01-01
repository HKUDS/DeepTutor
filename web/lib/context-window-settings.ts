import type { CatalogModel, Discovery, ProviderServiceOverrides } from "./model-catalog-types";

export function hasManualWindow(model: CatalogModel): boolean {
  return (
    Number(model.context_window || model.context_window_tokens) > 0 &&
    (!model.context_window_source || model.context_window_source === "manual")
  );
}

export function clearWindow(model: CatalogModel) {
  delete model.context_window;
  delete model.context_window_tokens;
  delete model.context_window_source;
  delete model.context_window_detected_at;
}

/** Only exact deployment IDs from this provider's own successful listing. */
export function discoveredWindow(
  model: string,
  provider: { discovery?: Discovery; service_overrides?: ProviderServiceOverrides },
): Partial<CatalogModel> {
  const { discovery, service_overrides } = provider;
  const override = service_overrides?.llm;
  if (
    discovery?.status !== "connected" ||
    (override?.enabled && (override.base_url || override.binding))
  ) return {};
  const value = discovery.models.find((item) => item.id === model)?.context_window;
  if (!value || !Number.isSafeInteger(value) || value < 1) return {};
  return {
    context_window: String(value),
    context_window_source: "metadata",
    context_window_detected_at: discovery.checked_at,
  };
}
