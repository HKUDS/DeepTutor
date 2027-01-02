import assert from "node:assert/strict";
import test from "node:test";

import {
  configuredReasoningLevels,
  dropUnvalidatedReasoningEffort,
  effectiveReasoningEffort,
  normalizeReasoningEffort,
  reasoningEffortOptions,
  reasoningEffortOptionsFromSupportedLevels,
  resolveReasoningControl,
  setModelReasoningEffort,
  supportedReasoningEffortValues,
  VALID_REASONING_EFFORTS,
} from "../lib/reasoning-effort";

const values = (binding: string, model: string, current = ""): string[] =>
  reasoningEffortOptions(binding, model, current).map((option) => option.value);

test("MiniMax Flash exposes adaptive effort levels and preserves saved values", () => {
  for (const binding of ["minimax", "minimax_anthropic"]) {
    assert.deepEqual(values(binding, "MiniMax-M3.1-Flash"), [
      "", "low", "medium", "high", "xhigh", "max",
    ]);
    assert.deepEqual(values(binding, "MiniMax-M3"), ["", "none", "adaptive"]);
    assert.equal(values(binding, "MiniMax-M3.1-Flash", "none").includes("none"), true);
  }
});

test("MiniMax M4 exposes five native levels and rejects invalid selections", () => {
  for (const provider of ["minimax", "minimax_anthropic"]) {
    const model = "MiniMax-M4";
    assert.deepEqual(values(provider, model), ["", "low", "medium", "high", "xhigh", "max"]);
    assert.deepEqual(supportedReasoningEffortValues({ provider, model }), ["low", "medium", "high", "xhigh", "max"]);
    const option = { provider, model, enabled_reasoning_efforts: ["none", "minimal", "low", "max"] };
    assert.deepEqual(supportedReasoningEffortValues(option), ["low", "max"]);
    assert.equal(effectiveReasoningEffort(option, "none"), null);
  }
});

test("explicit levels cannot override the backend-resolved restriction", () => {
  const option = {
    provider: "custom",
    model: "test-model",
    enabled_reasoning_efforts: ["low", "high", "max"],
    reasoning_control: { mode: "levels" as const, levels: ["low", "high"] },
  };
  assert.deepEqual(supportedReasoningEffortValues(option), ["low", "high"]);
  assert.equal(effectiveReasoningEffort(option, "max"), null);
  assert.deepEqual(supportedReasoningEffortValues({
    ...option, reasoning_control: { mode: "toggle", off_value: "none", on_value: "high" },
  }), ["high"]);
});

test("MiniMax-M3 Thinking toggle sends a value the composer validation keeps", () => {
  for (const provider of ["minimax", "minimax_anthropic"]) {
    // Backend-resolved control (mirrors resolve_reasoning_control).
    const withBackend = {
      provider,
      model: "MiniMax-M3",
      reasoning_control: {
        mode: "toggle" as const,
        off_value: "none",
        on_value: "high",
        default_on: false,
      },
    };
    // Client-only fallback (no reasoning_control from the server).
    const tableOnly = { provider, model: "MiniMax-M3" };
    for (const option of [withBackend, tableOnly]) {
      const control = resolveReasoningControl(option);
      assert.equal(control.kind, "toggle");
      if (control.kind !== "toggle") continue;
      assert.equal(control.offValue, "none");
      assert.equal(control.onValue, "high");
      // Turning Thinking on must survive the pre-send filter.
      assert.equal(effectiveReasoningEffort(option, control.onValue), "high");
      assert.equal(effectiveReasoningEffort(option, control.offValue), "none");
      assert.deepEqual(
        dropUnvalidatedReasoningEffort({ reasoning_effort: "high" }, option),
        { reasoning_effort: "high" },
      );
    }
    // A saved "adaptive" config means thinking is on by default.
    const saved = resolveReasoningControl({
      provider,
      model: "MiniMax-M3",
      reasoning_effort: "adaptive",
    });
    assert.equal(saved.kind === "toggle" && saved.defaultOn, true);
  }
});

test("Gemini 3 and 2.5 Pro do not list the invalid none effort", () => {
  assert.deepEqual(values("gemini", "gemini-3.6-flash"), [
    "",
    "minimal",
    "low",
    "medium",
    "high",
  ]);
  assert.equal(values("gemini", "gemini-2.5-pro").includes("none"), false);
});

