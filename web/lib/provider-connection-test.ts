import { apiFetch, apiUrl } from "./api";
import type { Catalog, Discovery } from "./model-catalog-types";
import type { ProviderProbeInput } from "./provider-probe";

export type ProviderTestResult = {
  ok: boolean;
  latencyMs: number;
  model?: string;
  modelCount?: number;
  error?: string;
  status?: string;
};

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

  // Fallback when no model is chosen yet: verify endpoint & API key via probe-provider
  try {
    const res = await apiFetch(apiUrl("/api/settings/probe-provider"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(probeInput),
    });
    const payload = (await res.json()) as Discovery & { detail?: string };
    const ok =
      res.ok &&
      (payload.status === "connected" || payload.status === "unavailable");
    return {
      ok,
      latencyMs: Date.now() - startedAt,
      modelCount: payload.models?.length,
      status: payload.status,
      error: !ok ? payload.detail : undefined,
    };
  } catch (err) {
    return {
      ok: false,
      latencyMs: Date.now() - startedAt,
      error: err instanceof Error ? err.message : String(err),
    };
  }
}
