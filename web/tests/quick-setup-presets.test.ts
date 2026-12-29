import assert from "node:assert/strict";
import test from "node:test";

import { findQuickPreset, resolveQuickPresetRegion } from "../lib/quick-setup-presets";

test("MiniMax preset keeps API key console and base URL aligned per region and recommends current models", () => {
  const minimax = findQuickPreset("minimax")!;
  assert.deepEqual(minimax.recommendedModels.slice(0, 2), [
    "MiniMax-M3.1-Flash",
    "MiniMax-M3",
  ]);

  const cnRegion = resolveQuickPresetRegion(minimax, null, "zh-CN");
  assert.equal(cnRegion?.id, "cn");
  assert.equal(cnRegion?.baseUrl, "https://api.minimaxi.com/v1");
  assert.ok(cnRegion?.keyUrl.startsWith("https://platform.minimaxi.com/"));

  const globalRegion = resolveQuickPresetRegion(minimax, null, "en-US");
  assert.equal(globalRegion?.id, "global");
  assert.equal(globalRegion?.baseUrl, "https://api.minimax.io/v1");
  assert.ok(globalRegion?.keyUrl.startsWith("https://platform.minimax.io/"));

  // Explicit region overrides UI locale default.
  const explicitGlobal = resolveQuickPresetRegion(minimax, "global", "zh");
  assert.equal(explicitGlobal?.id, "global");
  assert.equal(explicitGlobal?.baseUrl, "https://api.minimax.io/v1");
});

test("OpenAI quick setup defaults are not retired models", () => {
  // https://developers.openai.com/api/docs/deprecations: the gpt-4o and gpt-4.1
  // families shut down on 2027-01-14.
  for (const id of ["openai", "openrouter"]) {
    const preset = findQuickPreset(id);
    assert.ok(preset);
    const retired = preset.recommendedModels.filter((model) =>
      /^(openai\/)?gpt-4(o|\.1)/.test(model),
    );
    assert.deepEqual(retired, []);
  }
});