test("Gemini 3.8 lists none and not the rejected minimal effort (#2702)", () => {
  assert.deepEqual(values("gemini", "models/gemini-3.8-flash"), [
    "",
    "none",
    "low",
    "medium",
    "high",
  ]);
});

test("a stored value this table excludes stays visible so it can be reset", () => {
  // The recovery path for a profile already sending a rejected value: it has
  // to be selectable to be switched back to Auto.
  assert.deepEqual(values("gemini", "gemini-3.6-flash", "none"), [
    "",
    "minimal",
    "low",
    "medium",
    "high",
    "none",
  ]);
});

test("provider aliases resolve to the canonical adapter", () => {
  assert.deepEqual(values("google", "gemini-2.5-flash"), [
    "",
    "none",
    "low",
    "medium",
    "high",
  ]);
  assert.deepEqual(values("azure", "gpt-5.2"), [
    "",
    "minimal",
    "low",
    "medium",
    "high",
    "xhigh",
  ]);
  assert.deepEqual(values("claude", "claude-opus-5"), [
    "",
    "none",
    "low",
    "medium",
    "high",
    "xhigh",
    "max",
  ]);
});

test("Claude lists off only for the models that can stop thinking", () => {
  const levels = ["low", "medium", "high", "xhigh", "max"];
  for (const model of ["claude-opus-4-7", "claude-opus-5", "claude-haiku-5-5"]) {
    assert.deepEqual(values("anthropic", model), ["", "none", ...levels]);
  }
  for (const model of ["claude-fable-5", "claude-opus-5-6", "anthropic/claude-sonnet-5.6"]) {
    assert.deepEqual(values("anthropic", model), ["", ...levels]);
  }
  // A level saved before the levels were listed stays visible.
  assert.equal(values("anthropic", "claude-opus-5-6", "adaptive").includes("adaptive"), true);
  assert.equal(values("anthropic", "claude-opus-4-6").includes("adaptive"), false);
});

test("current models list the levels their vendor documents", () => {
  const levels = ["low", "medium", "high", "xhigh", "max"];
  assert.deepEqual(values("openai", "gpt-6-luna"), ["", "none", ...levels]);
  assert.deepEqual(values("openai", "gpt-6.2-sol"), ["", ...levels]);
  assert.deepEqual(values("openrouter", "openai/gpt-6.3-astra"), ["", ...levels]);
  assert.deepEqual(values("gemini", "gemini-helium"), [
    "",
    "minimal",
    "low",
    "medium",
    "high",
    "xhigh",
  ]);
  assert.deepEqual(values("gemini", "models/gemini-4-carbon"), ["", "low", "medium", "high"]);
  assert.deepEqual(values("moonshot", "kimi-k3.1-pro"), ["", "low", "high", "max"]);
  assert.deepEqual(values("minimax", "MiniMax-M4"), ["", ...levels]);
  // This gateway has its own on/off switch, so the vendor's levels do not apply.
  assert.deepEqual(values("dashscope", "MiniMax-M4"), []);
});

test("Gemini 2.5 Flash can explicitly disable reasoning", () => {
  assert.deepEqual(values("gemini", "gemini-2.5-flash"), [
    "",
    "none",
    "low",
    "medium",
    "high",
  ]);
});

test("known reasoning families get conservative provider-specific choices", () => {
  assert.deepEqual(values("openai", "gpt-5.2"), [
    "",
    "minimal",
    "low",
    "medium",
    "high",
    "xhigh",
  ]);
  assert.deepEqual(values("anthropic", "claude-sonnet-4-5"), [
    "",
    "none",
    "low",
    "medium",
    "high",
  ]);
  assert.deepEqual(values("dashscope", "qwen3-max"), ["", "minimal", "high"]);
});

test("gpt-5.6-sol swaps minimal for none and adds max", () => {
  // Its enum is not the gpt-5 one: `minimal` is a 400 and `max` sits above
  // `xhigh`. The generic gpt-5 branch must not swallow it.
  assert.deepEqual(values("openai", "gpt-5.6-sol"), [
    "",
    "none",
    "low",
    "medium",
    "high",
    "xhigh",
    "max",
  ]);
  // Sibling gpt-5.6 variants are unconfirmed, so they stay on the gpt-5 list
  // rather than being offered a level they may reject.
  assert.equal(values("openai", "gpt-5.6-luna").includes("max"), false);
});

