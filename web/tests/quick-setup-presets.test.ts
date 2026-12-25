import assert from "node:assert/strict";
import test from "node:test";

import {
  findQuickPreset,
  formatFriendlySetupError,
  getQuickProviderGroups,
  isLikelyChatModelId,
  pickRecommendedModel,
  resolveQuickPresetRegion,
  selectChatModelIds,
} from "../lib/quick-setup-presets";

test("getQuickProviderGroups prioritizes domestic vendors for zh and global vendors for non-zh", () => {
  const zh = getQuickProviderGroups("zh-CN");
  assert.deepEqual(
    zh.featured.map((p) => p.id),
    ["deepseek", "dashscope", "siliconflow", "zhipu", "moonshot", "volcengine"],
  );
  assert.ok(zh.more.some((p) => p.id === "minimax"));
  assert.ok(zh.more.some((p) => p.id === "openai"));

  const en = getQuickProviderGroups("en");
  assert.deepEqual(
    en.featured.map((p) => p.id),
    ["openai", "anthropic", "gemini", "openrouter", "deepseek", "custom"],
  );
  assert.ok(en.more.some((p) => p.id === "dashscope"));
});

test("pickRecommendedModel prefers exact recommended match, then substring, then first discovered", () => {
  const deepseek = findQuickPreset("deepseek")!;
  assert.equal(
    pickRecommendedModel(deepseek, ["deepseek-reasoner", "deepseek-chat"]),
    "deepseek-chat",
  );
  assert.equal(
    pickRecommendedModel(deepseek, ["vendor/deepseek-chat-v3", "other"]),
    "vendor/deepseek-chat-v3",
  );
  assert.equal(
    pickRecommendedModel(deepseek, ["custom-model-a", "custom-model-b"]),
    "custom-model-a",
  );
  assert.equal(pickRecommendedModel(deepseek, []), "deepseek-chat");
});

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

test("formatFriendlySetupError maps auth, quota, network, access, and fallback failures", () => {
  assert.equal(
    formatFriendlySetupError({ status: "auth_error", models: [], http_status: 401 }).titleKey,
    "quickSetup.error.authTitle",
  );
  assert.equal(
    formatFriendlySetupError(null, "402 insufficient balance").titleKey,
    "quickSetup.error.quotaTitle",
  );
  assert.equal(
    formatFriendlySetupError({ status: "timeout", models: [] }).titleKey,
    "quickSetup.error.networkTitle",
  );
  assert.equal(
    formatFriendlySetupError(null, "HTTP 403 permission denied").titleKey,
    "quickSetup.error.accessTitle",
  );
  assert.equal(
    formatFriendlySetupError(null, "unexpected server error").titleKey,
    "quickSetup.error.genericTitle",
  );
});

test("selectChatModelIds and pickRecommendedModel exclude non-chat models lacking services metadata", () => {
  assert.equal(isLikelyChatModelId("text-embedding-3-small"), false);
  assert.equal(isLikelyChatModelId("text-embedding-3-large"), false);
  assert.equal(isLikelyChatModelId("voyage-3"), false);
  assert.equal(isLikelyChatModelId("voyage-code-3"), false);
  assert.equal(isLikelyChatModelId("gpt-4o-audio-preview"), false);
  assert.equal(isLikelyChatModelId("o4-mini-audio"), false);
  assert.equal(isLikelyChatModelId("gpt-4o-realtime-preview"), false);
  assert.equal(isLikelyChatModelId("BAAI/bge-m3"), false);
  assert.equal(isLikelyChatModelId("Qwen/Qwen3-Embedding-8B"), false);
  assert.equal(isLikelyChatModelId("whisper-1"), false);
  assert.equal(isLikelyChatModelId("tts-1"), false);
  assert.equal(isLikelyChatModelId("dall-e-3"), false);
  assert.equal(isLikelyChatModelId("omni-moderation-latest"), false);
  assert.equal(isLikelyChatModelId("gpt-5.4"), true);
  assert.equal(isLikelyChatModelId("MiniMax-M3"), true);
  assert.equal(isLikelyChatModelId("deepseek-chat"), true);

  // Explicit services metadata takes precedence; missing metadata falls back to heuristic.
  assert.deepEqual(
    selectChatModelIds([
      { id: "text-embedding-3-small" },
      { id: "voyage-3" },
      { id: "gpt-4o-audio-preview" },
      { id: "gpt-5.4" },
      { id: "whisper-1" },
      { id: "custom-embed-tagged-llm", services: ["llm"] },
      { id: "gpt-labeled-embedding", services: ["embedding"] },
    ]),
    ["gpt-5.4", "custom-embed-tagged-llm"],
  );

  // Explicit services: ["llm"] admissions must NOT be re-filtered out by pickRecommendedModel
  // even when their IDs trip the name heuristic (PR #2938 review regression).
  const openai = findQuickPreset("openai")!;
  const metadataAdmitted = selectChatModelIds([
    { id: "acme/chat-embed-v1", services: ["llm"] },
    { id: "my-video-assistant", services: ["llm"] },
  ]);
  assert.deepEqual(metadataAdmitted, ["acme/chat-embed-v1", "my-video-assistant"]);
  assert.equal(
    pickRecommendedModel(openai, metadataAdmitted),
    "acme/chat-embed-v1",
  );

  // Unfiltered fallback still prefers a chat-like ID over a non-chat ID when both are present.
  assert.equal(
    pickRecommendedModel(openai, ["text-embedding-3-small", "gpt-5.4"]),
    "gpt-5.4",
  );
  // When selectChatModelIds rejects all untagged non-chat models, fall back to the preset default.
  assert.equal(
    pickRecommendedModel(
      openai,
      selectChatModelIds([
        { id: "text-embedding-3-small" },
        { id: "voyage-3" },
        { id: "gpt-4o-audio-preview" },
      ]),
    ),
    openai.recommendedModels[0],
  );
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
