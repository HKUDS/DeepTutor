"use client";

import { useCallback, useEffect, useState } from "react";
import { Check, Loader2, Radio, Sparkles } from "lucide-react";

import { apiFetch, apiUrl } from "@/shared/api/client";
import { CodeBuddyAuthCard } from "./CodeBuddyAuthCard";
import { inputClass, selectClass, subPanelClass } from "./shared";

export interface RealtimeLayerSummary {
  talker?: { configured?: boolean; provider?: string; model?: string; voice?: string };
  dispatcher?: { configured?: boolean; binding?: string; model?: string; scoped?: boolean };
  thinker?: { configured?: boolean; binding?: string; model?: string; scoped?: boolean };
}

export interface RealtimeConfigPayload {
  realtime_voice: {
    configured: boolean;
    provider: string;
    endpoint_url: string;
    has_api_key: boolean;
    api_key_masked: string;
    model: string;
    voice: string;
    show_captions: boolean;
    default_pause_grace_ms: number;
    thinking_mode?: "auto" | "on" | "off";
    proactive_video?: boolean;
    models: Array<{ id: string; name: string; model: string; voice: string }>;
  };
  layer_assignments: {
    dispatcher: string;
    thinker: string;
  };
  resolved_layers: RealtimeLayerSummary;
  llm_choices: Array<{ value: string; label: string; model: string; service: string }>;
  voice_presets: string[];
}

const DEFAULT_GEMINI_MODELS = [
  { id: "gemini-4-live", name: "Gemini 4 Live", model: "models/gemini-4-live", voice: "Aoede" },
  { id: "gemini-3.8-live", name: "Gemini 3.8 Live", model: "models/gemini-3.8-live", voice: "Aoede" },
  {
    id: "gemini-3.1-flash-live-preview",
    name: "Gemini 3.1 Flash Live Preview",
    model: "models/gemini-3.1-flash-live-preview",
    voice: "Puck",
  },
];