test("OpenAI-compatible gateways expose explicit effort levels", () => {
  assert.deepEqual(values("custom", "idrouter/qd/lite"), [
    "",
    "none",
    "low",
    "medium",
    "high",
  ]);
  assert.deepEqual(values("openai-compatible", "gateway/model"), [
    "",
    "none",
    "low",
    "medium",
    "high",
  ]);
  assert.deepEqual(values("custom", "gateway/model", "vendor-level"), [
    "",
    "none",
    "low",
    "medium",
    "high",
    "vendor-level",
  ]);
});

test("Anthropic-compatible aliases follow the Anthropic model rules", () => {
  assert.deepEqual(values("anthropic-compatible", "claude-sonnet-4-5"), [
    "",
    "none",
    "low",
    "medium",
    "high",
  ]);
  assert.deepEqual(
    values("anthropic_compatible", "claude-opus-4-6").includes("adaptive"),
    false,
  );
});

test("unknown models stay hidden unless they already carry an override", () => {
  assert.deepEqual(values("openai", "gpt-4o"), []);
  assert.deepEqual(values("unknown", "model", "vendor-level"), [
    "",
    "vendor-level",
  ]);
});

test("managed profiles use only the provider-supported reasoning levels", () => {
  assert.deepEqual(
    reasoningEffortOptionsFromSupportedLevels(["medium", "high"]).map(
      (option) => option.value,
    ),
    ["", "medium", "high"],
  );
  assert.deepEqual(
    reasoningEffortOptionsFromSupportedLevels([
      "high",
      "",
      "high",
      "medium",
    ]).map((option) => option.value),
    ["", "high", "medium"],
  );
  assert.deepEqual(
    reasoningEffortOptionsFromSupportedLevels(["none", "low", "none"]).map(
      (option) => option.value,
    ),
    ["", "none", "low"],
  );
});

test("Auto removes the catalog field instead of persisting an empty string", () => {
  const model: { reasoning_effort?: string } = {
    reasoning_effort: "high",
  };
  setModelReasoningEffort(model, "");
  assert.equal("reasoning_effort" in model, false);

  setModelReasoningEffort(model, " medium ");
  assert.equal(model.reasoning_effort, "medium");
});


test("GLM effort choices follow the documented model family and retain invalid values for recovery", () => {
  assert.deepEqual(values("openai", "glm-5.3"), ["", "low", "high", "max"]);
  assert.deepEqual(values("zhipu", "glm-5.3"), ["", "low", "high", "max"]);
  assert.deepEqual(values("custom", "z-ai/glm-5.3"), ["", "low", "high", "max"]);
  assert.deepEqual(values("azure", "GLM-5.3"), ["", "low", "high", "max"]);
  assert.deepEqual(values("zhipu", "glm-5.3-flash"), ["", "low", "high", "max"]);
  assert.deepEqual(values("custom", "z-ai/glm-5.3-flash"), ["", "low", "high", "max"]);
  assert.deepEqual(values("openai", "GLM-5.3-Flash"), ["", "low", "high", "max"]);
  assert.deepEqual(values("azure", "z-ai/GLM-5.3-Flash"), ["", "low", "high", "max"]);
  assert.deepEqual(values("zhipu", "glm-5.3-flashx"), ["", "low", "high", "max"]);
  assert.deepEqual(values("custom", "z-ai/GLM-5.3-FlashX"), ["", "low", "high", "max"]);
  assert.deepEqual(values("zhipu", "glm-5.3-flashx-legal"), ["", "low", "high", "max"]);
  assert.deepEqual(values("custom", "z-ai/glm-5.3-prime"), ["", "low", "high", "max"]);
  assert.deepEqual(values("zhipu", "glm-5.4"), ["", "low", "high", "max"]);
  assert.deepEqual(values("custom", "z-ai/GLM-5.4"), ["", "low", "high", "max"]);
  assert.deepEqual(values("openai", "glm-4.7"), []);
  assert.deepEqual(values("openai", "glm-5.3-unknown"), []);
  assert.deepEqual(values("openai", "glm-5.3-flash-custom"), []);
  assert.deepEqual(values("openai", "glm-5.4-unknown"), []);
  assert.deepEqual(values("openai", "glm-5.3", "medium"), ["", "low", "high", "max", "medium"]);
  assert.deepEqual(values("openai", "glm-4.7", "vendor-level"), ["", "vendor-level"]);
});

