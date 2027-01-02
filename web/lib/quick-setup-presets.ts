export interface QuickProviderRegion {
  id: string;
  labelKey: string;
  baseUrl: string;
  keyUrl: string;
}

/** What setup knows about a common vendor beyond its connection. */
export interface QuickProviderPreset {
  id: string;
  taglineKey: string;
  keyUrl: string;
  /** Chat models to suggest, best first. */
  recommendedModels: string[];
  /** Separate platforms under one brand, each with its own keys. */
  regions?: QuickProviderRegion[];
}

export const QUICK_PROVIDERS: QuickProviderPreset[] = [
  {
    id: "deeptutor",
    taglineKey: "quickSetup.vendor.deeptutor.tagline",
    keyUrl:
      "https://deeptutor.studio/cloud/api-keys?utm_source=deeptutor-oss&utm_medium=app&utm_content=api-key",
    recommendedModels: ["deepseek-v4-1-flash", "qwen3-8-flash", "glm-5-3-flash"],
  },
  {
    id: "deepseek",
    taglineKey: "quickSetup.vendor.deepseek.tagline",
    keyUrl: "https://platform.deepseek.com/api_keys",
    recommendedModels: ["deepseek-flash", "deepseek-v4-pro"],
  },
  {
    id: "dashscope",
    taglineKey: "quickSetup.vendor.dashscope.tagline",
    keyUrl: "https://bailian.console.aliyun.com/?apiKey=1",
    recommendedModels: ["qwen3.7-plus", "qwen4-max", "qwen3.8-flash"],
  },
  {
    id: "siliconflow",
    taglineKey: "quickSetup.vendor.siliconflow.tagline",
    keyUrl: "https://cloud.siliconflow.cn/account/ak",
    recommendedModels: [
      "deepseek-ai/DeepSeek-V4.1-Flash",
      "zai-org/GLM-5.3-Flash",
      "Qwen/Qwen3.8-27B",
    ],
    // The .cn and .com platforms are separate accounts; a key from one is
    // rejected by the other, so the console link and endpoint move together.
    regions: [
      {
        id: "cn",
        labelKey: "quickSetup.region.siliconflow.cn",
        baseUrl: "https://api.siliconflow.cn/v1",
        keyUrl: "https://cloud.siliconflow.cn/account/ak",
      },
      {
        id: "global",
        labelKey: "quickSetup.region.siliconflow.global",
        baseUrl: "https://api.siliconflow.com/v1",
        keyUrl: "https://cloud.siliconflow.com/account/ak",
      },
    ],
  },
  {
    id: "zhipu",
    taglineKey: "quickSetup.vendor.zhipu.tagline",
    keyUrl: "https://open.bigmodel.cn/usercenter/apikeys",
    recommendedModels: ["glm-5.3-flash", "glm-5.4", "glm-4.7-flash"],
  },
  {
    id: "moonshot",
    taglineKey: "quickSetup.vendor.moonshot.tagline",
    keyUrl: "https://platform.moonshot.cn/console/api-keys",
    recommendedModels: ["kimi-k3.2-flash", "kimi-k3.1-pro", "kimi-k3"],
  },
  {
    id: "volcengine",
    taglineKey: "quickSetup.vendor.volcengine.tagline",
    keyUrl: "https://console.volcengine.com/ark/region:ark+cn-beijing/apiKey",
    recommendedModels: [
      "doubao-seed-2-1-lite-260915",
      "doubao-seed-2-2-turbo-261215",
      "doubao-seed-2-0-mini-260428",
    ],
  },
  {
    id: "minimax",
    taglineKey: "quickSetup.vendor.minimax.tagline",
    keyUrl: "https://platform.minimax.io/user-center/basic-information/interface-key",
    recommendedModels: ["MiniMax-M3.1-Flash", "MiniMax-M3", "MiniMax-M4"],
    regions: [
      {
        id: "cn",
        labelKey: "quickSetup.region.minimax.cn",
        baseUrl: "https://api.minimaxi.com/v1",
        keyUrl: "https://platform.minimaxi.com/user-center/basic-information/interface-key",
      },
      {
        id: "global",
        labelKey: "quickSetup.region.minimax.global",
        baseUrl: "https://api.minimax.io/v1",
        keyUrl: "https://platform.minimax.io/user-center/basic-information/interface-key",
      },
    ],
  },
  {
    id: "qianfan",
    taglineKey: "quickSetup.vendor.qianfan.tagline",
    keyUrl: "https://console.bce.baidu.com/qianfan/ais/console/apiKey",
    recommendedModels: ["ernie-5.1"],
  },
  {
    id: "openai",
    taglineKey: "quickSetup.vendor.openai.tagline",
    keyUrl: "https://platform.openai.com/api-keys",
    recommendedModels: ["gpt-6.2-sol", "gpt-6.3-astra", "gpt-6-luna"],
  },
  {
    id: "anthropic",
    taglineKey: "quickSetup.vendor.anthropic.tagline",
    keyUrl: "https://console.anthropic.com/settings/keys",
    recommendedModels: ["claude-sonnet-5-6", "claude-opus-5-6", "claude-haiku-5-5"],
  },
  {
    id: "gemini",
    taglineKey: "quickSetup.vendor.gemini.tagline",
    keyUrl: "https://aistudio.google.com/apikey",
    recommendedModels: ["gemini-helium", "gemini-4-carbon", "gemini-3.5-flash-lite"],
  },
  {
    id: "openrouter",
    taglineKey: "quickSetup.vendor.openrouter.tagline",
    keyUrl: "https://openrouter.ai/keys",
    recommendedModels: [
      "google/gemini-helium",
      "openai/gpt-6.3-astra",
      "deepseek/deepseek-v4.1-flash",
    ],
  },
];

