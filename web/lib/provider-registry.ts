import type {
  ProviderRef,
  Catalog,
  CatalogConnection,
  CatalogModel,
  CatalogProfile,
  CatalogService,
  ConnectionTarget,
  ProviderOption,
  ServiceName,
  TaskChoiceMode,
} from "./model-catalog-types";
export type { ProviderRef, Discovery } from "./model-catalog-types";

export type ProviderSource = {
  id: string;
  ref: ProviderRef;
  name: string;
  provider: string;
  source: CatalogConnection | CatalogProfile;
  service?: ServiceName;
};
export type RegistryEdit = {
  kind: "provider" | "model" | "default" | "task_choice";
  task?: {
    /**
     * Which choice this edit is. Absent means the global task model; otherwise
     * a `TaskKind` from the settings payload, and `"global"` clears that task's
     * own model so it follows the global one again.
     */
    task_kind?: string;
    mode?: TaskChoiceMode | "global";
    selection?: CatalogService["selection"];
    active_profile_id?: string | null;
    active_model_id?: string | null;
  };
  ref?: ProviderRef;
  fields?: Record<string, unknown>;
  service?: ServiceName;
  profile_id?: string;
  model_id?: string;
  model?: CatalogModel;
  /** Several models for one profile, saved together. */
  models?: CatalogModel[];
  /** The new model (or search profile) to switch to; without it the default stays. */
  default_id?: string;
  config?: Partial<CatalogProfile>;
  delete?: boolean;
  /** Provider deletion only: also remove the models that use it. */
  cascade?: boolean;
};
export const REGISTRY_SERVICES: ServiceName[] = [
  "llm",
  "task",
  "embedding",
  "search",
  "tts",
  "stt",
  "imagegen",
  "videogen",
];
export const SERVICE_TITLES: Record<ServiceName, string> = {
  llm: "Language models",
  task: "Task model",
  embedding: "Embedding models",
  search: "Search",
  tts: "Text-to-Speech",
  stt: "Speech-to-Text",
  imagegen: "Image Generation",
  videogen: "Video Generation",
};
export function providerIdentity(ref: ProviderRef): string {
  return ref.connection_id
    ? `connection:${ref.connection_id}`
    : `${ref.service}:${ref.profile_id}`;
}
export function providerRegistry(catalog: Catalog): ProviderSource[] {
  const result: ProviderSource[] = (catalog.connections ?? []).map(
    (source) => ({
      id: `connection:${source.id}`,
      ref: { connection_id: source.id },
      name: source.name,
      provider: source.provider,
      source,
    }),
  );
  for (const service of REGISTRY_SERVICES)
    for (const source of catalog.services[service].profiles) {
      if (
        source.provider_ref ||
        (source.connection_id &&
          result.some((p) => p.ref.connection_id === source.connection_id))
      )
        continue;
      result.push({
        id: `${service}:${source.id}`,
        ref: { service, profile_id: source.id },
        name: source.name,
        provider: source.binding || source.provider || "custom",
        source,
        service,
      });
    }
  return result;
}
export function modelProviderRef(
  service: ServiceName,
  profile: CatalogProfile,
  model?: CatalogModel | null,
): ProviderRef {
  return (
    model?.provider_ref ||
    profile.provider_ref ||
    (profile.connection_id
      ? { connection_id: profile.connection_id }
      : { service, profile_id: profile.id })
  );
}
/** A model linked to another provider uses that provider's protocol and binding. */
export function modelEndpoint(
  catalog: Catalog,
  service: ServiceName,
  profile: CatalogProfile,
  model?: CatalogModel | null,
) {
  const provider = modelProvider(catalog, service, profile, model);
  const ref = modelProviderRef(service, profile, model);
  const usesProfileProvider = providerIdentity(ref) === providerIdentity(modelProviderRef(service, profile));
  const override = provider?.source.service_overrides?.[service];
  const binding = (override?.enabled && override.binding) || ref.binding || provider?.provider || profile.binding || "custom";
  const protocol = (item?: ProviderSource["source"]) =>
    item?.api_format || (item?.wire_api === "responses" ? "openai_responses" :
      item?.wire_api === "chat_completions" ? "openai_chat" : "auto");
  const own = usesProfileProvider ? protocol(profile) : "auto";
  return { provider, binding, usesProfileProvider, protocol: own === "auto" ? protocol(provider?.source) : own };
}

