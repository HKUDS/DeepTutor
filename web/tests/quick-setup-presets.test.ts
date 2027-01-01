import assert from "node:assert/strict";
import test from "node:test";

import {
  findQuickPreset,
  regionOfUrl,
  regionUrl,
  resolveQuickPresetRegion,
} from "../lib/quick-setup-presets";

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

test("SiliconFlow preset keeps key console, endpoint and embedding path on one region", () => {
  const siliconflow = findQuickPreset("siliconflow")!;

  const cnRegion = resolveQuickPresetRegion(siliconflow, null, "zh-CN");
  assert.equal(cnRegion?.id, "cn");
  assert.equal(cnRegion?.baseUrl, "https://api.siliconflow.cn/v1");
  assert.equal(cnRegion?.keyUrl, "https://cloud.siliconflow.cn/account/ak");

  const globalRegion = resolveQuickPresetRegion(siliconflow, null, "pt-BR");
  assert.equal(globalRegion?.id, "global");
  assert.equal(globalRegion?.baseUrl, "https://api.siliconflow.com/v1");
  assert.equal(globalRegion?.keyUrl, "https://cloud.siliconflow.com/account/ak");

  // Explicit region overrides UI locale default.
  assert.equal(resolveQuickPresetRegion(siliconflow, "cn", "en")?.id, "cn");
  assert.equal(resolveQuickPresetRegion(siliconflow, "global", "zh")?.id, "global");

  // A service path from the vendor default keeps its path on the chosen host,
  // so linked embedding setup follows the region instead of staying on .cn.
  assert.equal(
    regionUrl(globalRegion!, "https://api.siliconflow.cn/v1/embeddings"),
    "https://api.siliconflow.com/v1/embeddings",
  );
  assert.equal(
    regionUrl(cnRegion!, "https://api.siliconflow.com/v1/embeddings"),
    "https://api.siliconflow.cn/v1/embeddings",
  );

  // Saved addresses are recognised as their region, existing China included.
  assert.equal(regionOfUrl(siliconflow, "https://api.siliconflow.cn/v1")?.id, "cn");
  assert.equal(
    regionOfUrl(siliconflow, "https://api.siliconflow.com/v1/embeddings")?.id,
    "global",
  );
});