test("the wire vocabulary mirrors the backend VALID_REASONING_EFFORTS", () => {
  // deeptutor/services/model_selection/llm.py::VALID_REASONING_EFFORTS. A
  // turn's llm_selection.reasoning_effort is rejected outside this set, so
  // chat-side pickers filter on it.
  assert.deepEqual([...VALID_REASONING_EFFORTS].sort(), [
    "high",
    "low",
    "max",
    "medium",
    "minimal",
    "none",
    "xhigh",
  ]);
});

test("normalizeReasoningEffort keeps legal values and drops everything else", () => {
  assert.equal(normalizeReasoningEffort("  High "), "high");
  assert.equal(normalizeReasoningEffort("xhigh"), "xhigh");
  assert.equal(normalizeReasoningEffort(""), null);
  assert.equal(normalizeReasoningEffort("   "), null);
  assert.equal(normalizeReasoningEffort(null), null);
  assert.equal(normalizeReasoningEffort(42), null);
  // Provider-specific levels live outside the turn vocabulary.
  assert.equal(normalizeReasoningEffort("adaptive"), null);
});

test("effectiveReasoningEffort drops overrides the selected model rejects (#641)", () => {
  const restricted = {
    provider: "openai",
    model: "gpt-5.2",
    supported_reasoning_efforts: ["low", "high"],
  };
  assert.equal(effectiveReasoningEffort(restricted, "xhigh"), null);
  assert.equal(effectiveReasoningEffort(restricted, "high"), "high");
  assert.equal(effectiveReasoningEffort(restricted, null), null);
  // An unresolved option cannot validate anything: the override is not
  // effective, so send paths fall back to the configured default.
  assert.equal(effectiveReasoningEffort(null, "high"), null);
});

test("supportedReasoningEffortValues never adds a stale stored value (#641)", () => {
  // Catalog list wins when published, narrowed to the wire vocabulary.
  assert.deepEqual(
    supportedReasoningEffortValues({
      provider: "openai",
      model: "gpt-5.2",
      supported_reasoning_efforts: ["low", "high", "adaptive"],
    }),
    ["low", "high"],
  );
  // Fallback table path: the tables' own reset-recovery retention is
  // bypassed, so a value they would re-add for a stored override is absent.
  const gemini = supportedReasoningEffortValues({
    provider: "gemini",
    model: "gemini-3.6-flash",
  });
  assert.deepEqual(gemini, ["minimal", "low", "medium", "high"]);
  assert.equal(gemini.includes("none"), false);
  assert.equal(gemini.includes("xhigh"), false);
  // declared_reasoning is honoured on the table path too.
  assert.deepEqual(
    supportedReasoningEffortValues({
      provider: "unknown",
      model: "mystery",
      declared_reasoning: true,
    }),
    ["none", "low", "medium", "high"],
  );
  assert.deepEqual(
    supportedReasoningEffortValues({
      provider: "openai",
      model: "gpt-5.2",
      declared_reasoning: false,
    }),
    [],
  );
  assert.deepEqual(supportedReasoningEffortValues(null), []);
});

test("a null catalog field falls back to the tables instead of crashing (#2732)", () => {
  // The non-admin /api/settings/llm-options path sends
  // supported_reasoning_efforts: null for models without
  // codex_supported_reasoning_levels. null must be treated like a missing
  // field (table fallback), not fed to values.map where it throws.
  const geminiNull = supportedReasoningEffortValues({
    provider: "gemini",
    model: "gemini-3.6-flash",
    supported_reasoning_efforts: null,
  });
  assert.deepEqual(geminiNull, ["minimal", "low", "medium", "high"]);
  // Identical to the undefined (missing) path.
  assert.deepEqual(
    geminiNull,
    supportedReasoningEffortValues({
      provider: "gemini",
      model: "gemini-3.6-flash",
    }),
  );
  // A published empty list still means "supports nothing" (Auto only),
  // distinct from null/undefined which fall back to the tables.
  assert.deepEqual(
    supportedReasoningEffortValues({
      provider: "gemini",
      model: "gemini-3.6-flash",
      supported_reasoning_efforts: [],
    }),
    [],
  );
  // effectiveReasoningEffort must not throw on the null field either.
  assert.equal(
    effectiveReasoningEffort(
      {
        provider: "openai",
        model: "gpt-5.2",
        supported_reasoning_efforts: null,
      },
      "high",
    ),
    "high",
  );
});