export function modelProvider(
  catalog: Catalog,
  service: ServiceName,
  profile: CatalogProfile,
  model?: CatalogModel | null,
): ProviderSource | undefined {
  const id = providerIdentity(modelProviderRef(service, profile, model));
  return providerRegistry(catalog).find((p) => p.id === id);
}
export type RegistryModelRow = {
  key: string;
  service: ServiceName;
  profile: CatalogProfile;
  model: CatalogModel | null;
};
export function flattenModels(
  catalog: Catalog,
  services: ServiceName[],
): RegistryModelRow[] {
  const result: RegistryModelRow[] = [];
  for (const service of services)
    for (const profile of catalog.services[service].profiles) {
      if (profile.provider_only) continue;
      if (service === "search")
        result.push({
          key: `${service}:${profile.id}`,
          service,
          profile,
          model: null,
        });
      else
        for (const model of profile.models)
          result.push({
            key: `${service}:${profile.id}:${model.id}`,
            service,
            profile,
            model,
          });
    }
  return result;
}
export function providerModels(
  catalog: Catalog,
  sourceId: string,
): RegistryModelRow[] {
  return flattenModels(catalog, REGISTRY_SERVICES).filter(
    (item) =>
      providerIdentity(
        modelProviderRef(item.service, item.profile, item.model),
      ) === sourceId,
  );
}
export const PROVIDER_SERVICES: ServiceName[] = ["llm", "embedding", "tts", "stt", "imagegen", "videogen", "search"];

const RELAY_SERVICES: ServiceName[] = ["embedding", "tts", "stt", "imagegen"];

export function providerServiceSupport(
  source: ProviderSource, service: ServiceName,
  targets: ConnectionTarget[], providers: Record<ServiceName, ProviderOption[]>,
): { enabled: boolean; evidence: "manual" | "detected" | "builtin" | "unknown" } {
  const kind = service === "task" ? "llm" : service;
  const override = source.source.service_overrides?.[kind];
  if (override) return { enabled: override.enabled, evidence: "manual" };
  const discovery = source.source.discovery;
  const detected = discovery?.status === "connected" && (
    discovery.capabilities?.some(c => c.category === kind && c.evidence === "metadata") ||
    // A relay that lists such a model serves it over the shared OpenAI-style API.
    // Video has no shared API, so a listed name alone promises nothing there.
    (RELAY_SERVICES.includes(kind) && discovery.models.some(m => m.services?.includes(kind)))
  );
  const known = Boolean((source.provider !== "custom" && targets.find(t => t.provider === source.provider)?.services[kind]) ||
    providers[kind]?.some(p => p.value === source.provider && (source.provider !== "custom" || kind === "llm") && p.value !== "none" && p.status !== "deprecated") || (source.service === "task" ? "llm" : source.service) === kind);
  // Search has no general-purpose compatibility protocol.
  return { enabled: known || Boolean(detected && kind !== "search"), evidence: detected ? "detected" : known ? "builtin" : "unknown" };
}

export function providerAdapter(
  source: ProviderSource,
  service: ServiceName,
  targets: ConnectionTarget[],
  providers: Record<ServiceName, ProviderOption[]>,
) {
  const kind = service === "task" ? "llm" : service;
  const override = source.source.service_overrides?.[kind];
  const vendor = targets.find((t) => t.provider === source.provider);
  const target = vendor?.services[kind];
  const exact = providers[service]?.find((p) => p.value === source.provider);
  // `custom` is the generic OpenAI-compatible binding; every service but search
  // has one, so an unrecognized vendor still resolves through it. Search has no
  // generic adapter, so it keeps the vendor's own name and gets rejected by name
  // rather than masquerading as an OpenAI-compatible search engine.
  const binding =
    (override?.enabled && override.binding) ||
    target?.provider ||
    exact?.value ||
    (service === "llm" ||
    service === "task" ||
    service === "search" ||
    source.service === service
      ? source.provider
      : "custom");
  // Served through the shared API, so it lives beside the vendor's chat endpoint.
  const root = binding === "custom" ? (vendor?.default_base_url ?? "").replace(/\/+$/, "") : "";
  return {
    ...source.ref,
    binding,
    default_base_url:
      (override?.enabled && override.base_url) ||
      target?.base_url ||
      exact?.base_url ||
      (root && kind === "embedding" ? `${root}/embeddings` : root),
  };
}
export function providerProbeInput(source: ProviderSource, fallbackUrl = "") {
  const s = source.source;
  return {
    ...source.ref,
    binding: source.provider,
    base_url: s.base_url || fallbackUrl,
    api_key: s.api_key,
    api_version: s.api_version,
    api_format: s.api_format || "auto",
    extra_headers: s.extra_headers,
    proxy: s.proxy || "",
    service: source.service || (s as CatalogConnection).source_service || "llm",
    ...("credentials_from" in s ? { credentials_from: s.credentials_from } : {}),
  };
}
export function updateProvider(
  catalog: Catalog,
  ref: ProviderRef,
  field: string,
  value: unknown,
): void {
  const source = providerRegistry(catalog).find(
    (p) => p.id === providerIdentity(ref),
  )?.source;
  if (!source) return;
  Object.assign(source, { [field]: value });
  if (!["name", "discovery", "service_overrides"].includes(field)) delete source.discovery;
}