/** Where each search engine hands out keys; model vendors use their preset. */
const SEARCH_KEY_URLS: Readonly<Record<string, string>> = {
  aliyun_iqs: "https://iqs.console.aliyun.com/overview",
  bocha: "https://open.bochaai.com/api-keys",
  brave: "https://api-dashboard.search.brave.com/app/keys",
  doubao: "https://ark.volcengine.com/region:cn-beijing/apikey",
  doubao_custom: "https://console.volcengine.com/search-infinity/api-key?tab=post_paid",
  exa: "https://dashboard.exa.ai/api-keys",
  firecrawl: "https://www.firecrawl.dev/app/api-keys",
  jina: "https://jina.ai/api-key/",
  kagi: "https://kagi.com/api",
  linkup: "https://app.linkup.so/",
  openai_responses: "https://platform.openai.com/api-keys",
  parallel: "https://platform.parallel.ai/",
  perplexity: "https://console.perplexity.ai/project/keys",
  perplexity_search: "https://console.perplexity.ai/project/keys",
  qiniu_search: "https://portal.qiniu.com/ai-inference/api-key",
  searchapi: "https://www.searchapi.io/users/sign_up",
  serpapi: "https://serpapi.com/manage-api-key",
  serper: "https://serper.dev/signup",
  serply: "https://app.serply.io/users/sign_up",
  specstream: "https://specstream.ai/workspace/keys",
  tavily: "https://app.tavily.com/",
  tencent_search: "https://console.cloud.tencent.com/wsapi/apikey",
  valyu: "https://platform.valyu.ai/",
  you: "https://you.com/platform",
};

/** The page a vendor hands out keys on. */
export function keyPageUrl(providerId: string): string | undefined {
  return findQuickPreset(providerId)?.keyUrl ?? SEARCH_KEY_URLS[providerId];
}

/** The vendor a pasted key can only belong to, when its prefix says so. */
export function vendorForKey(key: string): string | null {
  return key.trim().startsWith("sk-dt-") ? "deeptutor" : null;
}

/** Vendors to list first: the ones people in this interface language use most. */
export function featuredProviderIds(language: string): string[] {
  return language.toLowerCase().startsWith("zh")
    ? ["deepseek", "dashscope", "zhipu", "moonshot", "volcengine", "minimax"]
    : ["openai", "anthropic", "gemini", "openrouter", "deepseek"];
}

export function findQuickPreset(providerId: string): QuickProviderPreset | undefined {
  return QUICK_PROVIDERS.find((item) => item.id === providerId);
}

/**
 * Resolve the active region for a multi-region provider (e.g. MiniMax CN vs Global).
 * Defaults to China when the UI language is Chinese and International otherwise,
 * ensuring the API key console URL and API endpoint always belong to the same region.
 */
/** A vendor path on another region's host; every region serves the same paths. */
export function regionUrl(region: QuickProviderRegion, url: string): string {
  return new URL(region.baseUrl).origin + new URL(url).pathname;
}

/** The region an address belongs to, told apart by host. */
export function regionOfUrl(
  preset: QuickProviderPreset | undefined,
  url: string,
): QuickProviderRegion | undefined {
  if (!URL.canParse(url)) return undefined;
  const { origin } = new URL(url);
  return preset?.regions?.find((region) => new URL(region.baseUrl).origin === origin);
}

export function resolveQuickPresetRegion(
  preset: QuickProviderPreset,
  selectedRegionId: string | null | undefined,
  language: string,
): QuickProviderRegion | null {
  const regions = preset.regions;
  if (!regions || regions.length === 0) return null;
  if (selectedRegionId) {
    const matched = regions.find((region) => region.id === selectedRegionId);
    if (matched) return matched;
  }
  const preferredId = language.toLowerCase().startsWith("zh") ? "cn" : "global";
  return regions.find((region) => region.id === preferredId) ?? regions[0];
}
