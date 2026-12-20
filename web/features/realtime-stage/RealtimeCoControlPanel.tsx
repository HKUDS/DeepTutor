"use client";

import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { createPortal } from "react-dom";
import {
  ArrowLeft,
  ArrowUp,
  BookmarkPlus,
  Camera,
  Check,
  ChevronRight,
  FileUp,
  GitBranch,
  ImagePlus,
  Keyboard,
  Maximize2,
  Mic,
  MicOff,
  MonitorUp,
  PenTool,
  PhoneOff,
  PictureInPicture2,
  Pin,
  Plus,
  Sparkles,
  Square,
  Volume2,
  VolumeX,
} from "lucide-react";

import Tooltip from "@/shared/ui/Tooltip";
import LiveHtmlSandbox from "./LiveHtmlSandbox";
import StageOverlaySvg from "./StageOverlaySvg";
import {
  forkVibeBranch,
  mergeVibeBranch,
  runVibeRetellDiff,
  saveVibeArtifact,
  type RetellDiffResult,
  type RetellNode,
  type VibeBranch,
} from "./vibeApi";
import type { RealtimeStageController } from "./useRealtimeStage";

type RetellPhase = "idle" | "speak" | "compare";

export interface RealtimeCoControlPanelProps {
  controller: RealtimeStageController;
  onClose: () => void;
  initialTopic?: string;
  initialSubject?: string;
  initialMode?: "lesson" | "review" | "retell" | "reading";
}

function extractStepsFromHtml(html: string): string[] {
  if (!html) return [];
  const matches: string[] = [];
  const stepRegex = /data-step="[^"]*"[^>]*>([\s\S]*?)<\//gi;
  let match: RegExpExecArray | null = stepRegex.exec(html);
  while (match && matches.length < 8) {
    const clean = match[1].replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim();
    if (clean) matches.push(clean.slice(0, 120));
    match = stepRegex.exec(html);
  }
  return matches;
}

function splitRetellIntoSteps(rawText: string): string[] {
  return rawText
    .split(/[\n。！？!?；;]+/)
    .map((segment) => segment.trim())
    .filter((segment) => segment.length > 0)
    .slice(0, 10);
}

function nodeToneClasses(node: RetellNode): string {
  if (node.status === "error") {
    return "border-rose-500/45 bg-rose-500/8 text-[var(--foreground)]";
  }
  if (node.status === "missing") {
    return "border-dashed border-amber-500/55 bg-amber-500/8 text-[var(--muted-foreground)]";
  }
  if (node.status === "corrected") {
    return "border-amber-500/50 bg-amber-500/10 text-[var(--foreground)]";
  }
  return "border-emerald-500/35 bg-emerald-500/8 text-[var(--foreground)]";
}

function nodeStatusLabel(node: RetellNode): string {
  if (node.status === "error") return "偏差";
  if (node.status === "missing") return "遗漏";
  if (node.status === "corrected") return "已修正";
  return "准确";
}