/** Three-way, entity-scoped reconciliation: edits made while a save was in
 * flight and unrelated model/provider drafts are not replaced by its response. */
export function reconcileRegistrySave(
  current: Catalog,
  submitted: Catalog,
  live: Catalog,
  edit: RegistryEdit,
): Catalog {
  const next = structuredClone(current);
  const same = (a: unknown, b: unknown) =>
    JSON.stringify(a) === JSON.stringify(b);
  /** Take the saved value of each key the user has not edited since submitting. */
  const adopt = (service: "llm" | "task", fields: (keyof CatalogService)[]) => {
    const bucket = next.services[service];
    for (const field of fields) {
      if (!same(bucket[field], submitted.services[service][field])) continue;
      const applied = live.services[service][field];
      // The whole key disappears when the last pin is cleared; copying the
      // `undefined` instead would leave a key that no longer exists upstream.
      if (applied === undefined) Reflect.deleteProperty(bucket, field);
      else Reflect.set(bucket, field, structuredClone(applied));
    }
  };
  if (edit.kind === "task_choice") {
    // `overrides` rides along: a per-task pin is not visible in any of the four
    // pointer fields, so without it the row would snap back to whatever the
    // draft still held until the next full settings load.
    adopt("task", [
      "mode",
      "selection",
      "active_profile_id",
      "active_model_id",
      "overrides",
    ]);
  } else if (edit.kind === "provider" && edit.ref) {
    const id = providerIdentity(edit.ref);
    const before = providerRegistry(submitted).find((p) => p.id === id)?.source;
    const now = providerRegistry(next).find((p) => p.id === id)?.source;
    const saved = providerRegistry(live).find((p) => p.id === id)?.source;
    if (now && before && saved) {
      for (const key of Object.keys(edit.fields ?? {}))
        if (same(Reflect.get(now, key), Reflect.get(before, key)))
          Reflect.set(now, key, structuredClone(Reflect.get(saved, key)));
    } else if (!now && !before && saved && edit.ref.connection_id) {
      // Created by this save, so the draft has never seen it.
      (next.connections ??= []).push(structuredClone(saved) as CatalogConnection);
    } else if (now && !saved && edit.delete) {
      stageRegistryAction(next, edit);
      if (edit.cascade) {
        adopt("task", ["mode", "selection", "overrides"]);
        adopt("llm", ["fallbacks"]);
      }
    }
  } else if (edit.service) {
    const service = edit.service;
    const bucket = next.services[service];
    const before = submitted.services[service].profiles.find(
      (p) => p.id === edit.profile_id,
    );
    const now = bucket.profiles.find((p) => p.id === edit.profile_id);
    const saved = live.services[service].profiles.find(
      (p) => p.id === edit.profile_id,
    );
    if (!now && !before && saved) bucket.profiles.push(structuredClone(saved));
    if (now && before && edit.kind === "model") {
      if (service === "search") {
        if (same(now, before)) {
          if (saved) Object.assign(now, structuredClone(saved));
          else bucket.profiles = bucket.profiles.filter((p) => p.id !== now.id);
        }
      } else {
        const ids = edit.models?.map((m) => m.id) ?? [edit.model_id || edit.model?.id];
        for (const id of ids) {
          const previousModel = before.models.find((m) => m.id === id);
          const currentModel = now.models.find((m) => m.id === id);
          const savedModel = saved?.models.find((m) => m.id === id);
          if (!same(currentModel, previousModel)) continue;
          now.models = now.models.filter((m) => m.id !== id);
          if (savedModel) {
            const index = before.models.findIndex((m) => m.id === id);
            now.models.splice(
              index < 0 ? now.models.length : index,
              0,
              structuredClone(savedModel),
            );
          }
          if (!saved && now.models.length === 0)
            bucket.profiles = bucket.profiles.filter((p) => p.id !== now.id);
        }
      }
    }
    if (
      same(
        [bucket.active_profile_id, bucket.active_model_id],
        [
          submitted.services[service].active_profile_id,
          submitted.services[service].active_model_id,
        ],
      )
    ) {
      bucket.active_profile_id = live.services[service].active_profile_id;
      bucket.active_model_id = live.services[service].active_model_id;
      if (service === "task") bucket.mode = live.services.task.mode;
    }
  }
  return next;
}

