import { apiFetch, apiUrl } from "./api";
import type {
  ApiFormat,
  Catalog,
  CatalogModel,
  ModelCapabilities,
} from "./model-catalog-types";
import { probeProvider, type ProviderProbeInput } from "./provider-probe";
import type { ProviderSource } from "./provider-registry";
import { randomUuid } from "./random-uuid";

export type ProviderTestResult = {
  ok: boolean;
  latencyMs: number;
  model?: string;
  modelCount?: number;
  error?: string;
  status?: string;
  httpStatus?: number | null;
};

export type DiagnosticLlmModelSpec = {
  wireId: string;
  displayName?: string;
  reasoningEffort?: string;
  capabilities?: ModelCapabilities;
};

export type DiagnosticProviderOverrides = {
  name?: string;
  binding?: string;
  api_key?: unknown;
  raw_base_url?: string;
  effective_base_url?: string;
  api_version?: string;
  api_format?: ApiFormat | string;
  extra_headers?: Record<string, string>;
};

/** Keep key pools as arrays; String(array) would turn ["***","***"] into "***,***". */
function preservedSecret(value: unknown): string {
  return (Array.isArray(value) ? value : String(value ?? "")) as unknown as string;
}

/**
 * Build an isolated, read-only diagnostic catalog targeting only the selected
 * provider and model.
 *
 * Isolating `services.llm.profiles` to a single `read_only: true` synthetic
 * deployment guarantees that:
 *   1. Testing a disabled provider never falls back to another enabled profile.
 *   2. Secret placeholders (`"***"` and `["***", "***"]` pools) still restore
 *      from the matching saved connection/profile ID on the backend.
 *   3. `persist_diagnostic_window` never mutates saved context windows or
 *      other settings on disk for either enabled or disabled providers.
 */