export default function RealtimeCoControlPanel({
  controller,
  onClose,
  initialTopic = "",
  initialSubject = "general",
  initialMode = "lesson",
}: RealtimeCoControlPanelProps) {
  const [plusMenuOpen, setPlusMenuOpen] = useState(false);
  const [keyboardOpen, setKeyboardOpen] = useState(false);
  const [branchPopoverOpen, setBranchPopoverOpen] = useState(false);
  const [branchConceptInput, setBranchConceptInput] = useState("");
  const [activeBranch, setActiveBranch] = useState<VibeBranch | null>(null);
  const [branchBusy, setBranchBusy] = useState(false);

  const [retellPhase, setRetellPhase] = useState<RetellPhase>(
    initialMode === "retell" ? "speak" : "idle",
  );
  const [retellStartTranscriptCount, setRetellStartTranscriptCount] = useState(0);
  const [retellFallbackNotes, setRetellFallbackNotes] = useState("");
  const [retellBusy, setRetellBusy] = useState(false);
  const [retellResult, setRetellResult] = useState<RetellDiffResult | null>(null);

  const [expandedDuringShare, setExpandedDuringShare] = useState(false);
  const [draft, setDraft] = useState("");
  const [dismissedHint, setDismissedHint] = useState<string | null>(null);
  const [stageNotice, setStageNotice] = useState<string | null>(null);
  const [savingCard, setSavingCard] = useState(false);

  const inputRef = useRef<HTMLInputElement | null>(null);
  const imageInputRef = useRef<HTMLInputElement | null>(null);
  const docInputRef = useRef<HTMLInputElement | null>(null);
  const pipVideoRef = useRef<HTMLVideoElement | null>(null);
  const autoSavedSceneIdsRef = useRef<Set<string>>(new Set());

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
    micLevel = 0,
    assistantLevel = 0,
    audioBlocked = false,
    resumeAudio,
    openFreeBoard,
    silentMode = false,
    setSilentMode,
    cameraActive,
    screenShareActive,
    videoStream,
    companionOpen,
    showCaptions,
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
  } = controller;

  const currentTopic = (
    activeBranch?.concept ||
    stageBuildingTopic ||
    initialTopic ||
    ""
  ).trim();
  const isBusy = sessionState === "SPEAKING" || sessionState === "THINKING";
  const glowActive = isBusy || micActive || cameraActive || screenShareActive;
  const isScreenShareCompanion = screenShareActive && !expandedDuringShare;

  // Screen-share defaults to non-blocking companion bar (State B) so the learner's exercise stays unobstructed.
  const [prevScreenShareActive, setPrevScreenShareActive] = useState(screenShareActive);
  if (prevScreenShareActive !== screenShareActive) {
    setPrevScreenShareActive(screenShareActive);
    if (!screenShareActive) {
      setExpandedDuringShare(false);
    }
  }

  useEffect(() => {
    const el = pipVideoRef.current;
    if (!el) return;
    if (videoStream) {
      el.srcObject = videoStream;
      void Promise.resolve(el.play?.()).catch(() => {});
    } else {
      el.srcObject = null;
    }
  }, [videoStream, isScreenShareCompanion, cameraActive]);

  useEffect(() => {
    if (!stageNotice) return undefined;
    const timer = window.setTimeout(() => setStageNotice(null), 3200);
    return () => window.clearTimeout(timer);
  }, [stageNotice]);

  const latestAssistantReply = useMemo(() => {
    for (let i = transcript.length - 1; i >= 0; i -= 1) {
      if (transcript[i]?.role === "assistant" && transcript[i]?.text) {
        return transcript[i].text;
      }
    }
    return "";
  }, [transcript]);

  const capturedRetellSpeech = useMemo(() => {
    if (retellPhase !== "speak") return "";
    return transcript
      .slice(retellStartTranscriptCount)
      .filter((entry) => entry.role === "user" && entry.text.trim())
      .map((entry) => entry.text.trim())
      .join("。");
  }, [retellPhase, retellStartTranscriptCount, transcript]);

  // Layered Escape handling: close popovers/sub-modes before exiting the voice stage.
  // Never intercept Escape in State B screen-share companion mode so underlying page dialogs work normally.
  useEffect(() => {
    if (isScreenShareCompanion) return undefined;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      e.preventDefault();
      if (branchPopoverOpen) {
        setBranchPopoverOpen(false);
        return;
      }
      if (plusMenuOpen) {
        setPlusMenuOpen(false);
        return;
      }
      if (keyboardOpen) {
        setKeyboardOpen(false);
        return;
      }
      if (retellPhase !== "idle") {
        setRetellPhase("idle");
        return;
      }
      onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [branchPopoverOpen, isScreenShareCompanion, keyboardOpen, onClose, plusMenuOpen, retellPhase]);

  const handleSubmitText = (e: FormEvent) => {
    e.preventDefault();
    const value = (draft || inputRef.current?.value || "").trim();
    if (!value) return;
    if (silentMode) {
      sendText(value, { keepAudio: false });
    } else {
      sendText(value);
    }
    setDraft("");
    if (inputRef.current) {
      inputRef.current.value = "";
    }
  };

  const handleForkBranch = useCallback(
    async (e: FormEvent) => {
      e.preventDefault();
      const concept = branchConceptInput.trim();
      if (!concept || branchBusy) return;
      setBranchBusy(true);
      try {
        const slug = concept
          .toLowerCase()
          .replace(/[^a-z0-9\u4e00-\u9fff]+/g, "-")
          .replace(/^-|-$/g, "")
          .slice(0, 32) || "dive";
        const branch = await forkVibeBranch({
          name: `branch/kp/${slug}-${Date.now().toString(36).slice(-4)}`,
          concept,
          subject: initialSubject,
        });
        setActiveBranch(branch);
        setBranchConceptInput("");
        setBranchPopoverOpen(false);
        sendUiEvent("branch.forked", {
          branch: branch.name,
          concept: branch.concept,
        });
        sendText(`我们先开一条侧枝，单独讲透「${concept}」，讲完再回到主线。`, {
          keepAudio: !silentMode,
        });
      } catch (err) {
        setStageNotice(err instanceof Error ? err.message : "开启侧枝失败");
      } finally {
        setBranchBusy(false);
      }
    },
    [branchBusy, branchConceptInput, initialSubject, sendText, sendUiEvent, silentMode],
  );

  const handleReturnToMain = useCallback(async () => {
    if (!activeBranch || branchBusy) return;
    setBranchBusy(true);
    const finished = activeBranch;
    try {
      await mergeVibeBranch(
        finished.name,
        `已完成「${finished.concept}」侧枝深挖并回到主线`,
      );
      setActiveBranch(null);
      sendUiEvent("branch.merged", {
        branch: finished.name,
        concept: finished.concept,
      });
      sendText(`「${finished.concept}」我已经弄懂了，我们回到主线继续刚才的步骤。`, {
        keepAudio: !silentMode,
      });
      setStageNotice(`已合并「${finished.concept}」并回到主线`);
    } catch (err) {
      setStageNotice(err instanceof Error ? err.message : "返回主线失败");
    } finally {
      setBranchBusy(false);
    }
  }, [activeBranch, branchBusy, sendText, sendUiEvent, silentMode]);

  const handleStartRetell = useCallback(() => {
    setRetellStartTranscriptCount(transcript.length);
    setRetellFallbackNotes("");
    setRetellResult(null);
    setRetellPhase("speak");
    setBranchPopoverOpen(false);
    setPlusMenuOpen(false);
    sendUiEvent("retell.started", { topic: currentTopic });
  }, [currentTopic, sendUiEvent, transcript.length]);

  const handleFinishRetell = useCallback(async () => {
    if (retellBusy) return;
    const combinedRaw = [capturedRetellSpeech, retellFallbackNotes]
      .filter(Boolean)
      .join("。");
    const learnerSteps = splitRetellIntoSteps(combinedRaw);
    if (learnerSteps.length === 0) {
      setStageNotice("请先脱稿讲出你的思路（静音时也可简短输入要点）");
      return;
    }
    const htmlSteps = extractStepsFromHtml(sandboxHtml);
    const referenceSteps =
      htmlSteps.length > 0
        ? htmlSteps
        : [
            currentTopic ? `核心原理：${currentTopic}` : "核心概念与条件",
            "关键推导步骤与因果联系",
            "典型边界条件与易错点",
          ];
    setRetellBusy(true);
    try {
      const { diff } = await runVibeRetellDiff({
        title: currentTopic ? `${currentTopic} · 费曼复述` : "费曼复述对比",
        reference_steps: referenceSteps,
        learner_steps: learnerSteps,
        subject: initialSubject,
        branch_name: activeBranch?.name || "main",
        save_as_l3: true,
      });
      setRetellResult(diff);
      setRetellPhase("compare");
      sendUiEvent("retell.compared", {
        topic: currentTopic,
        is_mastered: diff.is_mastered,
        error_count: diff.error_count,
        missing_count: diff.missing_count,
      });
    } catch (err) {
      setStageNotice(err instanceof Error ? err.message : "生成双图对比失败");
    } finally {
      setRetellBusy(false);
    }
  }, [
    activeBranch?.name,
    capturedRetellSpeech,
    currentTopic,
    initialSubject,
    retellBusy,
    retellFallbackNotes,
    sandboxHtml,
    sendUiEvent,
  ]);

  const handleSaveCanvasCard = useCallback(async () => {
    if (savingCard || !sandboxHtml) return;
    setSavingCard(true);
    try {
      const steps = extractStepsFromHtml(sandboxHtml);
      await saveVibeArtifact({
        title: currentTopic || sandboxSceneId || "白板模型卡",
        layer: "L1_model",
        subject: initialSubject,
        kind: "interactive_sandbox",
        steps:
          steps.length > 0
            ? steps
            : [currentTopic || "当前交互白板快照"],
        content: sandboxHtml,
        branch_name: activeBranch?.name || "main",
      });
      if (sandboxSceneId) {
        autoSavedSceneIdsRef.current.add(sandboxSceneId);
      }
      setStageNotice("已沉淀到知识账本");
    } catch (err) {
      setStageNotice(err instanceof Error ? err.message : "沉淀卡片失败");
    } finally {
      setSavingCard(false);
    }
  }, [activeBranch?.name, currentTopic, initialSubject, sandboxHtml, sandboxSceneId, savingCard]);

  // Auto-persist generated interactive teaching sandboxes (skip blank scratchpad & already-saved scenes)
  useEffect(() => {
    if (
      !sandboxHtml ||
      !sandboxSceneId ||
      sandboxSceneId === "free_board" ||
      sandboxSceneId === "free_whiteboard" ||
      sandboxSceneId.startsWith("art-") ||
      sandboxSceneId === "saved_artifact"
    ) {
      return;
    }
    if (autoSavedSceneIdsRef.current.has(sandboxSceneId)) return;
    autoSavedSceneIdsRef.current.add(sandboxSceneId);
    const steps = extractStepsFromHtml(sandboxHtml);
    void saveVibeArtifact({
      title: currentTopic || sandboxSceneId,
      layer: "L1_model",
      subject: initialSubject,
      kind: "interactive_sandbox",
      steps: steps.length > 0 ? steps : [currentTopic || sandboxSceneId],
      content: sandboxHtml,
      branch_name: activeBranch?.name || "main",
    }).catch(() => {
      // Non-fatal background artifact capture; user can still click save manually.
    });
  }, [activeBranch?.name, currentTopic, initialSubject, sandboxHtml, sandboxSceneId]);

  // Single mutually-exclusive status slot (never stacks error + hint + handoff + caption)
  const statusSlot = useMemo(() => {
    if (lastError) {
      return { kind: "error" as const, text: lastError };
    }
    if (stageNotice) {
      return { kind: "notice" as const, text: stageNotice };
    }
    if (handoffPrompt) {
      return { kind: "handoff" as const, text: handoffPrompt };
    }
    if (activeHint && dismissedHint !== activeHint) {
      return { kind: "hint" as const, text: activeHint };
    }
    if (showCaptions && !silentMode && latestAssistantReply) {
      return {
        kind: "caption" as const,
        text: latestAssistantReply,
      };
    }
    return null;
  }, [
    activeHint,
    dismissedHint,
    handoffPrompt,
    lastError,
    latestAssistantReply,
    showCaptions,
    silentMode,
    stageNotice,
  ]);

  const isCanvasMode =
    retellPhase === "compare" ||
    (retellPhase === "idle" && Boolean(sandboxHtml || stageBuildingTopic));

  // State B: Non-blocking floating companion dock during screen share (never covers the user's question)
  if (isScreenShareCompanion) {
    const companionContent = (
      <aside
        data-testid="screen-share-companion"
        aria-label="共享屏幕语音伴学悬浮条"
        className="pointer-events-none fixed inset-0 z-[1200]"
      >
        {videoStream ? (
          <div
            data-testid="realtime-pip-preview"
            className="pointer-events-auto fixed bottom-20 right-5 w-48 overflow-hidden rounded-2xl border border-[var(--border)] bg-black shadow-xl"
          >
            <video
              ref={pipVideoRef}
              muted
              playsInline
              autoPlay
              className="h-24 w-full object-cover"
            />
            <div className="flex items-center justify-between gap-1 bg-black/85 px-2.5 py-1 text-[11px] text-white">
              <span className="truncate">正在看你的屏幕</span>
              <button
                type="button"
                onClick={captureFrameToStage}
                data-testid="capture-frame-button"
                className="inline-flex shrink-0 items-center gap-1 rounded-full bg-[var(--primary)] px-2 py-0.5 text-[10.5px] font-medium text-[var(--primary-foreground)] hover:opacity-90"
              >
                <Pin size={10} />
                <span>定格</span>
              </button>
            </div>
          </div>
        ) : null}

        <div className="pointer-events-auto fixed bottom-5 left-1/2 flex -translate-x-1/2 items-center gap-2 rounded-full border border-[var(--border)] bg-[var(--card)]/95 px-3 py-2 shadow-2xl backdrop-blur-md">
          <button
            type="button"
            onClick={() => void toggleScreenShare()}
            data-testid="screen-share-indicator"
            aria-label="正在共享屏幕，点击停止共享"
            className="inline-flex items-center gap-1.5 rounded-full bg-red-600/90 px-3 py-1 text-[12px] font-medium text-white hover:bg-red-600"
          >
            <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-white" />
            <span>共享中 · 停止</span>
          </button>

          <button
            type="button"
            onClick={captureFrameToStage}
            className="inline-flex items-center gap-1 rounded-full border border-[var(--border)] px-2.5 py-1 text-[12px] font-medium text-[var(--foreground)] hover:bg-[var(--secondary)]"
          >
            <Pin size={13} />
            <span>定格到白板</span>
          </button>

          <button
            type="button"
            onClick={() => void toggleMic()}
            aria-label={micActive ? "关闭麦克风" : "开启麦克风"}
            data-testid="realtime-mic-button"
            className={`inline-flex h-9 w-9 items-center justify-center rounded-full transition-colors ${
              micActive
                ? "bg-[var(--primary)] text-[var(--primary-foreground)]"
                : "bg-[var(--secondary)] text-[var(--foreground)]"
            }`}
          >
            {micActive ? <Mic size={16} /> : <MicOff size={16} />}
          </button>

          {isBusy ? (
            <button
              type="button"
              onClick={() => triggerBargeIn("button_barge_in")}
              aria-label="打断"
              data-testid="barge-in-button"
              className="inline-flex h-9 w-9 items-center justify-center rounded-full bg-[var(--secondary)] text-[var(--foreground)] hover:bg-[var(--accent)]"
            >
              <Square size={11} className="fill-current" />
            </button>
          ) : null}

          <button
            type="button"
            onClick={() => setExpandedDuringShare(true)}
            data-testid="expand-from-share-button"
            aria-label="展开全屏白板"
            className="inline-flex h-9 w-9 items-center justify-center rounded-full text-[var(--muted-foreground)] hover:bg-[var(--secondary)] hover:text-[var(--foreground)]"
          >
            <Maximize2 size={15} />
          </button>

          <button
            type="button"
            onClick={onClose}
            aria-label="结束实时语音"
            data-testid="realtime-end-call-button"
            className="inline-flex h-9 w-9 items-center justify-center rounded-full bg-[var(--destructive)]/12 text-[var(--destructive)] hover:bg-[var(--destructive)] hover:text-[var(--destructive-foreground)]"
          >
            <PhoneOff size={15} />
          </button>
        </div>
      </aside>
    );
    if (typeof document !== "undefined") {
      return createPortal(companionContent, document.body);
    }
    return companionContent;
  }

  const panelContent = (
    <section
      data-testid="realtime-co-control-panel"
      data-stage-mode={isCanvasMode ? "C1-canvas" : "C2-soundfield"}
      aria-label="实时语音与中央互动白板"
      className="fixed inset-0 z-[1200] overflow-hidden bg-[var(--background)] text-[var(--foreground)]"
    >
      {/* 顶部极简状态点（绝不暴露三层模型名、CoT 参数或调试面板） */}
      <div className="absolute left-5 top-4 z-30 flex items-center gap-2">
        <span
          className={`h-2 w-2 rounded-full ${
            connecting
              ? "animate-pulse bg-[var(--warning)]"
              : connected
                ? isBusy
                  ? "animate-pulse bg-[var(--primary)]"
                  : "bg-[var(--success)]"
                : "bg-[var(--muted-foreground)]/40"
          }`}
        />
        {currentTopic ? (
          <span className="max-w-[220px] truncate text-[12.5px] font-medium text-[var(--muted-foreground)]">
            {currentTopic}
          </span>
        ) : null}
        {silentMode ? (
          <button
            type="button"
            onClick={() => {
              setSilentMode?.(false);
              void resumeAudio?.();
            }}
            data-testid="silent-text-mode-badge"
            className="inline-flex items-center gap-1 rounded-full border border-[var(--border)] bg-[var(--card)]/90 px-2.5 py-0.5 text-[11px] font-medium text-[var(--muted-foreground)] transition-colors hover:border-[var(--primary)]/40 hover:text-[var(--foreground)]"
          >
            <VolumeX size={11} />
            <span>静音文字 · 点击开启声音</span>
          </button>
        ) : audioBlocked ? (
          <button
            type="button"
            onClick={() => void resumeAudio?.()}
            data-testid="unlock-audio-button"
            className="inline-flex items-center gap-1 rounded-full border border-amber-500/45 bg-amber-500/15 px-2.5 py-0.5 text-[11px] font-medium text-amber-700 dark:text-amber-300"
          >
            <Volume2 size={11} />
            <span>浏览器暂停了播放 · 点击开启声音</span>
          </button>
        ) : null}
      </div>

      {/* 顶部居中：1 行分支面包屑（仅在侧枝深挖时浮现）或屏幕共享提示 */}
      {activeBranch ? (
        <div
          data-testid="branch-breadcrumb"
          className="absolute left-1/2 top-4 z-30 flex -translate-x-1/2 items-center gap-2 rounded-full border border-[var(--border)] bg-[var(--card)]/95 px-3.5 py-1.5 text-[12px] shadow-sm backdrop-blur-md"
        >
          <span className="text-[var(--muted-foreground)]">主线</span>
          <ChevronRight size={13} className="text-[var(--muted-foreground)]" />
          <span className="max-w-[180px] truncate font-medium text-[var(--foreground)]">
            {activeBranch.concept}
          </span>
          <button
            type="button"
            disabled={branchBusy}
            onClick={() => void handleReturnToMain()}
            data-testid="branch-return-main"
            className="ml-1 inline-flex items-center gap-1 rounded-full bg-[var(--primary)]/12 px-2.5 py-0.5 text-[11.5px] font-medium text-[var(--primary)] transition-colors hover:bg-[var(--primary)]/20 disabled:opacity-50"
          >
            <ArrowLeft size={12} />
            <span>返回主线</span>
          </button>
        </div>
      ) : screenShareActive ? (
        <button
          type="button"
          onClick={() => setExpandedDuringShare(false)}
          data-testid="screen-share-indicator"
          className="absolute left-1/2 top-4 z-30 inline-flex -translate-x-1/2 items-center gap-2 rounded-full border border-red-500/35 bg-red-600/90 px-3.5 py-1.5 text-[12px] font-medium text-white shadow-sm hover:bg-red-600"
        >
          <span className="h-2 w-2 animate-pulse rounded-full bg-white" />
          <span>正在共享屏幕 · 收起为悬浮条</span>
        </button>
      ) : null}

      {/* 右上角极简学习动作（无重复退出按钮、无设置弹窗） */}
      <div className="absolute right-5 top-4 z-30 flex items-center gap-2">
        {sandboxHtml && retellPhase === "idle" ? (
          <Tooltip label="一键沉淀当前白板到知识账本" side="bottom">
            <button
              type="button"
              disabled={savingCard}
              onClick={() => void handleSaveCanvasCard()}
              data-testid="save-stage-card-button"
              className="inline-flex h-8 items-center gap-1.5 rounded-full border border-[var(--border)] bg-[var(--card)]/90 px-3 text-[12px] font-medium text-[var(--foreground)] backdrop-blur-sm transition-colors hover:bg-[var(--secondary)] disabled:opacity-50"
            >
              <BookmarkPlus size={14} />
              <span>存卡片</span>
            </button>
          </Tooltip>
        ) : null}

        {retellPhase === "idle" ? (
          <>
            <div className="relative">
              <Tooltip label="针对某个卡点开侧枝深挖" side="bottom">
                <button
                  type="button"
                  onClick={() => {
                    setPlusMenuOpen(false);
                    setBranchPopoverOpen((v) => !v);
                  }}
                  data-testid="open-branch-popover"
                  aria-expanded={branchPopoverOpen}
                  className={`inline-flex h-8 items-center gap-1.5 rounded-full border px-3 text-[12px] font-medium backdrop-blur-sm transition-colors ${
                    branchPopoverOpen || activeBranch
                      ? "border-[var(--primary)] bg-[var(--primary)]/12 text-[var(--primary)]"
                      : "border-[var(--border)] bg-[var(--card)]/90 text-[var(--foreground)] hover:bg-[var(--secondary)]"
                  }`}
                >
                  <GitBranch size={13} />
                  <span>深挖</span>
                </button>
              </Tooltip>

              {branchPopoverOpen ? (
                <form
                  onSubmit={(e) => void handleForkBranch(e)}
                  data-testid="branch-fork-popover"
                  className="absolute right-0 mt-2 flex w-72 items-center gap-1.5 rounded-2xl border border-[var(--border)] bg-[var(--card)] p-2 shadow-xl backdrop-blur-md"
                >
                  <input
                    type="text"
                    autoFocus
                    value={branchConceptInput}
                    onChange={(e) => setBranchConceptInput(e.target.value)}
                    placeholder="想单独讲透哪个概念？"
                    data-testid="branch-concept-input"
                    className="min-w-0 flex-1 bg-transparent px-2 py-1 text-[12.5px] text-[var(--foreground)] placeholder:text-[var(--muted-foreground)] outline-none"
                  />
                  <button
                    type="submit"
                    disabled={branchBusy || !branchConceptInput.trim()}
                    data-testid="branch-fork-submit"
                    className="shrink-0 rounded-xl bg-[var(--primary)] px-2.5 py-1 text-[12px] font-medium text-[var(--primary-foreground)] hover:opacity-90 disabled:opacity-40"
                  >
                    深入
                  </button>
                </form>
              ) : null}
            </div>

            <Tooltip label="两段式费曼复述：先脱稿讲，再全屏双图纠偏" side="bottom">
              <button
                type="button"
                onClick={handleStartRetell}
                data-testid="start-feynman-retell"
                className="inline-flex h-8 items-center gap-1.5 rounded-full border border-[var(--border)] bg-[var(--card)]/90 px-3 text-[12px] font-medium text-[var(--foreground)] backdrop-blur-sm transition-colors hover:bg-[var(--secondary)]"
              >
                <Sparkles size={13} />
                <span>我来讲一遍</span>
              </button>
            </Tooltip>
          </>
        ) : null}
      </div>

      {/* 摄像头画中画（无右侧抽屉遮挡冲突） */}
      {cameraActive && videoStream ? (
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
            <span className="truncate">摄像头看题中</span>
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
                onClick={() => void toggleCamera()}
                data-testid="stop-video-share-button"
                className="inline-flex items-center rounded-full bg-white/15 px-2 py-0.5 text-[11px] font-medium text-white hover:bg-red-500/90"
              >
                停止
              </button>
            </div>
          </div>
        </div>
      ) : null}

      {/* 中央主区域：C1 满幅画布（含两段式复述第 2 段全屏双图） vs C2 纯声场 */}
      {isCanvasMode ? (
        <div
          data-testid="center-board-frame"
          className="absolute inset-x-4 bottom-24 top-14 mx-auto flex max-w-[1160px] flex-col overflow-hidden rounded-[24px] border border-[var(--border)] bg-[var(--card)] shadow-[0_8px_30px_rgba(28,24,22,0.05)] dark:shadow-[0_12px_36px_rgba(0,0,0,0.3)]"
        >
          {retellPhase === "compare" && retellResult ? (
            <div
              data-testid="retell-dual-compare"
              className="flex h-full flex-col overflow-y-auto p-6 sm:p-8"
            >
              <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--border)] pb-4">
                <div>
                  <h2 className="text-[18px] font-semibold text-[var(--foreground)]">
                    费曼复述 · 模型对比
                  </h2>
                  <p className="mt-1 text-[13px] text-[var(--muted-foreground)]">
                    {retellResult.is_mastered
                      ? "你的心智模型结构完整准确，已自动收进知识账本。"
                      : `对照发现 ${retellResult.error_count} 处偏差、${retellResult.missing_count} 处遗漏，已沉淀复述对比卡。`}
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => {
                    setRetellPhase("idle");
                    setStageNotice("复述对比已归档到知识账本");
                  }}
                  data-testid="retell-done-button"
                  className="inline-flex items-center gap-1.5 rounded-full bg-[var(--primary)] px-4 py-2 text-[13px] font-medium text-[var(--primary-foreground)] hover:opacity-90"
                >
                  <Check size={15} />
                  <span>收进账本 · 继续上课</span>
                </button>
              </div>

              <div className="mt-6 grid flex-1 grid-cols-1 gap-6 md:grid-cols-2">
                {/* 左图：你的模型 */}
                <div className="flex flex-col rounded-2xl border border-[var(--border)] bg-[var(--background)]/65 p-5">
                  <div className="mb-4 flex items-center justify-between">
                    <h3 className="text-[14px] font-semibold text-[var(--foreground)]">
                      你的模型
                    </h3>
                    <span className="text-[11.5px] text-[var(--muted-foreground)]">
                      脱稿口述还原
                    </span>
                  </div>
                  <ol className="space-y-2.5">
                    {retellResult.learner_model.nodes.map((node, index) => (
                      <li
                        key={node.node_id}
                        className={`rounded-xl border px-3.5 py-2.5 text-[13px] ${nodeToneClasses(node)}`}
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-medium">
                            {index + 1}. {node.is_empty_box ? "（此处遗漏关键一步）" : node.label}
                          </span>
                          <span className="shrink-0 rounded-full bg-black/5 px-2 py-0.5 text-[10.5px] font-medium dark:bg-white/10">
                            {nodeStatusLabel(node)}
                          </span>
                        </div>
                        {node.note ? (
                          <p className="mt-1 text-[11.5px] text-[var(--muted-foreground)]">
                            {node.note}
                          </p>
                        ) : null}
                      </li>
                    ))}
                  </ol>
                </div>

                {/* 右图：修正模型 */}
                <div className="flex flex-col rounded-2xl border border-[var(--border)] bg-[var(--background)]/65 p-5">
                  <div className="mb-4 flex items-center justify-between">
                    <h3 className="text-[14px] font-semibold text-[var(--foreground)]">
                      修正模型
                    </h3>
                    <span className="text-[11.5px] text-[var(--muted-foreground)]">
                      同构补全与纠偏
                    </span>
                  </div>
                  <ol className="space-y-2.5">
                    {(retellResult.corrected_model?.nodes ?? retellResult.learner_model.nodes).map(
                      (node, index) => (
                        <li
                          key={`corr-${node.node_id}`}
                          className={`rounded-xl border px-3.5 py-2.5 text-[13px] ${nodeToneClasses(node)}`}
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="font-medium">
                              {index + 1}. {node.expected_label || node.label}
                            </span>
                            <span className="shrink-0 rounded-full bg-black/5 px-2 py-0.5 text-[10.5px] font-medium dark:bg-white/10">
                              {nodeStatusLabel(node)}
                            </span>
                          </div>
                        </li>
                      ),
                    )}
                  </ol>
                </div>
              </div>
            </div>
          ) : (
            <>
              {stageBuildingTopic && sandboxHtml ? (
                <div className="pointer-events-none absolute left-1/2 top-3 z-20 flex -translate-x-1/2 items-center gap-2 rounded-full border border-[var(--border)] bg-[var(--card)]/95 px-4 py-1.5 text-[12px] font-medium text-[var(--primary)] shadow-sm backdrop-blur-sm">
                  <span className="h-2 w-2 animate-ping rounded-full bg-[var(--primary)]" />
                  <span>正在更新白板：{stageBuildingTopic}…</span>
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
            </>
          )}
        </div>
      ) : (
        /* C2 纯声场态（无空点阵画板框；同时承接费曼复述第 1 段脱稿讲述） */
        <div
          data-testid="pure-soundfield-stage"
          className="absolute inset-x-4 bottom-24 top-14 mx-auto flex max-w-[720px] flex-col items-center justify-center px-6 text-center"
        >
          <div className="relative flex h-44 w-44 items-center justify-center">
            <span
              aria-hidden
              style={{
                transform: `scale(${(0.95 + Math.max(micLevel, assistantLevel) * 0.32).toFixed(3)})`,
              }}
              className={`absolute inset-0 rounded-full bg-[var(--primary)]/12 transition-transform duration-150 ${
                isBusy || micActive ? "animate-pulse" : ""
              }`}
            />
            <span
              aria-hidden
              style={{
                transform: `scale(${(0.98 + Math.max(micLevel, assistantLevel) * 0.22).toFixed(3)})`,
              }}
              className={`absolute inset-5 rounded-full bg-[var(--primary)]/18 transition-transform duration-150 ${
                isBusy ? "scale-105" : "scale-100"
              }`}
            />
            <span className="relative inline-flex h-20 w-20 items-center justify-center rounded-full bg-[var(--card)] text-[var(--primary)] shadow-lg ring-1 ring-[var(--border)]">
              {retellPhase === "speak" ? (
                <Sparkles size={28} />
              ) : silentMode ? (
                <VolumeX size={26} />
              ) : (
                <Mic size={28} />
              )}
            </span>
          </div>

          {retellPhase === "speak" ? (
            <div data-testid="retell-speak-phase" className="mt-6 w-full max-w-md space-y-4">
              <div>
                <h2 className="text-[19px] font-semibold tracking-tight text-[var(--foreground)]">
                  {currentTopic ? `脱稿讲一遍「${currentTopic}」` : "脱稿讲一遍你的理解"}
                </h2>
                <p className="mt-1.5 text-[13px] text-[var(--muted-foreground)]">
                  原画板已自动隐藏。直接按你自己的逻辑开口讲，讲完后为你铺开全屏双图对比。
                </p>
              </div>

              {capturedRetellSpeech ? (
                <p className="rounded-2xl border border-[var(--border)] bg-[var(--card)]/70 px-4 py-3 text-left text-[13px] leading-relaxed text-[var(--foreground)]">
                  {capturedRetellSpeech}
                </p>
              ) : null}

              {!micActive || silentMode ? (
                <textarea
                  rows={3}
                  value={retellFallbackNotes}
                  onChange={(e) => setRetellFallbackNotes(e.target.value)}
                  placeholder="当前处于静音态，可直接用自然语言写下你的关键步骤…"
                  data-testid="retell-silent-fallback-input"
                  className="w-full resize-none rounded-2xl border border-[var(--border)] bg-[var(--card)] px-4 py-3 text-[13px] text-[var(--foreground)] placeholder:text-[var(--muted-foreground)] outline-none focus:border-[var(--primary)]"
                />
              ) : null}

              <div className="flex items-center justify-center gap-2.5">
                <button
                  type="button"
                  onClick={() => setRetellPhase("idle")}
                  className="rounded-full border border-[var(--border)] bg-[var(--card)] px-4 py-2 text-[13px] font-medium text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
                >
                  取消
                </button>
                <button
                  type="button"
                  disabled={retellBusy}
                  onClick={() => void handleFinishRetell()}
                  data-testid="retell-finish-button"
                  className="inline-flex items-center gap-1.5 rounded-full bg-[var(--primary)] px-5 py-2 text-[13px] font-medium text-[var(--primary-foreground)] shadow-sm hover:opacity-90 disabled:opacity-50"
                >
                  <Sparkles size={14} />
                  <span>{retellBusy ? "正在对比模型…" : "讲完了 · 生成双图对比"}</span>
                </button>
              </div>
            </div>
          ) : (
            <div className="mt-6 space-y-1.5">
              <p className="text-[17px] font-medium tracking-tight text-[var(--foreground)]">
                {currentTopic || "实时语音学习"}
              </p>
              <p className="text-[13px] text-[var(--muted-foreground)]">
                {connecting
                  ? "正在连接语音通道…"
                  : silentMode
                    ? "已切静音文字模式 · 不会外放声音，点左上角或麦克风随时恢复语音"
                    : isBusy
                      ? "导师正在讲解，随时开口即可打断"
                      : micActive
                        ? "直接开口提问，需要图解时画板会自动展开"
                        : "点击下方麦克风开始对话"}
              </p>
            </div>
          )}
        </div>
      )}

      {/* 静音文字模式下清晰展示完整多行回复（不再截断成一行小条） */}
      {silentMode && latestAssistantReply && retellPhase !== "compare" && !statusSlot ? (
        <div
          data-testid="live-caption"
          className={`absolute left-1/2 z-30 max-h-40 w-[min(560px,calc(100vw-40px))] -translate-x-1/2 overflow-y-auto rounded-2xl border border-[var(--border)] bg-[var(--card)]/95 px-4 py-3 text-[13.5px] leading-relaxed text-[var(--foreground)] shadow-lg backdrop-blur-md transition-[bottom] duration-150 ${
            keyboardOpen || plusMenuOpen ? "bottom-[152px]" : "bottom-[92px]"
          }`}
        >
          <p className="whitespace-pre-wrap">{latestAssistantReply}</p>
        </div>
      ) : null}

      {/* 唯一互斥底部状态槽位（错误 / 交权 / 提示 / 静音回复，绝不叠罗汉） */}
      {statusSlot ? (
        <div
          data-testid={
            statusSlot.kind === "handoff"
              ? "stage-handoff-banner"
              : statusSlot.kind === "hint"
                ? "stage-active-hint"
                : statusSlot.kind === "caption"
                  ? "live-caption"
                  : "stage-status-slot"
          }
          className={`absolute left-1/2 z-30 flex max-w-[min(620px,calc(100vw-48px))] -translate-x-1/2 items-center gap-2 rounded-full border px-4 py-1.5 text-[12.5px] shadow-sm backdrop-blur-md transition-[bottom] duration-150 ${
            keyboardOpen || plusMenuOpen ? "bottom-[148px]" : "bottom-[88px]"
          } ${
            statusSlot.kind === "error"
              ? "border-red-500/40 bg-red-500/90 text-white"
              : statusSlot.kind === "handoff"
                ? "border-[var(--primary)]/35 bg-[var(--card)]/95 text-[var(--foreground)]"
                : statusSlot.kind === "hint"
                  ? "border-amber-500/35 bg-[var(--card)]/95 text-[var(--foreground)]"
                  : "border-[var(--border)] bg-[var(--card)]/95 text-[var(--foreground)]"
          }`}
        >
          {statusSlot.kind === "handoff" ? (
            <span className="shrink-0 font-semibold text-[var(--primary)]">动手试试：</span>
          ) : statusSlot.kind === "hint" ? (
            <span className="shrink-0 font-semibold text-amber-600 dark:text-amber-400">提示：</span>
          ) : null}
          <span className="truncate">{statusSlot.text}</span>
          {statusSlot.kind === "hint" ? (
            <button
              type="button"
              aria-label="关闭提示"
              onClick={() => setDismissedHint(statusSlot.text)}
              className="ml-1 shrink-0 rounded-full px-1 text-[var(--muted-foreground)] hover:bg-[var(--muted)]"
            >
              ×
            </button>
          ) : null}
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

      {/* 底部居中精简控制条（仅保留 4–5 个高频主槽位，媒体共享折叠进 + 菜单） */}
      <div className="pointer-events-auto absolute bottom-5 left-1/2 z-30 flex -translate-x-1/2 flex-col items-center gap-2.5">
        {keyboardOpen ? (
          <form
            onSubmit={handleSubmitText}
            className="flex w-[min(460px,calc(100vw-32px))] items-center gap-2 rounded-full border border-[var(--border)] bg-[var(--card)] py-1.5 pl-4 pr-1.5 shadow-[var(--shadow-raised)]"
          >
            <input
              ref={inputRef}
              type="text"
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              placeholder={silentMode ? "静音文字提问或补充公式…" : "输入文字或公式（导师仍会语音回复）…"}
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

        {plusMenuOpen ? (
          <div
            data-testid="realtime-plus-menu"
            className="flex flex-wrap items-center justify-center gap-1.5 rounded-2xl border border-[var(--border)] bg-[var(--card)] p-2 shadow-[var(--shadow-raised)]"
          >
            <button
              type="button"
              onClick={() => imageInputRef.current?.click()}
              data-testid="upload-image-action"
              className="inline-flex items-center gap-1.5 rounded-xl px-3 py-2 text-[12px] font-medium text-[var(--foreground)] hover:bg-[var(--secondary)]"
            >
              <ImagePlus size={14} />
              <span>上传图片</span>
            </button>
            <button
              type="button"
              onClick={() => docInputRef.current?.click()}
              data-testid="upload-doc-action"
              className="inline-flex items-center gap-1.5 rounded-xl px-3 py-2 text-[12px] font-medium text-[var(--foreground)] hover:bg-[var(--secondary)]"
            >
              <FileUp size={14} />
              <span>上传讲义</span>
            </button>
            <button
              type="button"
              onClick={() => {
                setPlusMenuOpen(false);
                void toggleCamera();
              }}
              data-testid="realtime-camera-button"
              className={`inline-flex items-center gap-1.5 rounded-xl px-3 py-2 text-[12px] font-medium hover:bg-[var(--secondary)] ${
                cameraActive ? "text-[var(--primary)]" : "text-[var(--foreground)]"
              }`}
            >
              <Camera size={14} />
              <span>{cameraActive ? "关闭摄像头" : "摄像头看题"}</span>
            </button>
            <button
              type="button"
              onClick={() => {
                setPlusMenuOpen(false);
                void toggleScreenShare();
              }}
              data-testid="realtime-screen-button"
              className={`inline-flex items-center gap-1.5 rounded-xl px-3 py-2 text-[12px] font-medium hover:bg-[var(--secondary)] ${
                screenShareActive ? "text-[var(--primary)]" : "text-[var(--foreground)]"
              }`}
            >
              <MonitorUp size={14} />
              <span>{screenShareActive ? "停止共享" : "共享屏幕"}</span>
            </button>
            <button
              type="button"
              onClick={() => {
                setPlusMenuOpen(false);
                openFreeBoard?.();
              }}
              data-testid="open-free-board-action"
              className="inline-flex items-center gap-1.5 rounded-xl px-3 py-2 text-[12px] font-medium text-[var(--foreground)] hover:bg-[var(--secondary)]"
            >
              <PenTool size={14} />
              <span>自由草稿纸</span>
            </button>
            <button
              type="button"
              onClick={() => {
                setPlusMenuOpen(false);
                void toggleCompanion();
              }}
              data-testid="realtime-companion-button"
              className={`inline-flex items-center gap-1.5 rounded-xl px-3 py-2 text-[12px] font-medium hover:bg-[var(--secondary)] ${
                companionOpen ? "text-[var(--primary)]" : "text-[var(--foreground)]"
              }`}
            >
              <PictureInPicture2 size={14} />
              <span>悬浮伴学条</span>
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
          <div className="relative flex items-center gap-2 rounded-full border border-[var(--border)] bg-[var(--card)]/95 px-2.5 py-2 shadow-[var(--shadow-raised)] backdrop-blur-md">
            <Tooltip label="共享屏幕 · 摄像头 · 上传资料" side="top">
              <button
                type="button"
                onClick={() => {
                  setBranchPopoverOpen(false);
                  setPlusMenuOpen((v) => !v);
                }}
                aria-label="共享与资料菜单"
                data-testid="realtime-plus-button"
                className={`inline-flex h-10 w-10 items-center justify-center rounded-full transition-colors ${
                  plusMenuOpen || cameraActive || screenShareActive
                    ? "bg-[var(--secondary)] text-[var(--primary)] ring-1 ring-[var(--primary)]/25"
                    : "text-[var(--muted-foreground)] hover:bg-[var(--secondary)] hover:text-[var(--foreground)]"
                }`}
              >
                <Plus size={18} />
              </button>
            </Tooltip>

            <Tooltip label={micActive ? "静音（自动切静音文字）" : "开启麦克风"} side="top">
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

            <Tooltip label="静音文字输入" side="top">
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

            <Tooltip label="结束并保存本次学习" side="top">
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
    </section>
  );

  if (typeof document !== "undefined") {
    return createPortal(panelContent, document.body);
  }
  return panelContent;
}