test("a restored xhigh override never reaches the wire once the model restricts levels (#641)", () => {
  // Restore step: `xhigh` is legal wire vocabulary, so asLLMSelection-style
  // normalization keeps it in the conversation's selection.
  const restored = {
    profile_id: "p-alt",
    model_id: "m-alt",
    reasoning_effort: normalizeReasoningEffort("xhigh"),
  };
  assert.equal(restored.reasoning_effort, "xhigh");
  // Submit step: the option resolved from the catalog restricts the model.
  const option = {
    provider: "openai",
    model: "gpt-5.2",
    supported_reasoning_efforts: ["low", "high"],
  };
  const outgoing = dropUnvalidatedReasoningEffort(restored, option);
  assert.notEqual(outgoing, null);
  assert.equal("reasoning_effort" in (outgoing as object), false);
  // Options still loading / profile gone: the override is omitted rather
  // than forwarded unvalidated (falls back to the configured default).
  const unresolved = dropUnvalidatedReasoningEffort(restored, null);
  assert.equal("reasoning_effort" in (unresolved as object), false);
  // A still-supported override passes through untouched.
  const kept = dropUnvalidatedReasoningEffort(
    { ...restored, reasoning_effort: "high" },
    option,
  );
  assert.equal(kept?.reasoning_effort, "high");
  // Selections without an override are returned as-is.
  const plain: {
    profile_id: string;
    model_id: string;
    reasoning_effort?: string | null;
  } = { profile_id: "p-alt", model_id: "m-alt" };
  assert.equal(dropUnvalidatedReasoningEffort(plain, null), plain);
  assert.equal(dropUnvalidatedReasoningEffort(null, option), null);
});

test("deepseek-flash and deepseek-v4-flash expose binary thinking controls in settings and chat", () => {
  assert.deepEqual(values("deepseek", "deepseek-flash"), ["", "minimal", "high"]);
  assert.deepEqual(values("deepseek", "deepseek-v4-flash"), ["", "minimal", "high"]);

  assert.deepEqual(
    resolveReasoningControl({ provider: "deepseek", model: "deepseek-flash" }),
    { kind: "toggle", offValue: "minimal", onValue: "high", defaultOn: true },
  );
  assert.deepEqual(
    resolveReasoningControl({ provider: "deepseek", model: "deepseek-v4-flash" }),
    { kind: "toggle", offValue: "minimal", onValue: "high", defaultOn: true },
  );
  assert.deepEqual(
    resolveReasoningControl({ provider: "deepseek", model: "deepseek-chat" }),
    { kind: "toggle", offValue: "minimal", onValue: "high", defaultOn: false },
  );
  assert.deepEqual(
    resolveReasoningControl({ provider: "deepseek", model: "deepseek-reasoner" }),
    { kind: "toggle", offValue: "minimal", onValue: "high", defaultOn: true },
  );
  assert.deepEqual(
    resolveReasoningControl({ provider: "dashscope", model: "qwen3-max" }),
    { kind: "toggle", offValue: "minimal", onValue: "high", defaultOn: true },
  );
  assert.deepEqual(
    resolveReasoningControl({
      provider: "deepseek",
      model: "deepseek-chat",
      reasoning_effort: "high",
    }),
    { kind: "toggle", offValue: "minimal", onValue: "high", defaultOn: true },
  );
  assert.deepEqual(
    resolveReasoningControl({ provider: "custom", model: "gateway/unknown-model" }),
    { kind: "toggle", offValue: "none", onValue: "high", defaultOn: false },
  );
  assert.equal(
    resolveReasoningControl({ provider: "openai", model: "gpt-5.2" }).kind,
    "levels",
  );
  assert.equal(
    resolveReasoningControl({
      provider: "openai_codex",
      model: "gpt-5.3-codex",
      supported_reasoning_efforts: ["low", "medium", "high"],
    }).kind,
    "levels",
  );
  assert.deepEqual(
    resolveReasoningControl({
      provider: "openai",
      model: "gpt-4o",
      declared_reasoning: false,
    }),
    { kind: "none" },
  );
  // Backend single-source-of-truth reasoning_control wins over local heuristics.
  assert.deepEqual(
    resolveReasoningControl({
      provider: "custom",
      model: "future-vendor-model",
      reasoning_control: { mode: "levels", levels: ["low", "high"] },
    }).kind,
    "levels",
  );
  assert.deepEqual(
    resolveReasoningControl({
      provider: "openai",
      model: "gpt-5.2",
      reasoning_control: {
        mode: "toggle",
        off_value: "none",
        on_value: "high",
        default_on: true,
      },
    }),
    { kind: "toggle", offValue: "none", onValue: "high", defaultOn: true },
  );
});

