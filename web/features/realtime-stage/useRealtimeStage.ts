"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import type {
  ActionTimelineEntry,
  RealtimeLayerActivity,
  RealtimeLayerInfo,
  RealtimeSeedAttachment,
  SessionState,
  StageOverlayInstruction,
  StageOwner,
  StageSandboxCommand,
  TranscriptEntry,
  TurnPolicy,
} from "./types";
import { unlockRealtimeAudioContext } from "./audioUnlock";

export { unlockRealtimeAudioContext };

export interface RealtimeStageOptions {
  enabled: boolean;
  sessionId?: string | null;
  workspaceId?: string;
  knowledgeBases?: string[];
  initialPrompt?: string;
  initialSandboxHtml?: string;
  initialSandboxSceneId?: string;
  initialAttachments?: RealtimeSeedAttachment[];
  onInitialAttachmentsConsumed?: () => void;
  onSessionBound?: (sessionId: string) => void;
  onHistorySaved?: (sessionId: string) => void;
  onSessionEnded?: () => void;
}

interface DesktopCompanionStatePayload {
  active: boolean;
  forceVisible: boolean;
  connected: boolean;
  sessionState: SessionState;
  micActive: boolean;
  screenShareActive: boolean;
  cameraActive: boolean;
  stageBuildingTopic: string | null;
  theme: "dark" | "light";
}

interface DesktopCompanionAction {
  type: "toggle_mic" | "barge_in" | "capture_frame" | "stop_share" | "end_call" | "pin_changed";
  pinned?: boolean;
}

interface DeepTutorDesktopBridge {
  isDesktop?: boolean;
  platform?: string;
  backendUrl?: string;
  syncCompanion?: (state: DesktopCompanionStatePayload) => Promise<void> | void;
  setCompanionPinned?: (pinned: boolean) => Promise<void> | void;
  focusMainWindow?: () => Promise<void> | void;
  onCompanionAction?: (cb: (action: DesktopCompanionAction) => void) => () => void;
}

interface DocumentPiPWindowApi {
  requestWindow?: (opts?: { width?: number; height?: number }) => Promise<Window>;
}

function getDesktopBridge(): DeepTutorDesktopBridge | null {
  if (typeof window === "undefined") return null;
  const bridge = (window as unknown as { deeptutorDesktop?: DeepTutorDesktopBridge }).deeptutorDesktop;
  return bridge && typeof bridge === "object" ? bridge : null;
}

function getDocumentPiP(): DocumentPiPWindowApi | null {
  if (typeof window === "undefined") return null;
  const pip = (window as unknown as { documentPictureInPicture?: DocumentPiPWindowApi }).documentPictureInPicture;
  return pip && typeof pip.requestWindow === "function" ? pip : null;
}

function detectHostThemeKind(): "dark" | "light" {
  if (typeof document === "undefined") return "light";
  const cls = document.documentElement.classList;
  return cls.contains("dark") || cls.contains("theme-glass") ? "dark" : "light";
}

export function resolveRealtimeWsUrl(params?: {
  sessionId?: string | null;
  workspaceId?: string;
}): string {
  let base: URL;
  const desktopBackend = (getDesktopBridge()?.backendUrl || "").trim();
  const apiBase = (process.env.NEXT_PUBLIC_API_BASE || "").trim();
  if (/^https?:\/\//.test(desktopBackend)) {
    base = new URL(desktopBackend);
    base.protocol = base.protocol === "https:" ? "wss:" : "ws:";
    base.pathname = "/api/voice/realtime";
    base.search = "";
  } else if (
    typeof window !== "undefined" &&
    window.location.port !== "3782" &&
    window.location.port !== "3000"
  ) {
    // Same-origin FastAPI server (e.g. 18820 dev or 18801 desktop bundle)
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    base = new URL(`${proto}//${window.location.host}/api/voice/realtime`);
  } else if (/^https?:\/\//.test(apiBase)) {
    base = new URL(apiBase);
    base.protocol = base.protocol === "https:" ? "wss:" : "ws:";
    base.pathname = "/api/voice/realtime";
    base.search = "";
    // When a phone/iPad opens the dev web server over LAN (e.g. http://192.168.x.x:3782),
    // next.config.js still bakes NEXT_PUBLIC_API_BASE as http://localhost:18820.
    // Rewrite loopback host to the page's reachable LAN/Tailscale host so WS actually connects.
    if (
      typeof window !== "undefined" &&
      (base.hostname === "localhost" || base.hostname === "127.0.0.1") &&
      window.location.hostname &&
      window.location.hostname !== "localhost" &&
      window.location.hostname !== "127.0.0.1"
    ) {
      base.hostname = window.location.hostname;
    }
  } else if (typeof window !== "undefined") {
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    base = new URL(`${proto}//${window.location.host}/api/voice/realtime`);
  } else {
    base = new URL("ws://127.0.0.1:18820/api/voice/realtime");
  }
  if (params?.sessionId) {
    base.searchParams.set("session_id", params.sessionId);
  }
  if (params?.workspaceId) {
    base.searchParams.set("workspace_id", params.workspaceId);
  }
  return base.toString();
}

const DEFAULT_POLICY: TurnPolicy = {
  pause_grace_ms: 750,
  allow_proactive_hint: true,
  scaffolding_level: 1,
  reason: "natural_conversation",
};

function downsampleTo16kPcm16(input: Float32Array, inputRate: number): ArrayBuffer {
  const targetRate = 16000;
  if (!inputRate || inputRate === targetRate) {
    const out = new Int16Array(input.length);
    for (let i = 0; i < input.length; i += 1) {
      const s = Math.max(-1, Math.min(1, input[i]));
      out[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
    }
    return out.buffer;
  }
  const ratio = inputRate / targetRate;
  const outLength = Math.max(1, Math.floor(input.length / ratio));
  const out = new Int16Array(outLength);
  for (let i = 0; i < outLength; i += 1) {
    const pos = i * ratio;
    const idx = Math.floor(pos);
    const frac = pos - idx;
    const s0 = input[idx] ?? 0;
    const s1 = input[Math.min(idx + 1, input.length - 1)] ?? s0;
    const sample = Math.max(-1, Math.min(1, s0 + (s1 - s0) * frac));
    out[i] = sample < 0 ? sample * 0x8000 : sample * 0x7fff;
  }
  return out.buffer;
}

function readFileAsBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const res = typeof reader.result === "string" ? reader.result : "";
      const idx = res.indexOf(",");
      resolve(idx >= 0 ? res.slice(idx + 1) : res);
    };
    reader.onerror = () => reject(reader.error || new Error("读取文件失败"));
    reader.readAsDataURL(file);
  });
}

export const VIDEO_SIGNATURE_COLS = 32;
export const VIDEO_SIGNATURE_ROWS = 18;
export const VIDEO_KEEPALIVE_INTERVAL_MS = 25_000;

export function computeRgbaLumaSignature(
  rgba: Uint8ClampedArray | Uint8Array,
  pixelCount = VIDEO_SIGNATURE_COLS * VIDEO_SIGNATURE_ROWS,
): Uint8Array {
  const count = Math.min(pixelCount, Math.floor(rgba.length / 4));
  const out = new Uint8Array(count);
  for (let i = 0; i < count; i += 1) {
    const o = i * 4;
    out[i] = (77 * rgba[o] + 150 * rgba[o + 1] + 29 * rgba[o + 2]) >> 8;
  }
  return out;
}

export function measureFrameSignatureDiff(
  a: Uint8Array,
  b: Uint8Array,
): { mad: number; changedRatio: number } {
  if (a.length === 0 || a.length !== b.length) {
    return { mad: 1, changedRatio: 1 };
  }
  let totalAbsDiff = 0;
  let changedCells = 0;
  for (let i = 0; i < a.length; i += 1) {
    const absDiff = Math.abs(a[i] - b[i]);
    totalAbsDiff += absDiff;
    if (absDiff >= 12) {
      changedCells += 1;
    }
  }
  return {
    mad: totalAbsDiff / (a.length * 255),
    changedRatio: changedCells / a.length,
  };
}

export interface VideoFrameDecisionInput {
  kind: "camera" | "screen";
  nowMs: number;
  currentSig: Uint8Array;
  prevTickSig: Uint8Array | null;
  lastSentSig: Uint8Array | null;
  lastSentAtMs: number;
  lastSentWasPreview: boolean;
  pendingChangeSinceMs: number | null;
}

export interface VideoFrameDecision {
  action: "skip" | "send_preview" | "send_hd";
  maxEdge: number;
  quality: number;
  nextPendingChangeSinceMs: number | null;
}