export function buildDiagnosticLlmCatalog(params: {
  catalog: Catalog;
  source?: ProviderSource | null;
  model: DiagnosticLlmModelSpec;
  overrides?: DiagnosticProviderOverrides;
}): Catalog {
  const { catalog, source = null, model, overrides } = params;
  const next = structuredClone(catalog);
  const diagModelId = `__diag_model_${randomUuid()}`;
  const diagModel: CatalogModel = {
    id: diagModelId,
    name: (model.displayName ?? "").trim() || model.wireId,
    model: model.wireId,
    ...(model.reasoningEffort ? { reasoning_effort: model.reasoningEffort } : {}),
    ...(model.capabilities ? { capabilities: { ...model.capabilities } } : {}),
  };

  if (source?.ref.connection_id) {
    const connId = source.ref.connection_id;
    const existingConn = (next.connections ?? []).find((c) => c.id === connId);
    const binding =
      overrides?.binding ?? existingConn?.provider ?? source.provider ?? "custom";
    const rawBaseUrl =
      overrides?.raw_base_url !== undefined
        ? overrides.raw_base_url
        : String(existingConn?.base_url ?? "");
    const effectiveBaseUrl =
      overrides?.effective_base_url !== undefined
        ? overrides.effective_base_url
        : rawBaseUrl;
    const targetConn = {
      ...(existingConn ?? {
        id: connId,
        name: source.name,
        provider: binding,
        api_key: "***",
        base_url: "",
        api_version: "",
      }),
      id: connId,
      enabled: true,
      ...(overrides?.name !== undefined ? { name: overrides.name } : {}),
      ...(overrides?.binding !== undefined ? { provider: overrides.binding } : {}),
      ...(overrides?.api_key !== undefined
        ? { api_key: preservedSecret(overrides.api_key) }
        : {}),
      base_url: rawBaseUrl,
      ...(overrides?.api_version !== undefined
        ? { api_version: overrides.api_version }
        : {}),
      ...(overrides?.api_format !== undefined
        ? { api_format: overrides.api_format as ApiFormat }
        : {}),
      ...(overrides?.extra_headers !== undefined
        ? { extra_headers: overrides.extra_headers }
        : {}),
    };
    next.connections = [targetConn];

    const diagProfileId = `__diag_profile_${randomUuid()}`;
    next.services.llm = {
      active_profile_id: diagProfileId,
      active_model_id: diagModelId,
      profiles: [
        {
          id: diagProfileId,
          read_only: true,
          enabled: true,
          name: overrides?.name ?? targetConn.name ?? binding,
          binding,
          connection_id: connId,
          provider_ref: { connection_id: connId, binding },
          api_key: preservedSecret(overrides?.api_key ?? targetConn.api_key),
          base_url: effectiveBaseUrl,
          api_version:
            overrides?.api_version ?? String(targetConn.api_version ?? ""),
          api_format: (overrides?.api_format ??
            targetConn.api_format ??
            "auto") as ApiFormat,
          ...(overrides?.extra_headers
            ? { extra_headers: overrides.extra_headers }
            : targetConn.extra_headers
              ? { extra_headers: targetConn.extra_headers }
              : {}),
          models: [diagModel],
        },
      ],
    };
    return next;
  }

  if (source?.ref.service && source.ref.profile_id) {
    const svc = source.ref.service;
    const pid = source.ref.profile_id;
    next.connections = [];

    if (svc === "llm") {
      const existingProf = next.services.llm.profiles.find((p) => p.id === pid);
      const binding =
        overrides?.binding ??
        existingProf?.binding ??
        source.provider ??
        "custom";
      const rawSource = source.source as Record<string, unknown>;
      const diagProfile = {
        ...(existingProf ?? {
          id: pid,
          name: source.name,
          binding,
          api_key: preservedSecret(rawSource.api_key ?? "***"),
          base_url: String(rawSource.base_url ?? ""),
          api_version: String(rawSource.api_version ?? ""),
        }),
        id: pid,
        provider_only: false,
        read_only: true,
        enabled: true,
        name: overrides?.name ?? existingProf?.name ?? source.name ?? binding,
        binding,
        api_key: preservedSecret(
          overrides?.api_key ??
            existingProf?.api_key ??
            rawSource.api_key ??
            "",
        ),
        base_url:
          overrides?.effective_base_url ??
          overrides?.raw_base_url ??
          String(existingProf?.base_url ?? rawSource.base_url ?? ""),
        api_version:
          overrides?.api_version ??
          String(existingProf?.api_version ?? rawSource.api_version ?? ""),
        api_format: (overrides?.api_format ??
          existingProf?.api_format ??
          "auto") as ApiFormat,
        ...(overrides?.extra_headers
          ? { extra_headers: overrides.extra_headers }
          : existingProf?.extra_headers
            ? { extra_headers: existingProf.extra_headers }
            : {}),
        models: [diagModel],
      };
      delete (diagProfile as { provider_ref?: unknown }).provider_ref;
      delete (diagProfile as { connection_id?: unknown }).connection_id;
      next.services.llm = {
        active_profile_id: pid,
        active_model_id: diagModelId,
        profiles: [diagProfile],
      };
      return next;
    }

    const svcBucket = next.services[svc];
    const existingSvcProf = svcBucket.profiles.find((p) => p.id === pid);
    if (existingSvcProf) {
      Object.assign(existingSvcProf, {
        enabled: true,
        ...(overrides?.api_key !== undefined
          ? { api_key: preservedSecret(overrides.api_key) }
          : {}),
        ...(overrides?.raw_base_url !== undefined
          ? { base_url: overrides.raw_base_url }
          : {}),
        ...(overrides?.api_version !== undefined
          ? { api_version: overrides.api_version }
          : {}),
        ...(overrides?.extra_headers !== undefined
          ? { extra_headers: overrides.extra_headers }
          : {}),
      });
      svcBucket.profiles = [existingSvcProf];
    }
    const binding = overrides?.binding ?? source.provider ?? "custom";
    const diagProfileId = `__diag_profile_${randomUuid()}`;
    next.services.llm = {
      active_profile_id: diagProfileId,
      active_model_id: diagModelId,
      profiles: [
        {
          id: diagProfileId,
          read_only: true,
          enabled: true,
          name: overrides?.name ?? source.name ?? binding,
          binding,
          provider_ref: { service: svc, profile_id: pid, binding },
          api_key: preservedSecret(overrides?.api_key ?? ""),
          base_url:
            overrides?.effective_base_url ?? overrides?.raw_base_url ?? "",
          api_version: overrides?.api_version ?? "",
          api_format: (overrides?.api_format ?? "auto") as ApiFormat,
          ...(overrides?.extra_headers
            ? { extra_headers: overrides.extra_headers }
            : {}),
          models: [diagModel],
        },
      ],
    };
    return next;
  }

  const binding = overrides?.binding ?? "custom";
  const diagProfileId = `__diag_profile_${randomUuid()}`;
  next.connections = [];
  next.services.llm = {
    active_profile_id: diagProfileId,
    active_model_id: diagModelId,
    profiles: [
      {
        id: diagProfileId,
        read_only: true,
        enabled: true,
        name: overrides?.name || binding,
        binding,
        api_key: preservedSecret(overrides?.api_key),
        base_url:
          overrides?.effective_base_url ?? overrides?.raw_base_url ?? "",
        api_version: overrides?.api_version ?? "",
        api_format: (overrides?.api_format ?? "auto") as ApiFormat,
        ...(overrides?.extra_headers
          ? { extra_headers: overrides.extra_headers }
          : {}),
        models: [diagModel],
      },
    ],
  };
  return next;
}