test("supportedReasoningEffortValues and dropUnvalidatedReasoningEffort align with reasoning_control for domestic toggle vendors", () => {
  const cases = [
    { provider: "volcengine", model: "doubao-seed-1-6-250615" },
    { provider: "siliconflow", model: "deepseek-ai/DeepSeek-R1" },
    { provider: "zhipu", model: "glm-4-plus" },
    { provider: "zhipu", model: "glm-5" },
    { provider: "moonshot", model: "kimi-k2-0711-preview" },
    { provider: "deepseek", model: "deepseek-chat" },
  ];

  for (const base of cases) {
    // Both client fallback (without reasoning_control) and backend SSOT (with reasoning_control)
    // must validate "high" and "minimal" so ChatComposer does not reset and ChatStateAdapter does not strip them.
    for (const option of [
      base,
      {
        ...base,
        supported_reasoning_efforts: null,
        reasoning_control: {
          mode: "toggle" as const,
          off_value: "minimal",
          on_value: "high",
          default_on: false,
        },
      },
    ]) {
      const supported = supportedReasoningEffortValues(option);
      assert.ok(supported.includes("high"), `${base.provider}/${base.model} should support high`);
      assert.ok(
        supported.includes("minimal"),
        `${base.provider}/${base.model} should support minimal`,
      );
      assert.equal(effectiveReasoningEffort(option, "high"), "high");
      assert.equal(effectiveReasoningEffort(option, "minimal"), "minimal");
      const selection = { profile_id: "p1", model_id: "m1", reasoning_effort: "high" };
      assert.equal(dropUnvalidatedReasoningEffort(selection, option)?.reasoning_effort, "high");
    }
  }

  // Non-admin null supported_reasoning_efforts must not crash resolveReasoningControl (#2732).
  assert.equal(
    resolveReasoningControl({
      provider: "gemini",
      model: "gemini-3.6-flash",
      supported_reasoning_efforts: null,
    }).kind,
    "levels",
  );

  // Qwen Instruct variants and non-boundary "r1" substrings expose no toggle.
  assert.deepEqual(
    resolveReasoningControl({
      provider: "dashscope",
      model: "Qwen/Qwen3-VL-30B-A3B-Instruct",
    }),
    { kind: "none" },
  );
  assert.deepEqual(
    supportedReasoningEffortValues({
      provider: "dashscope",
      model: "Qwen/Qwen3-VL-30B-A3B-Instruct",
    }),
    [],
  );
  assert.deepEqual(
    resolveReasoningControl({
      provider: "siliconflow",
      model: "tier1-chat",
    }),
    { kind: "none" },
  );

  // Manual declared_reasoning=true works for unlisted Anthropic models too.
  assert.deepEqual(
    resolveReasoningControl({
      provider: "anthropic",
      model: "claude-custom-preview",
    }),
    { kind: "none" },
  );
  const customClaude = resolveReasoningControl({
    provider: "anthropic",
    model: "claude-custom-preview",
    declared_reasoning: true,
  });
  assert.equal(customClaude.kind, "levels");
  if (customClaude.kind === "levels") {
    assert.deepEqual(
      customClaude.options.map((item) => item.value),
      ["", "none", "low", "medium", "high"],
    );
  }
});