export function decideVideoFrameAction(
  input: VideoFrameDecisionInput,
): VideoFrameDecision {
  const {
    kind,
    nowMs,
    currentSig,
    prevTickSig,
    lastSentSig,
    lastSentAtMs,
    lastSentWasPreview,
    pendingChangeSinceMs,
  } = input;
  const hdMaxEdge = kind === "screen" ? 1600 : 1088;
  const hdQuality = kind === "screen" ? 0.84 : 0.78;
  const previewMaxEdge = kind === "screen" ? 960 : 768;
  const previewQuality = kind === "screen" ? 0.7 : 0.68;

  if (!lastSentSig) {
    return {
      action: "send_hd",
      maxEdge: hdMaxEdge,
      quality: hdQuality,
      nextPendingChangeSinceMs: null,
    };
  }

  const diffFromSent = measureFrameSignatureDiff(currentSig, lastSentSig);
  const hasChanged = diffFromSent.mad >= 0.007 || diffFromSent.changedRatio >= 0.01;
  const tickDiff = prevTickSig
    ? measureFrameSignatureDiff(currentSig, prevTickSig)
    : { mad: 0, changedRatio: 0 };
  const isMoving =
    kind === "screen"
      ? tickDiff.mad >= 0.025 || tickDiff.changedRatio >= 0.08
      : tickDiff.mad >= 0.045 || tickDiff.changedRatio >= 0.16;

  if (!isMoving && lastSentWasPreview) {
    return {
      action: "send_hd",
      maxEdge: hdMaxEdge,
      quality: hdQuality,
      nextPendingChangeSinceMs: null,
    };
  }

  if (!hasChanged) {
    if (nowMs - lastSentAtMs >= VIDEO_KEEPALIVE_INTERVAL_MS) {
      return {
        action: "send_hd",
        maxEdge: hdMaxEdge,
        quality: hdQuality,
        nextPendingChangeSinceMs: null,
      };
    }
    return {
      action: "skip",
      maxEdge: hdMaxEdge,
      quality: hdQuality,
      nextPendingChangeSinceMs: null,
    };
  }

  if (!isMoving) {
    return {
      action: "send_hd",
      maxEdge: hdMaxEdge,
      quality: hdQuality,
      nextPendingChangeSinceMs: null,
    };
  }

  const changeStart = pendingChangeSinceMs ?? nowMs;
  if (nowMs - changeStart >= 2400 && nowMs - lastSentAtMs >= 2400) {
    return {
      action: "send_preview",
      maxEdge: previewMaxEdge,
      quality: previewQuality,
      nextPendingChangeSinceMs: nowMs,
    };
  }
  return {
    action: "skip",
    maxEdge: previewMaxEdge,
    quality: previewQuality,
    nextPendingChangeSinceMs: changeStart,
  };
}

function sampleVideoLumaSignature(
  videoEl: HTMLVideoElement,
  scratchCanvas: HTMLCanvasElement,
): Uint8Array | null {
  if (!videoEl.videoWidth || !videoEl.videoHeight) return null;
  scratchCanvas.width = VIDEO_SIGNATURE_COLS;
  scratchCanvas.height = VIDEO_SIGNATURE_ROWS;
  const ctx = scratchCanvas.getContext("2d", { willReadFrequently: true });
  if (!ctx) return null;
  try {
    ctx.drawImage(videoEl, 0, 0, VIDEO_SIGNATURE_COLS, VIDEO_SIGNATURE_ROWS);
    const img = ctx.getImageData(0, 0, VIDEO_SIGNATURE_COLS, VIDEO_SIGNATURE_ROWS);
    return computeRgbaLumaSignature(img.data);
  } catch {
    return null;
  }
}

function captureVideoStreamJpeg(
  videoEl: HTMLVideoElement,
  maxEdge = 768,
  quality = 0.72,
): string | null {
  const w = videoEl.videoWidth;
  const h = videoEl.videoHeight;
  if (!w || !h) return null;
  const scale = Math.min(1, maxEdge / Math.max(w, h));
  const targetW = Math.max(1, Math.round(w * scale));
  const targetH = Math.max(1, Math.round(h * scale));
  const canvas = document.createElement("canvas");
  canvas.width = targetW;
  canvas.height = targetH;
  const ctx = canvas.getContext("2d");
  if (!ctx) return null;
  ctx.imageSmoothingEnabled = true;
  ctx.imageSmoothingQuality = "high";
  ctx.drawImage(videoEl, 0, 0, targetW, targetH);
  const dataUrl = canvas.toDataURL("image/jpeg", quality);
  const idx = dataUrl.indexOf(",");
  return idx >= 0 ? dataUrl.slice(idx + 1) : null;
}

export interface RealtimeStageController {
  connected: boolean;
  connecting: boolean;
  sessionState: SessionState;
  owner: StageOwner;
  turnPolicy: TurnPolicy;
  transcript: TranscriptEntry[];
  overlay: StageOverlayInstruction | null;
  sandboxHtml: string;
  sandboxSceneId: string;
  sandboxCommands: StageSandboxCommand[];
  visualizerPayload: Record<string, unknown> | null;
  activeHint: string | null;
  actionLog: ActionTimelineEntry[];
  micActive: boolean;
  micLevel?: number;
  assistantLevel?: number;
  audioBlocked?: boolean;
  resumeAudio?: () => Promise<void>;
  openFreeBoard?: () => void;
  silentMode?: boolean;
  setSilentMode?: (next: boolean) => void;
  cameraActive: boolean;
  screenShareActive: boolean;
  videoStream: MediaStream | null;
  companionOpen: boolean;
  showCaptions: boolean;
  setShowCaptions: (next: boolean) => void;
  thinkingMode: "auto" | "on" | "off";
  proactiveVideo: boolean;
  teachingStyle: "adaptive" | "lecture_first" | "socratic";
  pauseTolerance: "fast" | "balanced" | "patient";
  standbyActive: boolean;
  solverThinking: boolean;
  layers: RealtimeLayerInfo;
  layerActivity: RealtimeLayerActivity | null;
  stageBuildingTopic: string | null;
  handoffPrompt: string | null;
  boundSessionId: string | null;
  lastError: string | null;
  connect: () => void;
  disconnect: () => void;
  sendText: (text: string, options?: { keepAudio?: boolean }) => void;
  sendUiEvent: (event: string, payload: Record<string, unknown>) => void;
  sendStageState: (state: Record<string, unknown>) => void;
  sendStageVisualFrame: (b64Jpeg: string) => void;
  applyLocalOverlay: (
    target: { x: number; y: number; width: number; height: number },
    label: string,
    durationMs?: number,
  ) => void;
  triggerBargeIn: (reason?: string) => void;
  requestNextHint: () => void;
  toggleMic: () => Promise<void>;
  toggleCamera: () => Promise<void>;
  toggleScreenShare: () => Promise<void>;
  toggleCompanion: () => Promise<void>;
  captureFrameToStage: () => void;
  uploadFiles: (files: FileList | File[]) => Promise<void>;
  updateLivePrefs: (patch: {
    thinkingMode?: "auto" | "on" | "off";
    proactiveVideo?: boolean;
    showCaptions?: boolean;
    teachingStyle?: "adaptive" | "lecture_first" | "socratic";
    pauseTolerance?: "fast" | "balanced" | "patient";
  }) => void;
  refreshConfig: (next?: {
    showCaptions?: boolean;
    thinkingMode?: "auto" | "on" | "off";
    proactiveVideo?: boolean;
    teachingStyle?: "adaptive" | "lecture_first" | "socratic";
    pauseTolerance?: "fast" | "balanced" | "patient";
    layers?: RealtimeLayerInfo;
  }) => void;
}