/**
 * Run a real end-to-end LLM completion test ("Reply with OK.") against a
 * diagnostic catalog snapshot when a model is selected, or fall back to an
 * endpoint/auth discovery probe when no model has been selected yet.
 *
 * Passing `{ catalog }` to `/api/settings/tests/llm/start` sets
 * `persist_results=False` on the backend runner so live settings on disk are
 * never mutated during a test.
 */
export async function runProviderConnectionTest(params: {
  diagnosticCatalog?: Catalog | null;
  testedModelName?: string;
  probeInput: ProviderProbeInput;
}): Promise<ProviderTestResult> {
  const startedAt = Date.now();
  const { diagnosticCatalog, testedModelName, probeInput } = params;

  if (diagnosticCatalog && testedModelName) {
    try {
      const startRes = await apiFetch(apiUrl("/api/settings/tests/llm/start"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ catalog: diagnosticCatalog }),
      });
      if (!startRes.ok) {
        const body = (await startRes.json().catch(() => ({}))) as {
          detail?: string;
        };
        return {
          ok: false,
          latencyMs: Date.now() - startedAt,
          model: testedModelName,
          error: body.detail || `HTTP ${startRes.status}`,
        };
      }
      const { run_id: runId } = (await startRes.json()) as { run_id: string };
      const streamRes = await apiFetch(
        apiUrl(`/api/settings/tests/llm/${encodeURIComponent(runId)}/events`),
      );
      if (!streamRes.ok || !streamRes.body) {
        return {
          ok: false,
          latencyMs: Date.now() - startedAt,
          model: testedModelName,
          error: `HTTP ${streamRes.status}`,
        };
      }

      const reader = streamRes.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      let gotResponse = false;

      try {
        while (true) {
          const { done, value } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          const frames = buffer.split("\n\n");
          buffer = frames.pop() ?? "";

          for (const frame of frames) {
            const dataLine = frame
              .split("\n")
              .find((line) => line.startsWith("data: "));
            if (!dataLine) continue;
            try {
              const event = JSON.parse(dataLine.slice(6)) as {
                type?: string;
                message?: string;
              };
              if (event.type === "response") {
                gotResponse = true;
              } else if (event.type === "completed") {
                return {
                  ok: true,
                  latencyMs: Date.now() - startedAt,
                  model: testedModelName,
                };
              } else if (event.type === "failed") {
                return {
                  ok: false,
                  latencyMs: Date.now() - startedAt,
                  model: testedModelName,
                  error: event.message,
                };
              }
            } catch {
              /* Ignore malformed heartbeat / comment frames */
            }
          }
        }
      } finally {
        reader.releaseLock();
      }

      if (gotResponse) {
        return {
          ok: true,
          latencyMs: Date.now() - startedAt,
          model: testedModelName,
        };
      }
    } catch (err) {
      return {
        ok: false,
        latencyMs: Date.now() - startedAt,
        model: testedModelName,
        error: err instanceof Error ? err.message : String(err),
      };
    }
  }

  // Fallback when no model is chosen yet: verify endpoint & API key via the probe helper
  try {
    const payload = await probeProvider(probeInput);
    if (!payload) {
      return {
        ok: false,
        latencyMs: Date.now() - startedAt,
        error: "cancelled",
      };
    }
    const ok = payload.status === "connected";
    return {
      ok,
      latencyMs: Date.now() - startedAt,
      ...(ok ? { modelCount: payload.models?.length ?? 0 } : {}),
      status: payload.status,
      ...(payload.http_status != null ? { httpStatus: payload.http_status } : {}),
    };
  } catch (err) {
    return {
      ok: false,
      latencyMs: Date.now() - startedAt,
      error: err instanceof Error ? err.message : String(err),
    };
  }
}