export function RealtimeVoiceSettingsPanel({
  compact = false,
  onSaved,
}: {
  compact?: boolean;
  onSaved?: (payload: RealtimeConfigPayload) => void;
}) {
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [probing, setProbing] = useState(false);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const [provider, setProvider] = useState("gemini_live");
  const [endpointUrl, setEndpointUrl] = useState("");
  const [apiKeyInput, setApiKeyInput] = useState("");
  const [hasSavedKey, setHasSavedKey] = useState(false);
  const [model, setModel] = useState("models/gemini-4-live");
  const [voice, setVoice] = useState("Aoede");
  const [showCaptions, setShowCaptions] = useState(false);
  const [pauseGraceMs, setPauseGraceMs] = useState(750);
  const [thinkingMode, setThinkingMode] = useState<"auto" | "on" | "off">("auto");
  const [proactiveVideo, setProactiveVideo] = useState(true);
  const [dispatcherChoice, setDispatcherChoice] = useState("inherit");
  const [thinkerChoice, setThinkerChoice] = useState("inherit");
  const [liveModels, setLiveModels] = useState(DEFAULT_GEMINI_MODELS);
  const [llmChoices, setLlmChoices] = useState<RealtimeConfigPayload["llm_choices"]>([]);
  const [voicePresets, setVoicePresets] = useState<string[]>(["Aoede", "Puck", "Kore", "Charon", "Fenrir"]);
  const [resolvedLayers, setResolvedLayers] = useState<RealtimeLayerSummary>({});

  const applyPayload = useCallback((data: RealtimeConfigPayload) => {
    const rt = data.realtime_voice;
    setProvider(rt.provider || "gemini_live");
    setEndpointUrl(rt.endpoint_url || "");
    setHasSavedKey(Boolean(rt.has_api_key));
    setApiKeyInput("");
    setModel(rt.model || "models/gemini-4-live");
    setVoice(rt.voice || "Aoede");
    setShowCaptions(Boolean(rt.show_captions));
    setPauseGraceMs(Number(rt.default_pause_grace_ms || 750));
    setThinkingMode(
      rt.thinking_mode === "on" || rt.thinking_mode === "off" ? rt.thinking_mode : "auto",
    );
    setProactiveVideo(rt.proactive_video !== false);
    setDispatcherChoice(data.layer_assignments?.dispatcher || "inherit");
    setThinkerChoice(data.layer_assignments?.thinker || "inherit");
    setLlmChoices(data.llm_choices || []);
    setVoicePresets(data.voice_presets?.length ? data.voice_presets : ["Aoede", "Puck", "Kore"]);
    setResolvedLayers(data.resolved_layers || {});
    if (rt.models?.length) {
      setLiveModels(rt.models);
    }
  }, []);

  useEffect(() => {
    let active = true;
    setLoading(true);
    apiFetch(apiUrl("/api/voice/realtime/config"))
      .then(async (res) => {
        if (!res.ok) throw new Error(`加载实时语音配置失败 (${res.status})`);
        return (await res.json()) as RealtimeConfigPayload;
      })
      .then((data) => {
        if (active) applyPayload(data);
      })
      .catch((err: unknown) => {
        if (active) setErrorMsg(err instanceof Error ? err.message : "加载配置失败");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [applyPayload]);

  const handleProbe = async () => {
    setProbing(true);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      const res = await apiFetch(apiUrl("/api/voice/realtime/probe"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          provider,
          endpoint_url: endpointUrl,
          api_key: apiKeyInput.trim() || (hasSavedKey ? "***" : ""),
        }),
      });
      const body = await res.json();
      if (!res.ok) {
        throw new Error(body?.detail || `连通性测试失败 (${res.status})`);
      }
      if (Array.isArray(body.models) && body.models.length > 0) {
        const discovered = body.models.map((item: { id: string; name: string }) => ({
          id: item.id,
          name: item.name || item.id,
          model: item.id,
          voice,
        }));
        setLiveModels(discovered);
        if (!discovered.some((d: { model: string }) => d.model === model)) {
          setModel(discovered[0].model);
        }
      }
      setStatusMsg(body.message || "连通性测试成功");
    } catch (err: unknown) {
      setErrorMsg(err instanceof Error ? err.message : "连通性测试失败");
    } finally {
      setProbing(false);
    }
  };

  const handleSave = async () => {
    setSaving(true);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      const res = await apiFetch(apiUrl("/api/voice/realtime/config"), {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          provider,
          endpoint_url: endpointUrl,
          api_key: apiKeyInput.trim() ? apiKeyInput.trim() : hasSavedKey ? "***" : "",
          model,
          voice,
          show_captions: showCaptions,
          default_pause_grace_ms: pauseGraceMs,
          thinking_mode: thinkingMode,
          proactive_video: proactiveVideo,
          dispatcher_choice: dispatcherChoice,
          thinker_choice: thinkerChoice,
          models: liveModels,
        }),
      });
      const body = await res.json();
      if (!res.ok) {
        throw new Error(body?.detail || `保存失败 (${res.status})`);
      }
      const saved = body as RealtimeConfigPayload;
      applyPayload(saved);
      setStatusMsg("已保存并立即生效");
      onSaved?.(saved);
    } catch (err: unknown) {
      setErrorMsg(err instanceof Error ? err.message : "保存失败");
    } finally {
      setSaving(false);
    }
  };

  if (loading) {
    return (
      <div className="flex items-center gap-2 rounded-xl border border-[var(--border)]/60 p-4 text-[13px] text-[var(--muted-foreground)]">
        <Loader2 size={15} className="animate-spin" />
        <span>正在加载实时语音与三层模型配置…</span>
      </div>
    );
  }

  return (
    <section className={compact ? "space-y-4" : "mb-8 space-y-5"}>
      {!compact && (
        <div>
          <h2 className="text-[15px] font-semibold tracking-tight text-[var(--foreground)]">
            实时语音与多层协同教学 (Live)
          </h2>
          <p className="mt-1 text-[12.5px] leading-relaxed text-[var(--muted-foreground)]">
            配置全双工语音前台（Layer 1）、中央白板调度快模型（Layer 2）与后台深度思考强模型（Layer 3），所有修改同时作用于聊天入口的 Live 舞台。
          </p>
        </div>
      )}

      {/* 三层模型总览条 */}
      <div className={`${subPanelClass} grid gap-2 p-3.5 sm:grid-cols-3`}>
        <div className="rounded-lg bg-[var(--background)]/80 px-3 py-2">
          <div className="text-[11px] font-medium text-[var(--muted-foreground)]">Layer 1 · 实时语音前台</div>
          <div className="mt-0.5 truncate text-[12.5px] font-semibold text-[var(--foreground)]">
            {resolvedLayers.talker?.model || model || "local_duplex"}
          </div>
        </div>
        <div className="rounded-lg bg-[var(--background)]/80 px-3 py-2">
          <div className="text-[11px] font-medium text-[var(--muted-foreground)]">Layer 2 · 白板调度器</div>
          <div className="mt-0.5 truncate text-[12.5px] font-semibold text-[var(--foreground)]">
            {resolvedLayers.dispatcher?.model || "跟随主对话模型"}
          </div>
        </div>
        <div className="rounded-lg bg-[var(--background)]/80 px-3 py-2">
          <div className="text-[11px] font-medium text-[var(--muted-foreground)]">Layer 3 · 深度思考大脑</div>
          <div className="mt-0.5 truncate text-[12.5px] font-semibold text-[var(--foreground)]">
            {resolvedLayers.thinker?.model || "跟随主对话模型"}
          </div>
        </div>
      </div>

      {/* Layer 1 语音前台设置 */}
      <div className="space-y-3.5 rounded-xl border border-[var(--border)]/60 bg-[var(--card)]/40 p-4">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2 text-[13.5px] font-semibold text-[var(--foreground)]">
            <Radio size={15} />
            <span>Layer 1 · 实时语音引擎 (Talker)</span>
          </div>
          <button
            type="button"
            onClick={() => void handleProbe()}
            disabled={probing}
            className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--border)] bg-[var(--background)] px-3 py-1.5 text-[12px] font-medium text-[var(--foreground)] transition-colors hover:bg-[var(--muted)]/50 disabled:opacity-50"
          >
            {probing ? <Loader2 size={13} className="animate-spin" /> : null}
            <span>{probing ? "探测中…" : "测试连通性并拉取模型"}</span>
          </button>
        </div>

        <div className="grid gap-3 sm:grid-cols-2">
          <label className="block space-y-1">
            <span className="text-[12px] font-medium text-[var(--muted-foreground)]">语音引擎协议</span>
            <select
              className={selectClass}
              value={provider}
              onChange={(e) => setProvider(e.target.value)}
            >
              <option value="gemini_live">Google Gemini Live (BidiGenerateContent)</option>
              <option value="remote_omni">OpenAI Realtime / 兼容全双工网关</option>
              <option value="reverse_gpu_worker">远端 GPU Worker (反向连接)</option>
              <option value="local_duplex">本地规则演示 (无需密钥)</option>
            </select>
          </label>

          <label className="block space-y-1">
            <span className="text-[12px] font-medium text-[var(--muted-foreground)]">
              API Key {hasSavedKey ? "（已保存，留空保持不变）" : ""}
            </span>
            <input
              type="password"
              className={inputClass}
              value={apiKeyInput}
              onChange={(e) => setApiKeyInput(e.target.value)}
              placeholder={hasSavedKey ? "••••••••••••••••（已安全存储）" : "输入 Gemini / Realtime API Key"}
            />
          </label>

          <label className="block space-y-1">
            <span className="text-[12px] font-medium text-[var(--muted-foreground)]">实时语音模型</span>
            <select
              className={selectClass}
              value={model}
              onChange={(e) => setModel(e.target.value)}
            >
              {liveModels.map((item) => (
                <option key={item.model} value={item.model}>
                  {item.name || item.model}
                </option>
              ))}
              {model && !liveModels.some((item) => item.model === model) ? (
                <option value={model}>{model}</option>
              ) : null}
            </select>
          </label>

          <label className="block space-y-1">
            <span className="text-[12px] font-medium text-[var(--muted-foreground)]">音色 (Voice)</span>
            <select
              className={selectClass}
              value={voice}
              onChange={(e) => setVoice(e.target.value)}
            >
              {voicePresets.map((preset) => (
                <option key={preset} value={preset}>
                  {preset}
                </option>
              ))}
            </select>
          </label>
        </div>

        {provider === "remote_omni" ? (
          <label className="block space-y-1">
            <span className="text-[12px] font-medium text-[var(--muted-foreground)]">WebSocket Endpoint URL</span>
            <input
              type="text"
              className={inputClass}
              value={endpointUrl}
              onChange={(e) => setEndpointUrl(e.target.value)}
              placeholder="wss://api.openai.com/v1/realtime"
            />
          </label>
        ) : null}
      </div>

      {/* Layer 2 & Layer 3 模型选择 */}
      <div className="space-y-3.5 rounded-xl border border-[var(--border)]/60 bg-[var(--card)]/40 p-4">
        <div className="flex items-center gap-2 text-[13.5px] font-semibold text-[var(--foreground)]">
          <Sparkles size={15} />
          <span>Layer 2 & Layer 3 · 白板调度与深度思考模型</span>
        </div>

        <div className="grid gap-3 sm:grid-cols-2">
          <label className="block space-y-1">
            <span className="text-[12px] font-medium text-[var(--muted-foreground)]">
              Layer 2 · 中央白板调度快模型 (Dispatcher)
            </span>
            <select
              className={selectClass}
              value={dispatcherChoice}
              onChange={(e) => setDispatcherChoice(e.target.value)}
            >
              <option value="inherit">跟随当前语言模型</option>
              <option value="global">跟随全局任务模型</option>
              {llmChoices.map((choice) => (
                <option key={`disp-${choice.value}`} value={choice.value}>
                  {choice.label}
                </option>
              ))}
            </select>
          </label>

          <label className="block space-y-1">
            <span className="text-[12px] font-medium text-[var(--muted-foreground)]">
              Layer 3 · 深度思考与引导模型 (Thinker)
            </span>
            <select
              className={selectClass}
              value={thinkerChoice}
              onChange={(e) => setThinkerChoice(e.target.value)}
            >
              <option value="inherit">跟随当前语言模型</option>
              <option value="global">跟随全局任务模型</option>
              {llmChoices.map((choice) => (
                <option key={`think-${choice.value}`} value={choice.value}>
                  {choice.label}
                </option>
              ))}
            </select>
          </label>
        </div>

        {(resolvedLayers.dispatcher?.binding === "codebuddy" ||
          resolvedLayers.thinker?.binding === "codebuddy") && (
          <div className="pt-1">
            <CodeBuddyAuthCard />
          </div>
        )}
      </div>

      {/* 交互偏好 */}
      <div className="space-y-3 rounded-xl border border-[var(--border)]/60 bg-[var(--card)]/40 p-4">
        <div className="flex items-start justify-between gap-4">
          <div className="min-w-0 flex-1">
            <div className="text-[13px] font-medium text-[var(--foreground)]">画面底部显示实时字幕</div>
            <p className="mt-0.5 text-[12px] text-[var(--muted-foreground)]">
              默认关闭以保持白板纯净不干扰思考；关闭时对话内容仍会完整保存到历史记录。
            </p>
          </div>
          <button
            type="button"
            role="switch"
            aria-checked={showCaptions}
            aria-label="画面底部显示实时字幕"
            onClick={() => setShowCaptions((v) => !v)}
            className={`relative mt-0.5 inline-flex h-5 w-9 shrink-0 items-center rounded-full transition-colors ${
              showCaptions ? "bg-[var(--foreground)]" : "bg-[var(--border)]"
            }`}
          >
            <span
              className={`inline-block h-4 w-4 transform rounded-full bg-[var(--background)] shadow-sm transition-transform ${
                showCaptions ? "translate-x-4" : "translate-x-0.5"
              }`}
            />
          </button>
        </div>

        <label className="block space-y-1">
          <span className="text-[12px] font-medium text-[var(--muted-foreground)]">
            解题模型思维链策略 (CoT)
          </span>
          <select
            className={selectClass}
            value={thinkingMode}
            onChange={(e) =>
              setThinkingMode(
                e.target.value === "on" || e.target.value === "off" ? e.target.value : "auto",
              )
            }
          >
            <option value="auto">自动判断（由语音主模型按题目难度决定）</option>
            <option value="on">始终开启思维链（深度演算优先）</option>
            <option value="off">关闭思维链（极速直答优先）</option>
          </select>
        </label>

        <div className="flex items-start justify-between gap-4">
          <div className="min-w-0 flex-1">
            <div className="text-[13px] font-medium text-[var(--foreground)]">
              主动看画板点拨 (Proactive Video)
            </div>
            <p className="mt-0.5 text-[12px] text-[var(--muted-foreground)]">
              在自由白板手写停笔或共享屏幕变化时静默观察，仅在必要时主动轻声提醒。
            </p>
          </div>
          <button
            type="button"
            role="switch"
            aria-checked={proactiveVideo}
            aria-label="主动看画板点拨"
            onClick={() => setProactiveVideo((v) => !v)}
            className={`relative mt-0.5 inline-flex h-5 w-9 shrink-0 items-center rounded-full transition-colors ${
              proactiveVideo ? "bg-[var(--foreground)]" : "bg-[var(--border)]"
            }`}
          >
            <span
              className={`inline-block h-4 w-4 transform rounded-full bg-[var(--background)] shadow-sm transition-transform ${
                proactiveVideo ? "translate-x-4" : "translate-x-0.5"
              }`}
            />
          </button>
        </div>

        <label className="block space-y-1">
          <span className="text-[12px] font-medium text-[var(--muted-foreground)]">默认停顿思考宽限</span>
          <select
            className={selectClass}
            value={String(pauseGraceMs)}
            onChange={(e) => setPauseGraceMs(Number(e.target.value))}
          >
            <option value="750">标准口语对话 (0.75 秒)</option>
            <option value="1800">讲题思考缓冲 (1.8 秒)</option>
            <option value="3000">背诵抽查宽限 (3.0 秒)</option>
          </select>
        </label>
      </div>

      {errorMsg ? (
        <div className="rounded-lg border border-red-500/30 bg-red-500/10 px-3 py-2 text-[12.5px] text-red-600 dark:text-red-400">
          {errorMsg}
        </div>
      ) : null}
      {statusMsg ? (
        <div className="flex items-center gap-1.5 rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-3 py-2 text-[12.5px] text-emerald-700 dark:text-emerald-400">
          <Check size={14} />
          <span>{statusMsg}</span>
        </div>
      ) : null}

      <div className="flex justify-end">
        <button
          type="button"
          onClick={() => void handleSave()}
          disabled={saving}
          className="inline-flex items-center gap-2 rounded-lg bg-[var(--foreground)] px-4 py-2 text-[13px] font-medium text-[var(--background)] transition-opacity hover:opacity-90 disabled:opacity-50"
        >
          {saving ? <Loader2 size={14} className="animate-spin" /> : null}
          <span>{saving ? "保存中…" : "保存 Live 设置"}</span>
        </button>
      </div>
    </section>
  );
}

export default RealtimeVoiceSettingsPanel;