/** Apply list actions to the editable catalog; only the global toolbar persists it. */
export function stageRegistryAction(catalog: Catalog, edit: RegistryEdit): void {
  if (edit.kind === "task_choice" && edit.task) {
    const { task_kind, ...choice } = edit.task;
    const task = catalog.services.task;
    if (task_kind) {
      const overrides = { ...task.overrides };
      if (choice.mode === "global") delete overrides[task_kind];
      else overrides[task_kind] = choice as NonNullable<CatalogService["overrides"]>[string];
      task.overrides = overrides;
      if (!Object.keys(overrides).length) delete task.overrides;
    } else Object.assign(task, choice);
    return;
  }
  if (edit.kind === "provider" && edit.delete && edit.ref) {
    if (edit.cascade)
      for (const row of providerModels(catalog, providerIdentity(edit.ref)))
        stageRegistryAction(catalog, {
          kind: "model",
          service: row.service,
          profile_id: row.profile.id,
          model_id: row.model?.id,
          delete: true,
        });
    if (edit.ref.connection_id) {
      catalog.connections = catalog.connections?.filter((p) => p.id !== edit.ref!.connection_id);
    } else if (edit.ref.service) {
      const bucket = catalog.services[edit.ref.service];
      // A profile can also hold models that use other providers; those stay.
      bucket.profiles = bucket.profiles.filter(
        (p) => p.id !== edit.ref!.profile_id || p.models.length > 0,
      );
    }
    return;
  }
  if (!edit.service) return;
  const { service } = edit;
  const bucket = catalog.services[service];
  let profile = bucket.profiles.find((p) => p.id === edit.profile_id);
  if (edit.kind === "model" && !edit.delete && edit.profile_id) {
    const ref = edit.config?.provider_ref ?? edit.models?.[0]?.provider_ref;
    if (!profile) {
      if (!ref) return;
      const owner = providerRegistry(catalog).find((p) => p.id === providerIdentity(ref));
      profile = {
        id: edit.profile_id,
        name: owner?.name ?? "",
        binding: ref.binding,
        ...(service === "search" ? { provider: ref.binding } : {}),
        provider_ref: ref,
        api_key: "",
        base_url: "",
        api_version: "",
        models: [],
      };
      bucket.profiles.push(profile);
    }
    Object.assign(profile, edit.config);
    delete profile.provider_only;
    profile.models.push(...(edit.models ?? []));
    if (edit.default_id || !bucket.active_profile_id) {
      bucket.active_profile_id = profile.id;
      if (service !== "search")
        bucket.active_model_id = edit.default_id ?? edit.models?.[0]?.id ?? null;
      if (service === "task") bucket.mode = "profiles";
    }
    return;
  }
  if (!profile) return;
  if (edit.kind === "default") {
    bucket.active_profile_id = profile.id;
    bucket.active_model_id = edit.model_id ?? null;
    if (edit.service === "task") bucket.mode = "profiles";
  } else if (edit.delete) {
    const model = profile.models.find((m) => m.id === edit.model_id);
    const key = modelProvider(catalog, service, profile, model);
    if (service === "search") profile.provider_only = true;
    else profile.models = profile.models.filter((m) => m !== model);
    // A key entered for this entry goes with it, unless something else uses it.
    // Saved accounts are connections and stay.
    const spent = new Set([profile, key?.service ? key.source : profile]);
    for (const [name, item] of Object.entries(catalog.services))
      item.profiles = item.profiles.filter(
        (p) => !spent.has(p) || p.models.length || providerModels(catalog, `${name}:${p.id}`).length,
      );
    const candidates = bucket.profiles.filter((p) => !p.provider_only && (service === "search" || p.models.length));
    const active = candidates.find((p) => p.id === bucket.active_profile_id) ?? candidates[0];
    bucket.active_profile_id = active?.id ?? null;
    if (!active?.models.some((m) => m.id === bucket.active_model_id)) bucket.active_model_id = active?.models[0]?.id ?? null;
  }
}