test("built-in GPT-6 templates show documented defaults without constraining gateway aliases", () => {
  assert.deepEqual(values("openai", "gpt-6.2-sol"), ["", "low", "medium", "high", "xhigh", "max"]);
  assert.deepEqual(values("openai", "gpt-6-luna"), ["", "none", "low", "medium", "high", "xhigh", "max"]);
  assert.deepEqual(values("anthropic", "claude-haiku-5-5"), ["", "none", "low", "medium", "high", "xhigh", "max"]);
  assert.deepEqual(supportedReasoningEffortValues({
    provider: "custom", model: "vendor/alias", supported_reasoning_efforts: ["low", "max"],
  }), ["low", "max"]);
});

test("legacy custom settings match the composer's binary choices", () => {
  assert.deepEqual(configuredReasoningLevels({ model: "private-model" }, "custom"), ["none", "high"]);
});

test("manual selections cannot advertise levels the adapter remaps", () => {
  const enabled_reasoning_efforts = ["none", "medium", "high"];
  for (const [provider, model, expected] of [
    ["openrouter", "z-ai/glm-5.3", ["high"]],
    ["openai", "gpt-6.2-sol", ["medium", "high"]],
    ["custom", "private-alias", enabled_reasoning_efforts],
  ] as const) {
    const option = { provider, model, enabled_reasoning_efforts };
    assert.deepEqual(configuredReasoningLevels(option, provider), expected);
    assert.deepEqual(supportedReasoningEffortValues(option), expected);
  }
});

test("managed Codex levels take precedence over native mapping", () => {
  assert.deepEqual(supportedReasoningEffortValues({
    provider: "openai_codex", model: "gpt-6.2-sol",
    supported_reasoning_efforts: ["none", "low"],
    enabled_reasoning_efforts: ["none", "high"],
  }), ["none"]);
});

test("manual choices follow the conversation protocol for Qwen and MiniMax", () => {
  const model = { model: "qwen3-test", enabled_reasoning_efforts: ["low", "medium", "high"] };
  assert.deepEqual(configuredReasoningLevels(model, "custom"), ["high"]);
  assert.deepEqual(configuredReasoningLevels(model, "custom", true), ["low", "medium", "high"]);
  assert.deepEqual(configuredReasoningLevels({ ...model, model: "qwen3-instruct" }, "custom"), []);
  assert.deepEqual(configuredReasoningLevels({ ...model, model: "MiniMax-M3" }, "minimax"), ["high"]);
});

test("custom R1 switches do not restrict Responses or DeepSeek V4 Pro", () => {
  const model = { model: "deepseek-ai/DeepSeek-R1", enabled_reasoning_efforts: ["minimal", "high", "max"] };
  assert.deepEqual(configuredReasoningLevels(model, "custom"), ["minimal", "high"]);
  assert.deepEqual(configuredReasoningLevels(model, "custom", true), ["minimal", "high", "max"]);
  assert.deepEqual(configuredReasoningLevels({ ...model, model: "deepseek-v4-pro" }, "custom"), ["minimal", "high", "max"]);
});

test("settings respect SiliconFlow binary and Responses transport limits", () => {
  const model = { model: "deepseek-ai/DeepSeek-R1", enabled_reasoning_efforts: ["medium", "high"] };
  assert.deepEqual(configuredReasoningLevels(model, "siliconflow"), ["high"]);
  assert.deepEqual(configuredReasoningLevels(model, "siliconflow", true), ["medium", "high"]);
  assert.ok(!configuredReasoningLevels({model: "qwen3-test"}, "custom", true).includes("none"));
});

test("budget models and SiliconFlow aliases exclude unsupported efforts", () => {
  const enabled_reasoning_efforts = ["low", "medium", "high", "xhigh", "max"];
  assert.deepEqual(configuredReasoningLevels({model:"vendor/r1", enabled_reasoning_efforts}, "siliconflow"), ["high"]);
  assert.deepEqual(configuredReasoningLevels({model:"claude-sonnet-4-6", enabled_reasoning_efforts}, "anthropic"), ["low","medium","high"]);
});