export function useRealtimeStage(
  enabledOrOptions: boolean | RealtimeStageOptions,
): RealtimeStageController {
  const opts: RealtimeStageOptions =
    typeof enabledOrOptions === "boolean"
      ? { enabled: enabledOrOptions }
      : enabledOrOptions;
  const {
    enabled,
    sessionId,
    workspaceId,
    knowledgeBases,
    initialAttachments,
    onInitialAttachmentsConsumed,
    onSessionBound,
    onHistorySaved,
  } = opts;

  const optsRef = useRef(opts);
  optsRef.current = opts;
  const enabledRef = useRef(enabled);
  enabledRef.current = enabled;

  const wsRef = useRef<WebSocket | null>(null);
  const cmdSeqRef = useRef(0);
  const audioCtxRef = useRef<AudioContext | null>(null);
  const nextPlayTimeRef = useRef<number>(0);
  const activeSourcesRef = useRef<Set<AudioBufferSourceNode>>(new Set());
  const micStreamRef = useRef<MediaStream | null>(null);
  const micStartingRef = useRef(false);
  const micCtxRef = useRef<AudioContext | null>(null);
  const micSourceRef = useRef<MediaStreamAudioSourceNode | null>(null);
  const micProcessorRef = useRef<ScriptProcessorNode | null>(null);
  const micGainRef = useRef<GainNode | null>(null);
  const videoStreamRef = useRef<MediaStream | null>(null);
  const videoElementRef = useRef<HTMLVideoElement | null>(null);
  const videoIntervalRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const videoSourceKindRef = useRef<"camera" | "screen" | null>(null);
  const overlayTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const pipWindowRef = useRef<Window | null>(null);
  const seededAttachmentsRef = useRef(false);
  const lastStageVisualSentRef = useRef(0);
  const lastStageVisualB64Ref = useRef("");
  const videoDedupRef = useRef<{
    scratchCanvas: HTMLCanvasElement | null;
    prevTickSig: Uint8Array | null;
    lastSentSig: Uint8Array | null;
    lastSentAtMs: number;
    lastSentWasPreview: boolean;
    pendingChangeSinceMs: number | null;
  }>({
    scratchCanvas: null,
    prevTickSig: null,
    lastSentSig: null,
    lastSentAtMs: 0,
    lastSentWasPreview: false,
    pendingChangeSinceMs: null,
  });
  const bargeInSpeechFramesRef = useRef(0);

  const reportPlaybackState = useCallback((playing: boolean, remainingMs = 0) => {
    const ws = wsRef.current;
    if (!ws || ws.readyState !== WebSocket.OPEN) return;
    try {
      ws.send(
        JSON.stringify({
          type: "playback.state",
          playing,
          remaining_ms: Math.max(0, Math.round(remainingMs)),
        }),
      );
    } catch {}
  }, []);

  const clearOverlayTimer = useCallback(() => {
    if (overlayTimerRef.current !== null) {
      clearTimeout(overlayTimerRef.current);
      overlayTimerRef.current = null;
    }
  }, []);

  const stopAudioPlayback = useCallback(() => {
    activeSourcesRef.current.forEach((src) => {
      try {
        src.stop();
      } catch {
        // Ignore already-stopped source nodes.
      }
    });
    activeSourcesRef.current.clear();
    nextPlayTimeRef.current = 0;
    reportPlaybackState(false, 0);
  }, [reportPlaybackState]);

  const stopMicCapture = useCallback(() => {
    if (micProcessorRef.current) {
      micProcessorRef.current.onaudioprocess = null;
      try {
        micProcessorRef.current.disconnect();
      } catch {}
      micProcessorRef.current = null;
    }
    if (micSourceRef.current) {
      try {
        micSourceRef.current.disconnect();
      } catch {}
      micSourceRef.current = null;
    }
    if (micGainRef.current) {
      try {
        micGainRef.current.disconnect();
      } catch {}
      micGainRef.current = null;
    }
    if (micCtxRef.current && micCtxRef.current !== audioCtxRef.current) {
      void micCtxRef.current.close().catch(() => {});
    }
    micCtxRef.current = null;
    if (micStreamRef.current) {
      micStreamRef.current.getTracks().forEach((t) => t.stop());
      micStreamRef.current = null;
    }
  }, []);

  const [connected, setConnected] = useState(false);
  const [connecting, setConnecting] = useState(false);
  const [sessionState, setSessionState] = useState<SessionState>("IDLE");
  const [owner, setOwner] = useState<StageOwner>("idle");
  const [turnPolicy, setTurnPolicy] = useState<TurnPolicy>(DEFAULT_POLICY);
  const [transcript, setTranscript] = useState<TranscriptEntry[]>([]);
  const [overlay, setOverlay] = useState<StageOverlayInstruction | null>(null);
  const [sandboxHtml, setSandboxHtml] = useState(
    () => opts.initialSandboxHtml || "",
  );
  const [sandboxSceneId, setSandboxSceneId] = useState(() =>
    opts.initialSandboxHtml ? opts.initialSandboxSceneId || "saved_artifact" : "",
  );
  const [sandboxCommands, setSandboxCommands] = useState<StageSandboxCommand[]>([]);
  const [visualizerPayload, setVisualizerPayload] = useState<Record<string, unknown> | null>(null);
  const [activeHint, setActiveHint] = useState<string | null>(null);
  const [actionLog, setActionLog] = useState<ActionTimelineEntry[]>([]);
  const [micActive, setMicActive] = useState(false);
  const [micLevel, setMicLevel] = useState(0);
  const [assistantLevel, setAssistantLevel] = useState(0);
  const [audioBlocked, setAudioBlocked] = useState(false);
  const [silentMode, setSilentModeState] = useState(false);
  const silentModeRef = useRef(false);
  const initialPromptSentRef = useRef(false);
  const lastMicLevelTsRef = useRef(0);
  const lastAssistantLevelTsRef = useRef(0);
  const [cameraActive, setCameraActive] = useState(false);
  const [screenShareActive, setScreenShareActive] = useState(false);
  const [videoStream, setVideoStream] = useState<MediaStream | null>(null);
  const [companionOpen, setCompanionOpen] = useState(false);
  const [showCaptions, setShowCaptions] = useState(false);
  const [thinkingMode, setThinkingMode] = useState<"auto" | "on" | "off">("auto");
  const [proactiveVideo, setProactiveVideo] = useState(true);
  const [teachingStyle, setTeachingStyle] = useState<"adaptive" | "lecture_first" | "socratic">("adaptive");
  const [pauseTolerance, setPauseTolerance] = useState<"fast" | "balanced" | "patient">("balanced");
  const [standbyActive, setStandbyActive] = useState(false);
  const [solverThinking, setSolverThinking] = useState(false);
  const [layers, setLayers] = useState<RealtimeLayerInfo>({});
  const [layerActivity, setLayerActivity] = useState<RealtimeLayerActivity | null>(null);
  const [stageBuildingTopic, setStageBuildingTopic] = useState<string | null>(null);
  const [handoffPrompt, setHandoffPrompt] = useState<string | null>(null);
  const [boundSessionId, setBoundSessionId] = useState<string | null>(sessionId ?? null);
  const [prevSessionId, setPrevSessionId] = useState<string | null | undefined>(sessionId);
  const [lastError, setLastError] = useState<string | null>(null);

  if (prevSessionId !== sessionId) {
    setPrevSessionId(sessionId);
    setBoundSessionId(sessionId ?? null);
  }

  const stopVideoCapture = useCallback(() => {
    const prevKind = videoSourceKindRef.current;
    if (videoIntervalRef.current !== null) {
      clearInterval(videoIntervalRef.current);
      videoIntervalRef.current = null;
    }
    if (videoElementRef.current) {
      videoElementRef.current.srcObject = null;
      videoElementRef.current = null;
    }
    if (videoStreamRef.current) {
      videoStreamRef.current.getTracks().forEach((t) => t.stop());
      videoStreamRef.current = null;
    }
    videoDedupRef.current.prevTickSig = null;
    videoDedupRef.current.lastSentSig = null;
    videoDedupRef.current.lastSentAtMs = 0;
    videoDedupRef.current.lastSentWasPreview = false;
    videoDedupRef.current.pendingChangeSinceMs = null;
    videoSourceKindRef.current = null;
    setVideoStream(null);
    setCameraActive(false);
    setScreenShareActive(false);
    if (prevKind && wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
      try {
        wsRef.current.send(
          JSON.stringify({ type: "video.status", source: prevKind, active: false }),
        );
      } catch {}
    }
  }, []);

  const appendLog = useCallback((kind: string, summary: string) => {
    setActionLog((prev) => [
      ...prev.slice(-39),
      {
        id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
        kind,
        summary,
        ts: Date.now(),
      },
    ]);
  }, []);

  const playPcm24k = useCallback((buffer: ArrayBuffer) => {
    if (typeof window === "undefined") return;
    if (silentModeRef.current) return;
    const alignedBytes = buffer.byteLength - (buffer.byteLength % 2);
    if (alignedBytes <= 0) return;
    try {
      const ctx = audioCtxRef.current ?? unlockRealtimeAudioContext();
      if (!ctx) return;
      audioCtxRef.current = ctx;
      // When browser autoplay policy leaves AudioContext suspended, surface the unlock
      // prompt immediately and drop this frame rather than queueing stale chunks on resume().
      if (ctx.state === "suspended") {
        setAudioBlocked(true);
        setAssistantLevel(0);
        void ctx
          .resume()
          .then(() => {
            if (ctx.state === "running") setAudioBlocked(false);
          })
          .catch(() => {});
        return;
      }
      if (ctx.state !== "running") return;
      const int16 = new Int16Array(buffer, 0, alignedBytes / 2);
      if (int16.length === 0) return;
      const audioBuf = ctx.createBuffer(1, int16.length, 24000);
      const ch = audioBuf.getChannelData(0);
      let sumSq = 0;
      for (let i = 0; i < int16.length; i += 1) {
        const sample = int16[i] / 32768;
        ch[i] = sample;
        sumSq += sample * sample;
      }
      setAudioBlocked(false);
      const nowMs = Date.now();
      if (nowMs - lastAssistantLevelTsRef.current >= 65) {
        lastAssistantLevelTsRef.current = nowMs;
        const rms = Math.sqrt(sumSq / int16.length);
        setAssistantLevel(Math.min(1, rms * 3.8));
      }

      const src = ctx.createBufferSource();
      src.buffer = audioBuf;
      src.connect(ctx.destination);
      const startAt = Math.max(ctx.currentTime + 0.01, nextPlayTimeRef.current);
      nextPlayTimeRef.current = startAt + audioBuf.duration;
      const totalRemMs = Math.max(0, (nextPlayTimeRef.current - ctx.currentTime) * 1000);
      if (activeSourcesRef.current.size === 0) {
        reportPlaybackState(true, totalRemMs);
      }
      activeSourcesRef.current.add(src);
      src.onended = () => {
        activeSourcesRef.current.delete(src);
        if (activeSourcesRef.current.size === 0) {
          nextPlayTimeRef.current = 0;
          setAssistantLevel(0);
          reportPlaybackState(false, 0);
        }
      };
      src.start(startAt);
    } catch {
      // Ignore autoplay restrictions in headless/automated browsers.
    }
  }, [reportPlaybackState]);

  const resumeAudio = useCallback(async () => {
    const ctx = audioCtxRef.current ?? unlockRealtimeAudioContext();
    if (!ctx) return;
    audioCtxRef.current = ctx;
    try {
      if (ctx.state === "suspended") {
        await ctx.resume();
      }
      setAudioBlocked(ctx.state !== "running");
    } catch {
      setAudioBlocked(true);
    }
  }, []);

  const handleServerMessage = useCallback(
    (raw: string) => {
      let msg: Record<string, unknown>;
      try {
        msg = JSON.parse(raw) as Record<string, unknown>;
      } catch {
        return;
      }
      const type = String(msg.type || "");

      if (type === "session.ready") {
        if (typeof msg.show_captions === "boolean") {
          setShowCaptions(msg.show_captions);
        }
        if (msg.thinking_mode === "auto" || msg.thinking_mode === "on" || msg.thinking_mode === "off") {
          setThinkingMode(msg.thinking_mode);
        }
        if (typeof msg.proactive_video === "boolean") {
          setProactiveVideo(msg.proactive_video);
        }
        if (
          msg.teaching_style === "adaptive" ||
          msg.teaching_style === "lecture_first" ||
          msg.teaching_style === "socratic"
        ) {
          setTeachingStyle(msg.teaching_style);
        }
        if (
          msg.pause_tolerance === "fast" ||
          msg.pause_tolerance === "balanced" ||
          msg.pause_tolerance === "patient"
        ) {
          setPauseTolerance(msg.pause_tolerance);
        }
        if (typeof msg.standby === "boolean") {
          setStandbyActive(msg.standby);
        }
        if (msg.layers && typeof msg.layers === "object") {
          setLayers(msg.layers as RealtimeLayerInfo);
        }
        if (typeof msg.session_id === "string" && msg.session_id) {
          setBoundSessionId(msg.session_id);
        }
        return;
      }

      if (type === "session.prefs") {
        if (msg.thinking_mode === "auto" || msg.thinking_mode === "on" || msg.thinking_mode === "off") {
          setThinkingMode(msg.thinking_mode);
        }
        if (typeof msg.proactive_video === "boolean") {
          setProactiveVideo(msg.proactive_video);
        }
        if (typeof msg.show_captions === "boolean") {
          setShowCaptions(msg.show_captions);
        }
        if (
          msg.teaching_style === "adaptive" ||
          msg.teaching_style === "lecture_first" ||
          msg.teaching_style === "socratic"
        ) {
          setTeachingStyle(msg.teaching_style);
        }
        if (
          msg.pause_tolerance === "fast" ||
          msg.pause_tolerance === "balanced" ||
          msg.pause_tolerance === "patient"
        ) {
          setPauseTolerance(msg.pause_tolerance);
        }
        return;
      }

      if (type === "session.standby") {
        setStandbyActive(Boolean(msg.active));
        appendLog("standby", msg.active ? "进入安静陪读待机" : "已唤醒恢复连接");
        return;
      }

      if (type === "session.bound") {
        const sid = typeof msg.session_id === "string" ? msg.session_id : "";
        if (sid) {
          setBoundSessionId(sid);
          optsRef.current.onSessionBound?.(sid);
        }
        return;
      }

      if (type === "history.saved") {
        const sid = typeof msg.session_id === "string" ? msg.session_id : "";
        if (sid) {
          setBoundSessionId(sid);
          optsRef.current.onHistorySaved?.(sid);
        }
        return;
      }

      if (type === "layer.activity") {
        const layer = String(msg.layer || "dispatcher") as RealtimeLayerActivity["layer"];
        const action = String(msg.action || "");
        const topic = typeof msg.topic === "string" ? msg.topic : "";
        setLayerActivity({
          layer,
          model: String(msg.model || ""),
          action,
          topic: topic || undefined,
          ts: Date.now(),
        });
        if (layer === "dispatcher" && action === "building_stage") {
          setStageBuildingTopic(topic || "互动演示");
        } else if (action === "stage_mounted" || action === "stage_failed") {
          setStageBuildingTopic(null);
        } else if (layer === "thinker" && action === "reasoning_cot") {
          setSolverThinking(true);
        } else if (layer === "thinker" && (action === "hints_prepared" || action === "reasoning_fast")) {
          setSolverThinking(false);
        }
        appendLog(`layer.${layer}`, `${String(msg.model || "")}: ${action}`);
        return;
      }

      if (type === "state.change") {
        const nextState = (msg.state as SessionState) || "LISTENING";
        setSessionState(nextState);
        if (nextState === "INTERRUPTED") {
          stopAudioPlayback();
        }
        if (msg.owner === "ai" || msg.owner === "user" || msg.owner === "idle") {
          setOwner(msg.owner);
        }
        return;
      }

      if (type === "turn.policy") {
        setTurnPolicy({
          pause_grace_ms: Number(msg.pause_grace_ms ?? 750),
          allow_proactive_hint: Boolean(msg.allow_proactive_hint ?? true),
          scaffolding_level: Number(msg.scaffolding_level ?? 1),
          reason: String(msg.reason ?? "adaptive"),
        });
        appendLog(
          "turn.policy",
          `宽限 ${(Number(msg.pause_grace_ms ?? 750) / 1000).toFixed(1)}s (${String(msg.reason ?? "")})`,
        );
        return;
      }

      if (type === "transcript.delta") {
        const role = (msg.role as TranscriptEntry["role"]) || "assistant";
        const turnId = Number(msg.turn_id ?? 0);
        const deltaText = String(msg.text || "");
        const isFinal = Boolean(msg.final);
        if (!deltaText) return;
        if (role === "user") {
          setActiveHint(null);
        }
        setTranscript((prev) => {
          const idx = prev.findIndex(
            (item) => item.role === role && item.turnId === turnId && !item.final,
          );
          if (role === "assistant" && idx >= 0) {
            const copy = [...prev];
            copy[idx] = {
              ...copy[idx],
              text: `${copy[idx].text}${deltaText}`,
              final: isFinal,
            };
            return copy;
          }
          return [
            ...prev.slice(-49),
            {
              id: `${turnId}-${role}-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
              turnId,
              role,
              text: deltaText,
              final: isFinal,
            },
          ];
        });
        return;
      }

      if (type === "hint.triggered") {
        const hintText = String(msg.text || "");
        setActiveHint(hintText);
        if (hintText) {
          setTranscript((prev) => [
            ...prev.slice(-49),
            {
              id: `hint-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
              turnId: -1,
              role: "assistant",
              text: hintText,
              final: true,
            },
          ]);
        }
        appendLog("hint", hintText);
        return;
      }

      if (type === "stage.overlay") {
        const action = String(msg.action || "clear") as StageOverlayInstruction["action"];
        clearOverlayTimer();
        if (action === "clear") {
          setOverlay(null);
        } else {
          const durationMs = Math.max(600, Number(msg.duration_ms ?? 1500));
          setOverlay({
            action,
            target: (msg.target as StageOverlayInstruction["target"]) || {},
            label: String(msg.label || ""),
            duration_ms: durationMs,
          });
          overlayTimerRef.current = setTimeout(() => {
            setOverlay(null);
            overlayTimerRef.current = null;
          }, durationMs);
          appendLog(`overlay.${action}`, String(msg.label || action));
        }
        return;
      }

      if (type === "stage.sandbox") {
        const action = String(msg.action || "patch") as StageSandboxCommand["action"];
        const sceneId = String(msg.scene_id || "");
        if (action === "clear") {
          setOwner("idle");
          setSandboxSceneId("");
          setSandboxHtml("");
          setSandboxCommands([]);
          setStageBuildingTopic(null);
          setHandoffPrompt(null);
          appendLog("sandbox.clear", "cleared");
          return;
        }
        if (action === "mount") {
          const nextHtml = String(msg.html || "");
          if (!nextHtml.trim()) {
            return;
          }
          setOwner("ai");
          setSandboxSceneId(sceneId || "default");
          setSandboxHtml(nextHtml);
          setSandboxCommands([]);
          setActiveHint(null);
          setStageBuildingTopic(null);
          setHandoffPrompt(null);
          appendLog("sandbox.mount", sceneId || "live-stage");
          return;
        }
        if (action === "patch" || action === "call" || action === "operate") {
          setOwner("ai");
        } else if (action === "handoff") {
          setOwner("user");
          const promptText = String(msg.prompt || "").trim();
          if (promptText) {
            setHandoffPrompt(promptText);
          }
        }
        cmdSeqRef.current += 1;
        const cmd: StageSandboxCommand = {
          seq: cmdSeqRef.current,
          action,
          scene_id: sceneId,
          html: String(msg.html || ""),
          patch: (msg.patch as Record<string, unknown>) || {},
          method: String(msg.method || ""),
          args: (msg.args as Record<string, unknown>) || {},
          operation: typeof msg.operation === "string" ? msg.operation : undefined,
          target: typeof msg.target === "string" ? msg.target : undefined,
          value: msg.value,
          prompt: String(msg.prompt || ""),
          focus_control: String(msg.focus_control || ""),
        };
        setSandboxCommands((prev) => [...prev.slice(-59), cmd]);
        appendLog(
          `sandbox.${action}`,
          action === "operate"
            ? `${cmd.operation || "click"}(${cmd.target || ""})`
            : action === "call"
              ? `${cmd.method}(${JSON.stringify(cmd.args)})`
              : cmd.prompt || action,
        );
        return;
      }

      if (type === "stage.visualizer") {
        setVisualizerPayload(msg);
        appendLog("visualizer", String(msg.renderer || "visualizer"));
        return;
      }

      if (type === "barge_in.ack") {
        setOwner("user");
        clearOverlayTimer();
        stopAudioPlayback();
        setOverlay(null);
        appendLog("barge_in", "已打断并切回倾听");
        return;
      }

      if (type === "session.ended") {
        clearOverlayTimer();
        stopAudioPlayback();
        stopMicCapture();
        stopVideoCapture();
        setMicActive(false);
        if (wsRef.current) {
          wsRef.current.close();
          wsRef.current = null;
        }
        setConnected(false);
        setConnecting(false);
        setSessionState("IDLE");
        optsRef.current.onSessionEnded?.();
        return;
      }

      if (type === "error") {
        setLastError(String(msg.detail || "Realtime voice error"));
      }
    },
    [appendLog, clearOverlayTimer, stopAudioPlayback, stopMicCapture, stopVideoCapture],
  );

  const sendFrame = useCallback((frame: Record<string, unknown>) => {
    const ws = wsRef.current;
    if (!ws || ws.readyState !== WebSocket.OPEN) return false;
    ws.send(JSON.stringify(frame));
    return true;
  }, []);

  const openFreeBoard = useCallback(() => {
    sendFrame({ type: "stage.free_board" });
  }, [sendFrame]);

  const closePipWindow = useCallback(() => {
    if (pipWindowRef.current) {
      try {
        if (!pipWindowRef.current.closed) pipWindowRef.current.close();
      } catch {}
      pipWindowRef.current = null;
    }
    setCompanionOpen(false);
  }, []);

  const closeTransport = useCallback(() => {
    clearOverlayTimer();
    stopAudioPlayback();
    stopMicCapture();
    stopVideoCapture();
    closePipWindow();
    seededAttachmentsRef.current = false;
    if (wsRef.current) {
      wsRef.current.close();
      wsRef.current = null;
    }
  }, [clearOverlayTimer, closePipWindow, stopAudioPlayback, stopMicCapture, stopVideoCapture]);

  const connect = useCallback(() => {
    if (typeof window === "undefined") return;
    if (
      wsRef.current &&
      (wsRef.current.readyState === WebSocket.OPEN ||
        wsRef.current.readyState === WebSocket.CONNECTING)
    ) {
      return;
    }
    const ws = new WebSocket(
      resolveRealtimeWsUrl({
        sessionId: optsRef.current.sessionId,
        workspaceId: optsRef.current.workspaceId,
      }),
    );
    ws.binaryType = "arraybuffer";
    wsRef.current = ws;

    queueMicrotask(() => {
      if (wsRef.current === ws && ws.readyState === WebSocket.CONNECTING) {
        setConnecting(true);
        setLastError(null);
      }
    });

    ws.addEventListener("open", () => {
      setConnected(true);
      setConnecting(false);
      const current = optsRef.current;
      if (
        current.knowledgeBases?.length ||
        current.sessionId ||
        current.workspaceId
      ) {
        ws.send(
          JSON.stringify({
            type: "session.start",
            session_id: current.sessionId || undefined,
            workspace_id: current.workspaceId || undefined,
            knowledge_bases: current.knowledgeBases || [],
          }),
        );
      }
      if (!seededAttachmentsRef.current && current.initialAttachments?.length) {
        seededAttachmentsRef.current = true;
        for (const item of current.initialAttachments) {
          const payloadData =
            item.base64 ||
            (item.text
              ? btoa(unescape(encodeURIComponent(item.text)))
              : "");
          if (payloadData) {
            ws.send(
              JSON.stringify({
                type: "media.upload",
                filename: item.filename,
                mime_type: item.mimeType || "application/octet-stream",
                data: payloadData,
                pin_to_stage: true,
                source: "composer_seed",
              }),
            );
          }
        }
        current.onInitialAttachmentsConsumed?.();
      }
    });
    ws.addEventListener("message", (ev) => {
      if (typeof ev.data === "string") {
        handleServerMessage(ev.data);
      } else if (ev.data instanceof ArrayBuffer) {
        playPcm24k(ev.data);
      }
    });
    ws.addEventListener("close", () => {
      clearOverlayTimer();
      stopAudioPlayback();
      stopMicCapture();
      stopVideoCapture();
      setMicActive(false);
      setConnected(false);
      setConnecting(false);
      setSessionState("IDLE");
    });
    ws.addEventListener("error", () => {
      setConnecting(false);
      setLastError("实时语音连接异常");
    });
  }, [clearOverlayTimer, handleServerMessage, playPcm24k, stopAudioPlayback, stopMicCapture, stopVideoCapture]);

  const disconnect = useCallback(() => {
    closeTransport();
    setMicActive(false);
    setConnected(false);
    setConnecting(false);
    setSessionState("IDLE");
  }, [closeTransport]);

  const sendText = useCallback(
    (text: string, options?: { keepAudio?: boolean }) => {
      const cleaned = text.trim();
      if (!cleaned) return;
      setActiveHint(null);
      setLastError(null);
      const shouldKeepAudio =
        options?.keepAudio === true ||
        (options?.keepAudio !== false && !silentModeRef.current);
      if (!shouldKeepAudio) {
        stopMicCapture();
        setMicActive(false);
        silentModeRef.current = true;
        setSilentModeState(true);
        stopAudioPlayback();
      } else {
        unlockRealtimeAudioContext();
      }
      sendFrame({ type: "text.input", text: cleaned });
    },
    [sendFrame, stopAudioPlayback, stopMicCapture],
  );

  const setSilentMode = useCallback(
    (next: boolean) => {
      silentModeRef.current = next;
      setSilentModeState(next);
      setLastError(null);
      if (next) {
        stopAudioPlayback();
      }
    },
    [stopAudioPlayback],
  );

  const sendUiEvent = useCallback(
    (event: string, payload: Record<string, unknown>) => {
      setActiveHint(null);
      setHandoffPrompt(null);
      appendLog(`ui.${event}`, JSON.stringify(payload));
      sendFrame({ type: "ui.event", event, payload });
    },
    [appendLog, sendFrame],
  );

  const sendStageState = useCallback(
    (state: Record<string, unknown>) => {
      sendFrame({ type: "stage.state", state });
    },
    [sendFrame],
  );

  const sendStageVisualFrame = useCallback(
    (b64Jpeg: string) => {
      if (!b64Jpeg) return;
      const now = Date.now();
      if (now - lastStageVisualSentRef.current < 900) return;
      if (
        b64Jpeg === lastStageVisualB64Ref.current &&
        now - lastStageVisualSentRef.current < VIDEO_KEEPALIVE_INTERVAL_MS
      ) {
        return;
      }
      lastStageVisualSentRef.current = now;
      lastStageVisualB64Ref.current = b64Jpeg;
      sendFrame({
        type: "video.frame",
        mime_type: "image/jpeg",
        data: b64Jpeg,
        source: "stage",
      });
    },
    [sendFrame],
  );

  const applyLocalOverlay = useCallback(
    (
      target: { x: number; y: number; width: number; height: number },
      label: string,
      durationMs = 2600,
    ) => {
      clearOverlayTimer();
      const clamped = Math.max(800, durationMs);
      setOverlay({
        action: "annotate",
        target,
        label,
        duration_ms: clamped,
      });
      overlayTimerRef.current = setTimeout(() => {
        setOverlay(null);
        overlayTimerRef.current = null;
      }, clamped);
    },
    [clearOverlayTimer],
  );

  const triggerBargeIn = useCallback(
    (reason = "user_barge_in") => {
      clearOverlayTimer();
      stopAudioPlayback();
      setOverlay(null);
      sendFrame({ type: "barge_in", reason });
    },
    [clearOverlayTimer, sendFrame, stopAudioPlayback],
  );

  const requestNextHint = useCallback(() => {
    sendFrame({ type: "hint.next" });
  }, [sendFrame]);

  const startMicCapture = useCallback(
    async (options?: { silentIfUnsupported?: boolean }) => {
      if (micStreamRef.current || micStartingRef.current) {
        return;
      }
      if (typeof navigator === "undefined" || !navigator.mediaDevices?.getUserMedia) {
        if (!options?.silentIfUnsupported) {
          setLastError("当前浏览器环境不支持麦克风采集，可使用文字或上传资料。");
        }
        return;
      }
      micStartingRef.current = true;
      try {
        const stream = await navigator.mediaDevices.getUserMedia({
          audio: {
            echoCancellation: true,
            noiseSuppression: true,
            autoGainControl: true,
          },
        });
        if (!enabledRef.current) {
          stream.getTracks().forEach((t) => t.stop());
          return;
        }
        micStreamRef.current = stream;

        const Ctor =
          window.AudioContext ||
          (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
        if (Ctor) {
          // Share a single AudioContext between playback & capture so OS AEC stays clock-locked
          const micCtx = audioCtxRef.current ?? unlockRealtimeAudioContext() ?? new Ctor();
          audioCtxRef.current = micCtx;
          micCtxRef.current = micCtx;
          if (micCtx.state === "suspended") {
            await micCtx.resume().catch(() => {});
          }
          setAudioBlocked(micCtx.state !== "running");
          const source = micCtx.createMediaStreamSource(stream);
          micSourceRef.current = source;
          const processor = micCtx.createScriptProcessor(4096, 1, 1);
          micProcessorRef.current = processor;
          const silenceGain = micCtx.createGain();
          silenceGain.gain.value = 0;
          micGainRef.current = silenceGain;

          processor.onaudioprocess = (ev) => {
            const ws = wsRef.current;
            if (!ws || ws.readyState !== WebSocket.OPEN) return;
            const samples = ev.inputBuffer.getChannelData(0);
            let sumSq = 0;
            for (let i = 0; i < samples.length; i += 1) {
              sumSq += samples[i] * samples[i];
            }
            const rms = Math.sqrt(sumSq / Math.max(1, samples.length));
            const nowMs = Date.now();
            if (nowMs - lastMicLevelTsRef.current >= 70) {
              lastMicLevelTsRef.current = nowMs;
              setMicLevel(Math.min(1, rms * 6.5));
            }
            const playbackCtx = audioCtxRef.current;
            const aiSpeakerPlaying =
              Boolean(playbackCtx) &&
              playbackCtx?.state === "running" &&
              activeSourcesRef.current.size > 0 &&
              (playbackCtx?.currentTime ?? 0) < nextPlayTimeRef.current + 0.24;

            if (aiSpeakerPlaying) {
              // Adaptive echo gate: block laptop speaker echo from causing self-interruption,
              // while letting intentional near-field human barge-in cut through immediately.
              if (rms >= 0.068) {
                bargeInSpeechFramesRef.current += 1;
              } else {
                bargeInSpeechFramesRef.current = 0;
              }
              if (bargeInSpeechFramesRef.current < 3) {
                const silentPcm = new Int16Array(
                  Math.max(1, Math.floor((samples.length * 16000) / (micCtx.sampleRate || 48000))),
                );
                ws.send(silentPcm.buffer);
                return;
              }
              // Confirmed human barge-in over speakers: stop local audio so voice goes through clean
              bargeInSpeechFramesRef.current = 0;
              stopAudioPlayback();
            } else {
              bargeInSpeechFramesRef.current = 0;
            }

            const pcm16 = downsampleTo16kPcm16(samples, micCtx.sampleRate);
            ws.send(pcm16);
          };

          source.connect(processor);
          processor.connect(silenceGain);
          silenceGain.connect(micCtx.destination);
        }

        setMicActive(true);
        setLastError(null);
      } catch {
        stopMicCapture();
        setMicActive(false);
        setMicLevel(0);
        setLastError("未获取麦克风权限（可点击麦克风重试，或点击键盘直接提问）。");
      } finally {
        micStartingRef.current = false;
      }
    },
    [stopAudioPlayback, stopMicCapture],
  );

  const toggleMic = useCallback(async () => {
    if (micActive || micStreamRef.current) {
      stopMicCapture();
      setMicActive(false);
      setMicLevel(0);
      // Muting mic engages silent text-mode so AI replies never play out loud unexpectedly.
      setSilentMode(true);
      return;
    }
    unlockRealtimeAudioContext();
    setSilentMode(false);
    await startMicCapture({ silentIfUnsupported: false });
  }, [micActive, setSilentMode, startMicCapture, stopMicCapture]);

  const resetSessionState = useCallback(() => {
    setSessionState("IDLE");
    setOwner("idle");
    setMicLevel(0);
    setAssistantLevel(0);
    setAudioBlocked(false);
    setTranscript([]);
    setOverlay(null);
    setSandboxHtml("");
    setSandboxSceneId("");
    setSandboxCommands([]);
    setVisualizerPayload(null);
    setActiveHint(null);
    setActionLog([]);
    setStageBuildingTopic(null);
    setHandoffPrompt(null);
    setStandbyActive(false);
    setSolverThinking(false);
    setLayerActivity(null);
    setLastError(null);
    setBoundSessionId(optsRef.current.sessionId ?? null);
    setCameraActive(false);
    setScreenShareActive(false);
    setVideoStream(null);
  }, []);

  useEffect(() => {
    let active = true;
    if (!enabled) {
      closeTransport();
      silentModeRef.current = false;
      initialPromptSentRef.current = false;
      queueMicrotask(() => {
        if (active && !enabledRef.current) {
          setMicActive(false);
          setSilentModeState(false);
          resetSessionState();
        }
      });
      return () => {
        active = false;
      };
    }
    const seedHtml = optsRef.current.initialSandboxHtml;
    if (seedHtml) {
      const seedSceneId = optsRef.current.initialSandboxSceneId || "saved_artifact";
      queueMicrotask(() => {
        if (active && enabledRef.current) {
          setSandboxHtml(seedHtml);
          setSandboxSceneId(seedSceneId);
        }
      });
    }
    connect();
    void startMicCapture({ silentIfUnsupported: true });
    return () => {
      active = false;
      closeTransport();
      setMicActive(false);
      silentModeRef.current = false;
      setSilentModeState(false);
      initialPromptSentRef.current = false;
      resetSessionState();
    };
  }, [enabled, connect, closeTransport, startMicCapture, resetSessionState]);

  useEffect(() => {
    if (!enabled || !connected || initialPromptSentRef.current) return;
    const prompt = (opts.initialPrompt || "").trim();
    if (!prompt) return;
    initialPromptSentRef.current = true;
    sendText(prompt, { keepAudio: true });
  }, [connected, enabled, opts.initialPrompt, sendText]);

  const startVideoStream = useCallback(
    async (kind: "camera" | "screen") => {
      stopVideoCapture();
      if (typeof navigator === "undefined" || !navigator.mediaDevices) {
        setLastError("当前环境不支持视频流采集。");
        return;
      }
      try {
        let stream: MediaStream;
        if (kind === "camera") {
          stream = await navigator.mediaDevices.getUserMedia({
            video: { facingMode: "environment", width: { ideal: 1280 } },
            audio: false,
          });
        } else {
          const CaptureCtrlCtor = (
            window as unknown as {
              CaptureController?: new () => { setFocusBehavior?: (behavior: string) => void };
            }
          ).CaptureController;
          const captureCtrl = CaptureCtrlCtor ? new CaptureCtrlCtor() : undefined;
          const displayOpts: Record<string, unknown> = {
            video: {
              width: { ideal: 1920, max: 2560 },
              height: { ideal: 1080, max: 1600 },
              frameRate: { ideal: 5, max: 10 },
            },
            audio: false,
            selfBrowserSurface: "exclude",
            surfaceSwitching: "include",
          };
          if (captureCtrl) {
            displayOpts.controller = captureCtrl;
          }
          stream = await navigator.mediaDevices.getDisplayMedia(
            displayOpts as DisplayMediaStreamOptions,
          );
          try {
            captureCtrl?.setFocusBehavior?.("no-focus-change");
          } catch {
            // Older browsers or non-window captures may ignore setFocusBehavior.
          }
        }
        videoStreamRef.current = stream;
        videoSourceKindRef.current = kind;
        setVideoStream(stream);
        setCameraActive(kind === "camera");
        setScreenShareActive(kind === "screen");
        setLastError(null);
        sendFrame({ type: "video.status", source: kind, active: true });

        const videoEl = document.createElement("video");
        videoEl.muted = true;
        videoEl.playsInline = true;
        videoEl.srcObject = stream;
        await videoEl.play().catch(() => {});
        videoElementRef.current = videoEl;

        const pushVideoSnapshot = () => {
          const el = videoElementRef.current;
          if (!el) return;
          const now = Date.now();
          const state = videoDedupRef.current;
          if (!state.scratchCanvas) {
            state.scratchCanvas = document.createElement("canvas");
          }
          const sig = sampleVideoLumaSignature(el, state.scratchCanvas);
          if (sig) {
            const decision = decideVideoFrameAction({
              kind,
              nowMs: now,
              currentSig: sig,
              prevTickSig: state.prevTickSig,
              lastSentSig: state.lastSentSig,
              lastSentAtMs: state.lastSentAtMs,
              lastSentWasPreview: state.lastSentWasPreview,
              pendingChangeSinceMs: state.pendingChangeSinceMs,
            });
            state.prevTickSig = sig;
            state.pendingChangeSinceMs = decision.nextPendingChangeSinceMs;
            if (decision.action === "skip") {
              return;
            }
            const b64 = captureVideoStreamJpeg(el, decision.maxEdge, decision.quality);
            if (b64) {
              state.lastSentSig = sig;
              state.lastSentAtMs = now;
              state.lastSentWasPreview = decision.action === "send_preview";
              sendFrame({
                type: "video.frame",
                mime_type: "image/jpeg",
                data: b64,
                source: kind,
              });
            }
            return;
          }
          // Fallback when canvas pixel readback is unavailable (e.g. restricted headless context).
          if (state.lastSentAtMs > 0 && now - state.lastSentAtMs < 1000) {
            return;
          }
          const b64 = captureVideoStreamJpeg(
            el,
            kind === "screen" ? 1600 : 1088,
            kind === "screen" ? 0.84 : 0.78,
          );
          if (b64) {
            state.lastSentAtMs = now;
            state.lastSentWasPreview = false;
            sendFrame({
              type: "video.frame",
              mime_type: "image/jpeg",
              data: b64,
              source: kind,
            });
          }
        };
        setTimeout(pushVideoSnapshot, 120);

        const [track] = stream.getVideoTracks();
        if (track) {
          track.onended = () => {
            stopVideoCapture();
            try {
              window.focus();
            } catch {}
          };
        }

        videoIntervalRef.current = setInterval(pushVideoSnapshot, 650);
      } catch {
        stopVideoCapture();
        setLastError(kind === "camera" ? "未获取摄像头权限" : "已取消屏幕共享");
      }
    },
    [sendFrame, stopVideoCapture],
  );

  const toggleCamera = useCallback(async () => {
    if (cameraActive) {
      stopVideoCapture();
      return;
    }
    await startVideoStream("camera");
  }, [cameraActive, startVideoStream, stopVideoCapture]);

  const toggleScreenShare = useCallback(async () => {
    if (screenShareActive) {
      stopVideoCapture();
      return;
    }
    await startVideoStream("screen");
  }, [screenShareActive, startVideoStream, stopVideoCapture]);

  const captureFrameToStage = useCallback(() => {
    if (!videoElementRef.current) return;
    const b64 = captureVideoStreamJpeg(videoElementRef.current, 1920, 0.88);
    if (!b64) return;
    const label =
      videoSourceKindRef.current === "screen"
        ? `屏幕截屏_${new Date().toTimeString().slice(0, 8).replace(/:/g, "")}.jpg`
        : `拍照草稿_${new Date().toTimeString().slice(0, 8).replace(/:/g, "")}.jpg`;
    sendFrame({
      type: "media.upload",
      filename: label,
      mime_type: "image/jpeg",
      data: b64,
      pin_to_stage: true,
      source: "camera_snapshot",
    });
  }, [sendFrame]);

  const actionCallbacksRef = useRef({
    toggleMic,
    triggerBargeIn,
    captureFrameToStage,
    stopVideoCapture,
    disconnect,
  });
  actionCallbacksRef.current = {
    toggleMic,
    triggerBargeIn,
    captureFrameToStage,
    stopVideoCapture,
    disconnect,
  };

  const renderBrowserPipContent = useCallback(
    (pipWin: Window) => {
      const doc = pipWin.document;
      if (!doc || !doc.body) return;
      const isDark = detectHostThemeKind() === "dark";
      const bg = isDark ? "#1e1c1a" : "#fdfcf9";
      const fg = isDark ? "#e8e4de" : "#1c1816";
      const border = isDark ? "#3a3634" : "#e6decc";
      const primary = isDark ? "#d4734b" : "#b0501e";
      const statusText = stageBuildingTopic
        ? "建板中…"
        : sessionState === "SPEAKING"
          ? "导师讲解中"
          : sessionState === "THINKING"
            ? "思考中…"
            : screenShareActive
              ? "共享屏幕中"
              : "倾听中";
      doc.body.style.cssText = `margin:0;padding:8px 10px;background:${bg};color:${fg};font-family:-apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif;display:flex;align-items:center;justify-content:space-between;gap:8px;height:100vh;box-sizing:border-box;`;
      doc.body.innerHTML = `
        <div style="display:flex;align-items:center;gap:7px;min-width:0;font-size:12.5px;font-weight:600;">
          <span style="width:8px;height:8px;border-radius:999px;background:${micActive ? primary : "#888"};flex-shrink:0;"></span>
          <span style="white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${statusText}</span>
        </div>
        <div style="display:flex;align-items:center;gap:6px;flex-shrink:0;">
          <button id="dt-pip-mic" style="height:30px;padding:0 10px;border-radius:999px;border:1px solid ${border};background:${micActive ? primary : "transparent"};color:${micActive ? "#fff" : fg};cursor:pointer;font-size:12px;">${micActive ? "闭麦" : "开麦"}</button>
          ${sessionState === "SPEAKING" || sessionState === "THINKING" ? `<button id="dt-pip-stop" style="height:30px;padding:0 10px;border-radius:999px;border:1px solid ${border};background:transparent;color:${fg};cursor:pointer;font-size:12px;">打断</button>` : ""}
          ${screenShareActive || cameraActive ? `<button id="dt-pip-pin" style="height:30px;padding:0 10px;border-radius:999px;border:1px solid ${border};background:transparent;color:${fg};cursor:pointer;font-size:12px;">定格</button>` : ""}
          <button id="dt-pip-focus" style="height:30px;padding:0 10px;border-radius:999px;border:1px solid ${border};background:transparent;color:${fg};cursor:pointer;font-size:12px;">白板</button>
          <button id="dt-pip-end" style="height:30px;padding:0 10px;border-radius:999px;border:0;background:#c53a2c;color:#fff;cursor:pointer;font-size:12px;">挂断</button>
        </div>
      `;
      doc.getElementById("dt-pip-mic")?.addEventListener("click", () => void actionCallbacksRef.current.toggleMic());
      doc.getElementById("dt-pip-stop")?.addEventListener("click", () => actionCallbacksRef.current.triggerBargeIn("pip_barge_in"));
      doc.getElementById("dt-pip-pin")?.addEventListener("click", () => actionCallbacksRef.current.captureFrameToStage());
      doc.getElementById("dt-pip-focus")?.addEventListener("click", () => {
        try {
          window.focus();
        } catch {}
      });
      doc.getElementById("dt-pip-end")?.addEventListener("click", () => {
        actionCallbacksRef.current.disconnect();
        optsRef.current.onSessionEnded?.();
      });
    },
    [cameraActive, micActive, screenShareActive, sessionState, stageBuildingTopic],
  );

  useEffect(() => {
    const bridge = getDesktopBridge();
    if (!bridge?.syncCompanion) return undefined;
    void bridge.syncCompanion({
      active: enabled,
      forceVisible: enabled && (screenShareActive || companionOpen),
      connected,
      sessionState,
      micActive,
      screenShareActive,
      cameraActive,
      stageBuildingTopic,
      theme: detectHostThemeKind(),
    });
    return () => {
      if (!enabledRef.current) {
        void bridge.syncCompanion?.({
          active: false,
          forceVisible: false,
          connected: false,
          sessionState: "IDLE",
          micActive: false,
          screenShareActive: false,
          cameraActive: false,
          stageBuildingTopic: null,
          theme: detectHostThemeKind(),
        });
      }
    };
  }, [
    enabled,
    connected,
    sessionState,
    micActive,
    screenShareActive,
    cameraActive,
    stageBuildingTopic,
    companionOpen,
  ]);

  useEffect(() => {
    return () => {
      void getDesktopBridge()?.syncCompanion?.({
        active: false,
        forceVisible: false,
        connected: false,
        sessionState: "IDLE",
        micActive: false,
        screenShareActive: false,
        cameraActive: false,
        stageBuildingTopic: null,
        theme: detectHostThemeKind(),
      });
    };
  }, []);

  useEffect(() => {
    const bridge = getDesktopBridge();
    if (!bridge?.onCompanionAction) return undefined;
    return bridge.onCompanionAction((action) => {
      if (!action || typeof action !== "object") return;
      if (action.type === "toggle_mic") {
        void actionCallbacksRef.current.toggleMic();
      } else if (action.type === "barge_in") {
        actionCallbacksRef.current.triggerBargeIn("companion_barge_in");
      } else if (action.type === "capture_frame") {
        actionCallbacksRef.current.captureFrameToStage();
      } else if (action.type === "stop_share") {
        actionCallbacksRef.current.stopVideoCapture();
      } else if (action.type === "end_call") {
        actionCallbacksRef.current.disconnect();
        optsRef.current.onSessionEnded?.();
      } else if (action.type === "pin_changed") {
        setCompanionOpen(Boolean(action.pinned));
      }
    });
  }, []);

  useEffect(() => {
    const pipWin = pipWindowRef.current;
    if (pipWin && !pipWin.closed) {
      renderBrowserPipContent(pipWin);
    }
  }, [renderBrowserPipContent]);

  const toggleCompanion = useCallback(async () => {
    const bridge = getDesktopBridge();
    if (bridge?.setCompanionPinned) {
      const next = !companionOpen;
      setCompanionOpen(next);
      await bridge.setCompanionPinned(next);
      return;
    }
    const docPip = getDocumentPiP();
    if (pipWindowRef.current && !pipWindowRef.current.closed) {
      closePipWindow();
      return;
    }
    if (!docPip?.requestWindow) {
      setLastError("当前浏览器不支持置顶悬浮窗，建议使用 Open DeepTutor Mac 桌面端。");
      return;
    }
    try {
      const pipWin = await docPip.requestWindow({ width: 380, height: 64 });
      pipWindowRef.current = pipWin;
      setCompanionOpen(true);
      renderBrowserPipContent(pipWin);
      pipWin.addEventListener("pagehide", () => {
        pipWindowRef.current = null;
        setCompanionOpen(false);
      });
    } catch {
      setLastError("未能打开置顶悬浮窗。");
    }
  }, [closePipWindow, companionOpen, renderBrowserPipContent]);

  const uploadFiles = useCallback(
    async (files: FileList | File[]) => {
      const list = Array.from(files);
      for (const file of list) {
        try {
          const b64 = await readFileAsBase64(file);
          sendFrame({
            type: "media.upload",
            filename: file.name,
            mime_type: file.type || "application/octet-stream",
            data: b64,
            pin_to_stage: true,
            source: "upload",
          });
        } catch {
          setLastError(`读取文件失败：${file.name}`);
        }
      }
    },
    [sendFrame],
  );

  const updateLivePrefs = useCallback(
    (patch: {
      thinkingMode?: "auto" | "on" | "off";
      proactiveVideo?: boolean;
      showCaptions?: boolean;
      teachingStyle?: "adaptive" | "lecture_first" | "socratic";
      pauseTolerance?: "fast" | "balanced" | "patient";
    }) => {
      const payload: Record<string, unknown> = { type: "session.prefs.update" };
      if (patch.thinkingMode) {
        setThinkingMode(patch.thinkingMode);
        payload.thinking_mode = patch.thinkingMode;
      }
      if (typeof patch.proactiveVideo === "boolean") {
        setProactiveVideo(patch.proactiveVideo);
        payload.proactive_video = patch.proactiveVideo;
      }
      if (typeof patch.showCaptions === "boolean") {
        setShowCaptions(patch.showCaptions);
        payload.show_captions = patch.showCaptions;
      }
      if (patch.teachingStyle) {
        setTeachingStyle(patch.teachingStyle);
        payload.teaching_style = patch.teachingStyle;
      }
      if (patch.pauseTolerance) {
        setPauseTolerance(patch.pauseTolerance);
        payload.pause_tolerance = patch.pauseTolerance;
      }
      sendFrame(payload);
    },
    [sendFrame],
  );

  const refreshConfig = useCallback(
    (next?: {
      showCaptions?: boolean;
      thinkingMode?: "auto" | "on" | "off";
      proactiveVideo?: boolean;
      teachingStyle?: "adaptive" | "lecture_first" | "socratic";
      pauseTolerance?: "fast" | "balanced" | "patient";
      layers?: RealtimeLayerInfo;
    }) => {
      if (typeof next?.showCaptions === "boolean") {
        setShowCaptions(next.showCaptions);
      }
      if (next?.thinkingMode) {
        setThinkingMode(next.thinkingMode);
      }
      if (typeof next?.proactiveVideo === "boolean") {
        setProactiveVideo(next.proactiveVideo);
      }
      if (next?.teachingStyle) {
        setTeachingStyle(next.teachingStyle);
      }
      if (next?.pauseTolerance) {
        setPauseTolerance(next.pauseTolerance);
      }
      if (next?.layers) {
        setLayers(next.layers);
      }
    },
    [],
  );

  useEffect(() => {
    if (!enabled) return undefined;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.code !== "Space") return;
      if (sessionState !== "SPEAKING" && sessionState !== "THINKING") return;
      const target = e.target as HTMLElement | null;
      const tag = target?.tagName?.toLowerCase();
      if (
        tag === "input" ||
        tag === "textarea" ||
        tag === "button" ||
        target?.isContentEditable
      ) {
        return;
      }
      e.preventDefault();
      triggerBargeIn("spacebar_barge_in");
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [enabled, sessionState, triggerBargeIn]);

  return {
    connected,
    connecting,
    sessionState,
    owner,
    turnPolicy,
    transcript,
    overlay,
    sandboxHtml,
    sandboxSceneId,
    sandboxCommands,
    visualizerPayload,
    activeHint,
    actionLog,
    micActive,
    micLevel,
    assistantLevel,
    audioBlocked,
    resumeAudio,
    openFreeBoard,
    silentMode,
    setSilentMode,
    cameraActive,
    screenShareActive,
    videoStream,
    companionOpen,
    showCaptions,
    setShowCaptions,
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
    boundSessionId,
    lastError,
    connect,
    disconnect,
    sendText,
    sendUiEvent,
    sendStageState,
    sendStageVisualFrame,
    applyLocalOverlay,
    triggerBargeIn,
    requestNextHint,
    toggleMic,
    toggleCamera,
    toggleScreenShare,
    toggleCompanion,
    captureFrameToStage,
    uploadFiles,
    updateLivePrefs,
    refreshConfig,
  };
}
