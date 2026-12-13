"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { createPortal } from "react-dom";
import {
  ArrowUp,
  Camera,
  FileUp,
  ImagePlus,
  Keyboard,
  Mic,
  MicOff,
  MonitorUp,
  PhoneOff,
  PictureInPicture2,
  Pin,
  Plus,
  Settings2,
  Square,
  X,
} from "lucide-react";

import RealtimeVoiceSettingsPanel from "@/components/settings/RealtimeVoiceSettingsPanel";
import Tooltip from "@/shared/ui/Tooltip";
import LiveHtmlSandbox from "./LiveHtmlSandbox";
import StageOverlaySvg from "./StageOverlaySvg";
import type { RealtimeStageController } from "./useRealtimeStage";

export default function RealtimeCoControlPanel({
  controller,
  onClose,
}: {
  controller: RealtimeStageController;
  onClose: () => void;
}) {
  const [plusMenuOpen, setPlusMenuOpen] = useState(false);
  const [keyboardOpen, setKeyboardOpen] = useState(false);
  const [quickPrefsOpen, setQuickPrefsOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [draft, setDraft] = useState("");
  const [dismissedCaptionKey, setDismissedCaptionKey] = useState("");
  const [dismissedHint, setDismissedHint] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const imageInputRef = useRef<HTMLInputElement | null>(null);
  const docInputRef = useRef<HTMLInputElement | null>(null);
  const pipVideoRef = useRef<HTMLVideoElement | null>(null);

  const {
    connected,
    connecting,
    sessionState,
    transcript,
    overlay,
    sandboxHtml,
    sandboxSceneId,
    sandboxCommands,
    micActive,
    cameraActive,
    screenShareActive,
    videoStream,
    companionOpen,
    showCaptions,
    thinkingMode,
    proactiveVideo,
    teachingStyle,
    pauseTolerance,
    standbyActive,
    solverThinking,
    layers,
    layerActivity,
    stageBuildingTopic,
    handoffPrompt,
    activeHint,
    lastError,
    sendText,
    sendUiEvent,
    sendStageState,
    sendStageVisualFrame,
    applyLocalOverlay,
    triggerBargeIn,
    toggleMic,
    toggleCamera,
    toggleScreenShare,
    toggleCompanion,
    captureFrameToStage,
    uploadFiles,
    updateLivePrefs,
    refreshConfig,
  } = controller;

  const isBusy = sessionState === "SPEAKING" || sessionState === "THINKING";
  const glowActive = isBusy || micActive || cameraActive || screenShareActive;

  useEffect(() => {
    const el = pipVideoRef.current;
    if (!el) return;
    if (videoStream) {
      el.srcObject = videoStream;
      void Promise.resolve(el.play?.()).catch(() => {});
    } else {
      el.srcObject = null;
    }
  }, [videoStream]);

  const latestEntry = (() => {
    for (let i = transcript.length - 1; i >= 0; i -= 1) {
      if (transcript[i]?.role === "assistant" && transcript[i]?.text) {
        return transcript[i];
      }
    }
    return null;
  })();
  const latestCaption = latestEntry?.text ?? "";
  const captionKey = latestEntry ? `${latestEntry.id}:${latestEntry.text}` : "";
  const captionVisible = showCaptions && Boolean(latestCaption) && dismissedCaptionKey !== captionKey;

  useEffect(() => {
    if (!captionKey || !showCaptions) return undefined;
    const timer = setTimeout(() => {
      setDismissedCaptionKey(captionKey);
    }, 6000);
    return () => clearTimeout(timer);
  }, [captionKey, showCaptions]);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        if (settingsOpen) {
          setSettingsOpen(false);
          return;
        }
        if (quickPrefsOpen) {
          setQuickPrefsOpen(false);
          return;
        }
        if (keyboardOpen) {
          setKeyboardOpen(false);
          return;
        }
        onClose();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [keyboardOpen, onClose, quickPrefsOpen, settingsOpen]);

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    const value = (draft || inputRef.current?.value || "").trim();
    if (!value) return;
    sendText(value);
    setDraft("");
    if (inputRef.current) {
      inputRef.current.value = "";
    }
  };

  const layerTooltip = [
    `Talker: ${layers.talker?.model || "local_duplex"}`,
    `Dispatcher: ${layers.dispatcher?.model || "inherit"}`,
    `Thinker: ${layers.thinker?.model || "inherit"}`,
  ].join(" | ");

  const panelContent = (
    <section
      data-testid="realtime-co-control-panel"
      aria-label="实时语音与中央互动白板"
      className="fixed inset-0 z-[1200] overflow-hidden bg-[var(--background)] text-[var(--foreground)]"
    >
      {/* 左上角一键快捷调节胶囊（思考开关 / 主动看画板 / 字幕 / 待机状态） */}
      <div className="absolute left-5 top-4 z-30">
        <Tooltip label={layerTooltip} side="bottom">
          <button
            type="button"
            data-testid="realtime-quick-prefs-trigger"
            onClick={() => setQuickPrefsOpen((v) => !v)}
            aria-label="快捷调节解题思考与视觉偏好"
            className="inline-flex items-center gap-2 rounded-full border border-[var(--border)] bg-[var(--card)]/90 px-3.5 py-1.5 text-[12px] font-medium text-[var(--muted-foreground)] backdrop-blur-sm transition-colors hover:bg-[var(--secondary)] hover:text-[var(--foreground)]"
          >
            <span
              className={`h-2 w-2 rounded-full ${
                standbyActive
                  ? "bg-amber-400"
                  : connecting
                    ? "animate-pulse bg-[var(--warning)]"
                    : connected
                      ? isBusy || solverThinking || layerActivity
                        ? "animate-pulse bg-[var(--primary)]"
                        : "bg-[var(--success)]"
                      : "bg-[var(--muted-foreground)]/50"
              }`}
            />
            <span>{layers.talker?.model?.replace(/^models\//, "") || "Live"}</span>
            <span className="h-3 w-px bg-[var(--border)]" />
            <span className="text-[11px] font-semibold text-[var(--foreground)]">
              {standbyActive
                ? "安静待机"
                : solverThinking
                  ? "思考演算中…"
                  : thinkingMode === "on"
                    ? "思考:开启"
                    : thinkingMode === "off"
                      ? "思考:直答"
                      : "思考:自动"}
            </span>
          </button>
        </Tooltip>

        {quickPrefsOpen ? (
          <div
            data-testid="realtime-quick-prefs-popover"
            className="mt-2 w-64 rounded-2xl border border-[var(--border)] bg-[var(--card)]/98 p-3.5 shadow-[var(--shadow-raised)] backdrop-blur-md"
          >
            <div className="space-y-3">
              <div>
                <div className="text-[11.5px] font-semibold text-[var(--foreground)]">
                  解题思考模式 (CoT)
                </div>
                <div className="mt-1.5 grid grid-cols-3 gap-1 rounded-xl bg-[var(--secondary)] p-1">
                  {(
                    [
                      ["auto", "自动"],
                      ["on", "开启"],
                      ["off", "直答"],
                    ] as const
                  ).map(([mode, label]) => (
                    <button
                      key={mode}
                      type="button"
                      data-testid={`thinking-mode-${mode}`}
                      onClick={() => updateLivePrefs({ thinkingMode: mode })}
                      className={`rounded-lg py-1 text-[11.5px] font-medium transition-colors ${
                        thinkingMode === mode
                          ? "bg-[var(--card)] text-[var(--foreground)] shadow-xs"
                          : "text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
                      }`}
                    >
                      {label}
                    </button>
                  ))}
                </div>
                <p className="mt-1 text-[11px] leading-snug text-[var(--muted-foreground)]">
                  自动：由语音主模型按题目难度决定是否开启思维链。
                </p>
              </div>

              <div className="border-t border-[var(--border)]/70 pt-2.5">
                <div className="mb-1.5 text-[11px] font-medium text-[var(--muted-foreground)]">
                  个人授课风格
                </div>
                <div className="grid grid-cols-3 gap-1 rounded-xl bg-[var(--secondary)]/80 p-1">
                  {(
                    [
                      ["adaptive", "自适应"],
                      ["lecture_first", "先讲透"],
                      ["socratic", "启发追问"],
                    ] as const
                  ).map(([val, label]) => (
                    <button
                      key={val}
                      type="button"
                      data-testid={`teaching-style-${val}`}
                      onClick={() => updateLivePrefs({ teachingStyle: val })}
                      className={`rounded-lg py-1 text-[11.5px] font-medium transition-colors ${
                        teachingStyle === val
                          ? "bg-[var(--card)] text-[var(--primary)] shadow-sm"
                          : "text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
                      }`}
                    >
                      {label}
                    </button>
                  ))}
                </div>
              </div>

              <div>
                <div className="mb-1.5 text-[11px] font-medium text-[var(--muted-foreground)]">
                  思考停顿容忍
                </div>
                <div className="grid grid-cols-3 gap-1 rounded-xl bg-[var(--secondary)]/80 p-1">
                  {(
                    [
                      ["fast", "灵敏快答"],
                      ["balanced", "均衡"],
                      ["patient", "耐心思考"],
                    ] as const
                  ).map(([val, label]) => (
                    <button
                      key={val}
                      type="button"
                      data-testid={`pause-tolerance-${val}`}
                      onClick={() => updateLivePrefs({ pauseTolerance: val })}
                      className={`rounded-lg py-1 text-[11.5px] font-medium transition-colors ${
                        pauseTolerance === val
                          ? "bg-[var(--card)] text-[var(--primary)] shadow-sm"
                          : "text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
                      }`}
                    >
                      {label}
                    </button>
                  ))}
                </div>
              </div>

              <div className="flex items-center justify-between gap-2 border-t border-[var(--border)]/70 pt-2.5">
                <div className="min-w-0">
                  <div className="text-[12px] font-medium text-[var(--foreground)]">
                    主动看画板点拨
                  </div>
                  <div className="text-[10.5px] text-[var(--muted-foreground)]">
                    停笔后静默观察，必要时轻声提示
                  </div>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={proactiveVideo}
                  data-testid="toggle-proactive-video"
                  onClick={() => updateLivePrefs({ proactiveVideo: !proactiveVideo })}
                  className={`relative inline-flex h-5 w-9 shrink-0 items-center rounded-full transition-colors ${
                    proactiveVideo ? "bg-[var(--primary)]" : "bg-[var(--border)]"
                  }`}
                >
                  <span
                    className={`inline-block h-4 w-4 transform rounded-full bg-[var(--card)] shadow-sm transition-transform ${
                      proactiveVideo ? "translate-x-4" : "translate-x-0.5"
                    }`}
                  />
                </button>
              </div>

              <div className="flex items-center justify-between gap-2">
                <span className="text-[12px] font-medium text-[var(--foreground)]">
                  底部实时字幕
                </span>
                <button
                  type="button"
                  role="switch"
                  aria-checked={showCaptions}
                  data-testid="toggle-live-captions"
                  onClick={() => updateLivePrefs({ showCaptions: !showCaptions })}
                  className={`relative inline-flex h-5 w-9 shrink-0 items-center rounded-full transition-colors ${
                    showCaptions ? "bg-[var(--primary)]" : "bg-[var(--border)]"
                  }`}
                >
                  <span
                    className={`inline-block h-4 w-4 transform rounded-full bg-[var(--card)] shadow-sm transition-transform ${
                      showCaptions ? "translate-x-4" : "translate-x-0.5"
                    }`}
                  />
                </button>
              </div>

              <button
                type="button"
                onClick={() => {
                  setQuickPrefsOpen(false);
                  setSettingsOpen(true);
                }}
                className="w-full rounded-xl border border-[var(--border)] py-1.5 text-[11.5px] font-medium text-[var(--muted-foreground)] transition-colors hover:bg-[var(--secondary)] hover:text-[var(--foreground)]"
              >
                更多三层模型设置…
              </button>
            </div>
          </div>
        ) : null}
      </div>

      {/* 顶部居中屏幕共享显式状态指示条（仅在真正共享屏幕时出现） */}
      {screenShareActive ? (
        <button
          type="button"
          onClick={() => void toggleScreenShare()}
          data-testid="screen-share-indicator"
          aria-label="正在共享屏幕，点击停止共享"
          className="absolute left-1/2 top-4 z-30 inline-flex -translate-x-1/2 items-center gap-2 rounded-full border border-red-500/40 bg-red-600/90 px-3.5 py-1.5 text-[12px] font-medium text-white shadow-sm backdrop-blur-sm transition-colors hover:bg-red-600"
        >
          <span className="h-2 w-2 animate-pulse rounded-full bg-white" />
          <span>正在共享屏幕 · 停止共享</span>
        </button>
      ) : null}

      {/* 右上角完成退出按钮 */}
      <button
        type="button"
        onClick={onClose}
        aria-label="结束并回到对话"
        data-testid="close-realtime-stage"
        className="absolute right-5 top-4 z-30 rounded-full border border-[var(--border)] bg-[var(--card)]/90 px-4 py-1.5 text-[13px] font-medium text-[var(--foreground)] backdrop-blur-sm transition-colors hover:bg-[var(--secondary)]"
      >
        完成
      </button>

      {/* 摄像头 / 屏幕共享画中画小窗（含一键定格到中央白板） */}
      {(cameraActive || screenShareActive) && videoStream ? (
        <div
          data-testid="realtime-pip-preview"
          className="absolute right-5 top-16 z-30 w-48 overflow-hidden rounded-2xl border border-[var(--border)] bg-black shadow-lg"
        >
          <video
            ref={pipVideoRef}
            muted
            playsInline
            autoPlay
            className="h-28 w-full object-cover"
          />
          <div className="flex items-center justify-between gap-1 bg-black/80 px-2.5 py-1.5 text-[11px] text-white">
            <span className="truncate">{screenShareActive ? "屏幕共享中" : "摄像头看题中"}</span>
            <div className="flex shrink-0 items-center gap-1">
              <button
                type="button"
                onClick={captureFrameToStage}
                data-testid="capture-frame-button"
                className="inline-flex items-center gap-1 rounded-full bg-[var(--primary)] px-2 py-0.5 text-[11px] font-medium text-[var(--primary-foreground)] hover:opacity-90"
              >
                <Pin size={11} />
                <span>定格</span>
              </button>
              <button
                type="button"
                onClick={() => void (screenShareActive ? toggleScreenShare() : toggleCamera())}
                data-testid="stop-video-share-button"
                className="inline-flex items-center rounded-full bg-white/15 px-2 py-0.5 text-[11px] font-medium text-white hover:bg-red-500/90"
              >
                停止
              </button>
            </div>
          </div>
        </div>
      ) : null}

      {/* 中央主互动白板（占据画幅绝对中心） */}
      <div
        data-testid="center-board-frame"
        className="absolute inset-x-4 bottom-24 top-14 mx-auto flex max-w-[1160px] flex-col overflow-hidden rounded-[24px] border border-[var(--border)] bg-[var(--card)] shadow-[0_8px_30px_rgba(28,24,22,0.05)] dark:shadow-[0_12px_36px_rgba(0,0,0,0.3)]"
      >
        {stageBuildingTopic && sandboxHtml ? (
          <div className="pointer-events-none absolute left-1/2 top-3 z-20 flex -translate-x-1/2 items-center gap-2 rounded-full border border-[var(--border)] bg-[var(--card)]/95 px-4 py-1.5 text-[12px] font-medium text-[var(--primary)] shadow-sm backdrop-blur-sm">
            <span className="h-2 w-2 animate-ping rounded-full bg-[var(--primary)]" />
            <span>正在后台更新白板：{stageBuildingTopic}…</span>
          </div>
        ) : null}
        <LiveHtmlSandbox
          html={sandboxHtml}
          sceneId={sandboxSceneId}
          commands={sandboxCommands}
          buildingTopic={stageBuildingTopic}
          onUiEvent={sendUiEvent}
          onStageState={sendStageState}
          onVisualFrame={sendStageVisualFrame}
          onAutoOverlay={applyLocalOverlay}
        />
        <StageOverlaySvg overlay={overlay} />
        {activeHint && dismissedHint !== activeHint ? (
          <div
            data-testid="stage-active-hint"
            className="absolute bottom-14 left-1/2 z-20 flex max-w-[min(560px,calc(100%-32px))] -translate-x-1/2 items-center gap-2 rounded-full border border-amber-500/35 bg-[var(--card)]/95 px-4 py-1.5 text-[12.5px] font-medium text-[var(--foreground)] shadow-md backdrop-blur-sm"
          >
            <span className="shrink-0 font-semibold text-amber-600 dark:text-amber-400">小提示：</span>
            <span className="truncate">{activeHint}</span>
            <button
              type="button"
              aria-label="关闭提示"
              onClick={() => setDismissedHint(activeHint)}
              className="ml-1 shrink-0 rounded-full p-0.5 text-[var(--muted-foreground)] hover:bg-[var(--muted)]"
            >
              ×
            </button>
          </div>
        ) : null}
        {handoffPrompt ? (
          <div
            data-testid="stage-handoff-banner"
            className="pointer-events-none absolute bottom-3 left-1/2 z-20 max-w-[min(560px,calc(100%-32px))] -translate-x-1/2 rounded-full border border-[var(--primary)]/30 bg-[var(--card)]/95 px-4 py-1.5 text-center text-[12.5px] font-medium text-[var(--foreground)] shadow-md backdrop-blur-sm"
          >
            <span className="mr-1.5 font-semibold text-[var(--primary)]">动手试试：</span>
            <span>{handoffPrompt}</span>
          </div>
        ) : null}
      </div>

      {/* 仅当用户在设置中主动开启字幕时才显示，默认完全隐藏以防干扰 */}
      {captionVisible ? (
        <div
          data-testid="live-caption"
          className="pointer-events-none absolute bottom-[88px] left-1/2 z-30 w-[min(680px,calc(100vw-48px))] -translate-x-1/2 truncate text-center text-[13.5px] leading-relaxed text-[var(--muted-foreground)]"
        >
          {latestCaption}
        </div>
      ) : null}

      {/* 轻微报错提示条（仅异常时出现） */}
      {lastError ? (
        <div className="pointer-events-none absolute bottom-[88px] left-1/2 z-30 -translate-x-1/2 rounded-full bg-red-500/90 px-4 py-1 text-[12px] text-white shadow">
          {lastError}
        </div>
      ) : null}

      {/* 隐藏的文件选择器 */}
      <input
        ref={imageInputRef}
        type="file"
        accept="image/*"
        capture="environment"
        className="hidden"
        onChange={(e) => {
          if (e.target.files?.length) {
            void uploadFiles(e.target.files);
          }
          e.target.value = "";
          setPlusMenuOpen(false);
        }}
      />
      <input
        ref={docInputRef}
        type="file"
        accept=".pdf,.doc,.docx,.md,.markdown,.txt,.csv,.pptx,.xlsx"
        multiple
        className="hidden"
        onChange={(e) => {
          if (e.target.files?.length) {
            void uploadFiles(e.target.files);
          }
          e.target.value = "";
          setPlusMenuOpen(false);
        }}
      />

      {/* 底部居中通话式纯图标悬浮控制条（默认零文字干扰） */}
      <div className="pointer-events-auto absolute bottom-5 left-1/2 z-30 flex flex-col items-center gap-2.5 -translate-x-1/2">
        {/* 可选折叠文字小键盘（仅手动点开时浮现） */}
        {keyboardOpen ? (
          <form
            onSubmit={handleSubmit}
            className="flex w-[min(460px,calc(100vw-32px))] items-center gap-2 rounded-full border border-[var(--border)] bg-[var(--card)] py-1.5 pl-4 pr-1.5 shadow-[var(--shadow-raised)]"
          >
            <input
              ref={inputRef}
              type="text"
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              placeholder="补充公式或文字提问…"
              aria-label="输入消息"
              data-testid="realtime-text-input"
              autoFocus
              className="min-w-0 flex-1 bg-transparent text-[14px] text-[var(--foreground)] placeholder:text-[var(--muted-foreground)] outline-none"
            />
            <button
              type="submit"
              aria-label="发送"
              data-testid="realtime-send-button"
              className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-[var(--primary)] text-[var(--primary-foreground)] hover:opacity-90"
            >
              <ArrowUp size={16} />
            </button>
          </form>
        ) : null}

        {/* + 附件菜单浮层 */}
        {plusMenuOpen ? (
          <div
            data-testid="realtime-plus-menu"
            className="flex items-center gap-2 rounded-2xl border border-[var(--border)] bg-[var(--card)] p-2 shadow-[var(--shadow-raised)]"
          >
            <button
              type="button"
              onClick={() => imageInputRef.current?.click()}
              data-testid="upload-image-action"
              className="inline-flex items-center gap-1.5 rounded-xl px-3 py-2 text-[12.5px] font-medium text-[var(--foreground)] hover:bg-[var(--secondary)]"
            >
              <ImagePlus size={15} />
              <span>拍照 / 上传图片</span>
            </button>
            <button
              type="button"
              onClick={() => docInputRef.current?.click()}
              data-testid="upload-doc-action"
              className="inline-flex items-center gap-1.5 rounded-xl px-3 py-2 text-[12.5px] font-medium text-[var(--foreground)] hover:bg-[var(--secondary)]"
            >
              <FileUp size={15} />
              <span>上传文档 / 讲义</span>
            </button>
          </div>
        ) : null}

        <div className="relative">
          <div
            aria-hidden="true"
            className={`pointer-events-none absolute -inset-1 rounded-full bg-[var(--primary)]/20 blur-xl transition-opacity duration-500 ${
              glowActive ? "opacity-80" : "opacity-0"
            }`}
          />
          <div className="relative flex items-center gap-1.5 rounded-full border border-[var(--border)] bg-[var(--card)]/95 px-2.5 py-2 shadow-[var(--shadow-raised)] backdrop-blur-md">
            <Tooltip label="拍照 / 上传图片 / 上传文件" side="top">
              <button
                type="button"
                onClick={() => setPlusMenuOpen((v) => !v)}
                aria-label="上传图片或文件"
                data-testid="realtime-plus-button"
                className={`inline-flex h-10 w-10 items-center justify-center rounded-full transition-colors ${
                  plusMenuOpen
                    ? "bg-[var(--secondary)] text-[var(--primary)] ring-1 ring-[var(--primary)]/25"
                    : "text-[var(--muted-foreground)] hover:bg-[var(--secondary)] hover:text-[var(--foreground)]"
                }`}
              >
                <Plus size={18} />
              </button>
            </Tooltip>

            <Tooltip label={cameraActive ? "关闭摄像头" : "打开摄像头实时看题"} side="top">
              <button
                type="button"
                onClick={() => void toggleCamera()}
                aria-label={cameraActive ? "关闭摄像头" : "打开摄像头看题"}
                data-testid="realtime-camera-button"
                className={`inline-flex h-10 w-10 items-center justify-center rounded-full transition-colors ${
                  cameraActive
                    ? "bg-[var(--secondary)] text-[var(--primary)] ring-1 ring-[var(--primary)]/25"
                    : "text-[var(--muted-foreground)] hover:bg-[var(--secondary)] hover:text-[var(--foreground)]"
                }`}
              >
                <Camera size={18} />
              </button>
            </Tooltip>

            <Tooltip
              label={
                screenShareActive
                  ? "正在共享屏幕，点击停止"
                  : "共享屏幕（当前未共享，点击后选择窗口）"
              }
              side="top"
            >
              <button
                type="button"
                onClick={() => void toggleScreenShare()}
                aria-label={
                  screenShareActive
                    ? "正在共享屏幕，点击停止"
                    : "共享屏幕（当前未共享，点击后选择窗口）"
                }
                data-testid="realtime-screen-button"
                className={`inline-flex h-10 w-10 items-center justify-center rounded-full transition-colors ${
                  screenShareActive
                    ? "bg-[var(--secondary)] text-[var(--primary)] ring-1 ring-[var(--primary)]/25"
                    : "text-[var(--muted-foreground)] hover:bg-[var(--secondary)] hover:text-[var(--foreground)]"
                }`}
              >
                <MonitorUp size={18} />
              </button>
            </Tooltip>

            <Tooltip
              label="置顶悬浮条（仅在共享屏幕或手动开启时显示）"
              side="top"
            >
              <button
                type="button"
                onClick={() => void toggleCompanion()}
                aria-label="置顶悬浮伴学窗"
                data-testid="realtime-companion-button"
                className={`inline-flex h-10 w-10 items-center justify-center rounded-full transition-colors ${
                  companionOpen || screenShareActive
                    ? "bg-[var(--secondary)] text-[var(--primary)] ring-1 ring-[var(--primary)]/25"
                    : "text-[var(--muted-foreground)] hover:bg-[var(--secondary)] hover:text-[var(--foreground)]"
                }`}
              >
                <PictureInPicture2 size={18} />
              </button>
            </Tooltip>

            <Tooltip label={micActive ? "静音" : "开启麦克风"} side="top">
              <button
                type="button"
                onClick={() => void toggleMic()}
                aria-label={micActive ? "关闭麦克风" : "开启麦克风"}
                data-testid="realtime-mic-button"
                className={`inline-flex h-11 w-11 items-center justify-center rounded-full transition-all ${
                  micActive
                    ? "bg-[var(--primary)] text-[var(--primary-foreground)] shadow-md hover:opacity-90"
                    : "bg-[var(--secondary)] text-[var(--foreground)] hover:bg-[var(--accent)]"
                }`}
              >
                {micActive ? <Mic size={19} /> : <MicOff size={19} />}
              </button>
            </Tooltip>

            {isBusy ? (
              <Tooltip label="打断导师说话" side="top">
                <button
                  type="button"
                  onClick={() => triggerBargeIn("button_barge_in")}
                  aria-label="打断"
                  data-testid="barge-in-button"
                  className="inline-flex h-10 w-10 items-center justify-center rounded-full bg-[var(--secondary)] text-[var(--foreground)] transition-colors hover:bg-[var(--accent)]"
                >
                  <Square size={12} className="fill-current" />
                </button>
              </Tooltip>
            ) : null}

            <Tooltip label="临时输入文字" side="top">
              <button
                type="button"
                onClick={() => setKeyboardOpen((v) => !v)}
                aria-label="文字输入"
                data-testid="realtime-keyboard-toggle"
                className={`inline-flex h-10 w-10 items-center justify-center rounded-full transition-colors ${
                  keyboardOpen
                    ? "bg-[var(--secondary)] text-[var(--primary)] ring-1 ring-[var(--primary)]/25"
                    : "text-[var(--muted-foreground)] hover:bg-[var(--secondary)] hover:text-[var(--foreground)]"
                }`}
              >
                <Keyboard size={18} />
              </button>
            </Tooltip>

            <Tooltip label="三层模型与字幕设置" side="top">
              <button
                type="button"
                onClick={() => setSettingsOpen(true)}
                aria-label="Live 模型与偏好设置"
                data-testid="realtime-settings-button"
                className="inline-flex h-10 w-10 items-center justify-center rounded-full text-[var(--muted-foreground)] transition-colors hover:bg-[var(--secondary)] hover:text-[var(--foreground)]"
              >
                <Settings2 size={18} />
              </button>
            </Tooltip>

            <Tooltip label="结束并保存对话记录" side="top">
              <button
                type="button"
                onClick={onClose}
                aria-label="结束实时语音"
                data-testid="realtime-end-call-button"
                className="inline-flex h-10 w-10 items-center justify-center rounded-full bg-[var(--destructive)]/12 text-[var(--destructive)] transition-colors hover:bg-[var(--destructive)] hover:text-[var(--destructive-foreground)]"
              >
                <PhoneOff size={17} />
              </button>
            </Tooltip>
          </div>
        </div>
      </div>

      {/* Live 舞台内嵌三层模型设置抽屉 */}
      {settingsOpen ? (
        <div
          data-testid="realtime-settings-drawer"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4 backdrop-blur-xs"
          onClick={(e) => {
            if (e.target === e.currentTarget) setSettingsOpen(false);
          }}
        >
          <div className="max-h-[86vh] w-full max-w-2xl overflow-y-auto rounded-2xl border border-[var(--border)] bg-[var(--background)] p-5 shadow-2xl">
            <div className="mb-4 flex items-center justify-between">
              <div>
                <h3 className="text-[16px] font-semibold text-[var(--foreground)]">
                  实时语音与三层模型设置
                </h3>
                <p className="mt-0.5 text-[12px] text-[var(--muted-foreground)]">
                  与「设置 → 语音服务」完全同步，保存后新会话或重连即生效。
                </p>
              </div>
              <button
                type="button"
                aria-label="关闭设置"
                onClick={() => setSettingsOpen(false)}
                className="inline-flex h-8 w-8 items-center justify-center rounded-full text-[var(--muted-foreground)] hover:bg-[var(--muted)]"
              >
                <X size={16} />
              </button>
            </div>
            <RealtimeVoiceSettingsPanel
              compact
              onSaved={(saved) => {
                refreshConfig({
                  showCaptions: saved.realtime_voice.show_captions,
                  thinkingMode: saved.realtime_voice.thinking_mode,
                  proactiveVideo: saved.realtime_voice.proactive_video,
                  layers: saved.resolved_layers,
                });
              }}
            />
          </div>
        </div>
      ) : null}
    </section>
  );

  if (typeof document !== "undefined") {
    return createPortal(panelContent, document.body);
  }
  return panelContent;
}
