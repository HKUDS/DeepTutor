import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import RealtimeCoControlPanel from "@/features/realtime-stage/RealtimeCoControlPanel";
import { injectStageBridge } from "@/features/realtime-stage/LiveHtmlSandbox";
import {
  VIDEO_KEEPALIVE_INTERVAL_MS,
  VIDEO_SIGNATURE_COLS,
  VIDEO_SIGNATURE_ROWS,
  computeRgbaLumaSignature,
  decideVideoFrameAction,
  measureFrameSignatureDiff,
  resolveRealtimeWsUrl,
  useRealtimeStage,
  type RealtimeStageController,
} from "@/features/realtime-stage/useRealtimeStage";

function makeController(
  overrides: Partial<RealtimeStageController> = {},
): RealtimeStageController {
  return {
    connected: true,
    connecting: false,
    sessionState: "LISTENING",
    owner: "ai",
    turnPolicy: {
      pause_grace_ms: 4000,
      allow_proactive_hint: true,
      scaffolding_level: 2,
      reason: "waiting_learner_manipulation",
    },
    transcript: [
      { id: "1", turnId: 1, role: "assistant", text: "旧字幕", final: true },
      { id: "2", turnId: 2, role: "assistant", text: "我把斜率调到 2.0 给你看。", final: true },
    ],
    overlay: {
      action: "laser",
      target: { x: 0.5, y: 0.5 },
      label: "",
      duration_ms: 1500,
    },
    sandboxHtml: "<html><head></head><body><div id='demo'>hello</div></body></html>",
    sandboxSceneId: "slope_lab",
    sandboxCommands: [],
    handoffPrompt: null,
    visualizerPayload: null,
    activeHint: null,
    actionLog: [],
    micActive: false,
    cameraActive: false,
    screenShareActive: false,
    videoStream: null,
    companionOpen: false,
    showCaptions: false,
    setShowCaptions: vi.fn(),
    thinkingMode: "auto",
    proactiveVideo: true,
    teachingStyle: "adaptive",
    pauseTolerance: "balanced",
    standbyActive: false,
    solverThinking: false,
    layers: {
      talker: { configured: true, provider: "gemini_live", model: "models/gemini-4-live", voice: "Aoede" },
      dispatcher: { configured: true, binding: "openai", model: "hy4flash", scoped: true },
      thinker: { configured: true, binding: "openai", model: "deepseek-v4-pro", scoped: true },
    },
    layerActivity: null,
    stageBuildingTopic: null,
    boundSessionId: null,
    lastError: null,
    connect: vi.fn(),
    disconnect: vi.fn(),
    sendText: vi.fn(),
    sendUiEvent: vi.fn(),
    sendStageState: vi.fn(),
    sendStageVisualFrame: vi.fn(),
    applyLocalOverlay: vi.fn(),
    triggerBargeIn: vi.fn(),
    requestNextHint: vi.fn(),
    toggleMic: vi.fn(async () => {}),
    toggleCamera: vi.fn(async () => {}),
    toggleScreenShare: vi.fn(async () => {}),
    toggleCompanion: vi.fn(async () => {}),
    captureFrameToStage: vi.fn(),
    uploadFiles: vi.fn(async () => {}),
    updateLivePrefs: vi.fn(),
    refreshConfig: vi.fn(),
    ...overrides,
  };
}

describe("RealtimeCoControlPanel", () => {
  it("hides captions and text input by default for distraction-free stage", () => {
    const controller = makeController({ showCaptions: false });
    const onClose = vi.fn();
    render(<RealtimeCoControlPanel controller={controller} onClose={onClose} />);

    expect(screen.getByTestId("realtime-co-control-panel")).toBeInTheDocument();
    expect(screen.getByTestId("center-board-frame")).toBeInTheDocument();
    expect(screen.getByTestId("live-html-sandbox")).toBeInTheDocument();
    expect(screen.queryByTestId("live-caption")).not.toBeInTheDocument();
    expect(screen.queryByTestId("realtime-text-input")).not.toBeInTheDocument();
    expect(screen.getByTestId("close-realtime-stage")).toHaveTextContent("完成");

    fireEvent.click(screen.getByTestId("close-realtime-stage"));
    expect(onClose).toHaveBeenCalledTimes(1);

    fireEvent.keyDown(window, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(2);
  });

  it("shows single caption only when showCaptions is enabled", () => {
    const controller = makeController({ showCaptions: true });
    render(<RealtimeCoControlPanel controller={controller} onClose={vi.fn()} />);

    expect(screen.getByTestId("live-caption")).toHaveTextContent("我把斜率调到 2.0 给你看。");
    expect(screen.getByTestId("live-caption")).not.toHaveTextContent("旧字幕");
  });

  it("toggles optional keyboard input and plus upload menu", () => {
    const controller = makeController();
    render(<RealtimeCoControlPanel controller={controller} onClose={vi.fn()} />);

    fireEvent.click(screen.getByTestId("realtime-plus-button"));
    expect(screen.getByTestId("realtime-plus-menu")).toBeInTheDocument();
    expect(screen.getByTestId("upload-image-action")).toBeInTheDocument();
    expect(screen.getByTestId("upload-doc-action")).toBeInTheDocument();

    fireEvent.click(screen.getByTestId("realtime-keyboard-toggle"));
    const input = screen.getByTestId("realtime-text-input");
    fireEvent.change(input, { target: { value: "换一题背诵" } });
    fireEvent.click(screen.getByTestId("realtime-send-button"));
    expect(controller.sendText).toHaveBeenCalledWith("换一题背诵");
  });

  it("shows stop/barge-in control while AI is speaking", () => {
    const controller = makeController({ sessionState: "SPEAKING" });
    render(<RealtimeCoControlPanel controller={controller} onClose={vi.fn()} />);

    fireEvent.click(screen.getByTestId("barge-in-button"));
    expect(controller.triggerBargeIn).toHaveBeenCalledWith("button_barge_in");
  });

  it("injects bidirectional window.stage bridge into sandbox html", () => {
    const raw =
      "<html><head><title>x</title><style>.formula{fill:#111;}</style></head><body></body></html>";
    const injected = injectStageBridge(raw, "dark");
    expect(injected).toContain("data-dt-wb-theme");
    expect(injected).toContain(".wb-shell");
    expect(injected).toContain("--v-coral");
    expect(injected).toContain("--v-ink");
    expect(injected).toContain("--dt-primary");
    expect(injected).toContain("enforceThemeContrast");
    expect(injected).toContain("deeptutor:stage:ui-event");
    expect(injected).toContain("deeptutor:stage:ready");
    expect(injected).toContain("deeptutor:stage:visual-frame");
    expect(injected).toContain("deeptutor:stage:auto-overlay");
    expect(injected).toContain("aiOperatingUntil");
    expect(injected).toContain("mountedAt");
    expect(injected).toContain("autoHealLayout");
    expect(injected).toContain("visually_blank");
    expect(injected).toContain("executeUniversalOperate");
    expect(injected).toContain('defineProperty(window.stage, "onHostMessage"');
    // Host theme style is injected before </head> so it comes after model author styles
    expect(injected.indexOf(".formula{fill:#111;}")).toBeLessThan(
      injected.indexOf("data-dt-wb-theme"),
    );
  });

  it("resolves realtime WebSocket URL via desktop bridge backendUrl when present", () => {
    const win = window as unknown as { deeptutorDesktop?: { backendUrl?: string } };
    const prev = win.deeptutorDesktop;
    win.deeptutorDesktop = { backendUrl: "http://127.0.0.1:18820" };
    try {
      const url = resolveRealtimeWsUrl({ sessionId: "s-1", workspaceId: "w-1" });
      expect(url).toContain("ws://127.0.0.1:18820/api/voice/realtime");
      expect(url).toContain("session_id=s-1");
      expect(url).toContain("workspace_id=w-1");
    } finally {
      win.deeptutorDesktop = prev;
    }
  });

  it("shows student handoff banner when handoffPrompt is active", () => {
    const controller = makeController({
      handoffPrompt: "试着把倾角拖到 60°，观察两个分力谁更大",
    });
    render(<RealtimeCoControlPanel controller={controller} onClose={vi.fn()} />);

    expect(screen.getByTestId("stage-handoff-banner")).toHaveTextContent(
      "试着把倾角拖到 60°，观察两个分力谁更大",
    );
  });

  it("shows live building skeleton when stage is building and empty", () => {
    const controller = makeController({
      sandboxHtml: "",
      sandboxSceneId: "",
      stageBuildingTopic: "斜面重力分解",
    });
    render(<RealtimeCoControlPanel controller={controller} onClose={vi.fn()} />);

    expect(screen.getByTestId("live-sandbox-building")).toHaveTextContent("正在构建互动白板：斜面重力分解");
    expect(controller.sendStageState).toHaveBeenCalledWith(
      expect.objectContaining({ mounted: false, empty: true }),
    );
  });

  it("shows one-click stop button inside screen share PiP preview", () => {
    const fakeStream = { getTracks: () => [] } as unknown as MediaStream;
    const controller = makeController({
      screenShareActive: true,
      videoStream: fakeStream,
    });
    render(<RealtimeCoControlPanel controller={controller} onClose={vi.fn()} />);

    expect(screen.getByTestId("realtime-pip-preview")).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("stop-video-share-button"));
    expect(controller.toggleScreenShare).toHaveBeenCalledTimes(1);
  });

  it("shows explicit screen-share indicator only when screenShareActive is true", () => {
    const inactiveCtrl = makeController({ screenShareActive: false });
    const { rerender } = render(
      <RealtimeCoControlPanel controller={inactiveCtrl} onClose={vi.fn()} />,
    );
    expect(screen.queryByTestId("screen-share-indicator")).not.toBeInTheDocument();

    const fakeStream = { getTracks: () => [] } as unknown as MediaStream;
    const activeCtrl = makeController({
      screenShareActive: true,
      videoStream: fakeStream,
    });
    rerender(<RealtimeCoControlPanel controller={activeCtrl} onClose={vi.fn()} />);
    const indicator = screen.getByTestId("screen-share-indicator");
    expect(indicator).toBeInTheDocument();
    expect(indicator).toHaveTextContent("正在共享屏幕");
    fireEvent.click(indicator);
    expect(activeCtrl.toggleScreenShare).toHaveBeenCalledTimes(1);
  });

  it("toggles floating companion window from bottom control bar", () => {
    const controller = makeController();
    render(<RealtimeCoControlPanel controller={controller} onClose={vi.fn()} />);

    fireEvent.click(screen.getByTestId("realtime-companion-button"));
    expect(controller.toggleCompanion).toHaveBeenCalledTimes(1);
  });

  it("opens top-left quick prefs popover to switch thinking mode and shows standby tag", () => {
    const controller = makeController({ thinkingMode: "auto", standbyActive: false });
    const { rerender } = render(
      <RealtimeCoControlPanel controller={controller} onClose={vi.fn()} />,
    );

    const trigger = screen.getByTestId("realtime-quick-prefs-trigger");
    expect(trigger).toHaveTextContent("思考:自动");
    fireEvent.click(trigger);

    expect(screen.getByTestId("realtime-quick-prefs-popover")).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("thinking-mode-on"));
    expect(controller.updateLivePrefs).toHaveBeenCalledWith({ thinkingMode: "on" });

    fireEvent.click(screen.getByTestId("toggle-proactive-video"));
    expect(controller.updateLivePrefs).toHaveBeenCalledWith({ proactiveVideo: false });

    rerender(
      <RealtimeCoControlPanel
        controller={makeController({ standbyActive: true })}
        onClose={vi.fn()}
      />,
    );
    expect(screen.getByTestId("realtime-quick-prefs-trigger")).toHaveTextContent("安静待机");
  });

  it("injects canvas stroke-pause debounce and renders Visual Guidance dimming on annotate", () => {
    const injected = injectStageBridge("<html><head></head><body><canvas id='free-canvas'></canvas></body></html>");
    expect(injected).toContain("canvas_stroke_pause");
    expect(injected).toContain("1100");

    const controller = makeController({
      overlay: {
        action: "annotate",
        target: { x: 48, y: 42, width: 24, height: 18 },
        label: "看这里：θ增大",
        duration_ms: 2000,
      },
    });
    render(<RealtimeCoControlPanel controller={controller} onClose={vi.fn()} />);
    const annotateEl = screen.getByTestId("stage-overlay-annotate");
    expect(annotateEl.style.boxShadow).toContain("9999px");
  });

  it("auto-starts microphone when realtime voice stage opens", async () => {
    const stopTrack = vi.fn();
    const fakeStream = { getTracks: () => [{ stop: stopTrack }] } as unknown as MediaStream;
    const getUserMedia = vi.fn(async () => fakeStream);
    const origMediaDevices = navigator.mediaDevices;
    const origWebSocket = globalThis.WebSocket;
    Object.defineProperty(navigator, "mediaDevices", {
      configurable: true,
      value: { getUserMedia },
    });
    class FakeWS {
      static OPEN = 1;
      static CONNECTING = 0;
      readyState = 0;
      binaryType = "arraybuffer";
      addEventListener = vi.fn();
      send = vi.fn();
      close = vi.fn();
    }
    Object.defineProperty(globalThis, "WebSocket", {
      configurable: true,
      value: FakeWS,
    });

    function Harness() {
      const ctrl = useRealtimeStage({ enabled: true });
      return <div data-testid="mic-flag">{String(ctrl.micActive)}</div>;
    }

    try {
      const { unmount } = render(<Harness />);
      await waitFor(() => {
        expect(getUserMedia).toHaveBeenCalledWith(
          expect.objectContaining({
            audio: expect.objectContaining({ echoCancellation: true }),
          }),
        );
      });
      await waitFor(() => {
        expect(screen.getByTestId("mic-flag")).toHaveTextContent("true");
      });
      unmount();
      expect(stopTrack).toHaveBeenCalled();
    } finally {
      Object.defineProperty(navigator, "mediaDevices", {
        configurable: true,
        value: origMediaDevices,
      });
      Object.defineProperty(globalThis, "WebSocket", {
        configurable: true,
        value: origWebSocket,
      });
    }
  });

  it("deduplicates static screen frames, catches localized formula edits, and upgrades settled frames to 1600px HD", () => {
    const pixelCount = VIDEO_SIGNATURE_COLS * VIDEO_SIGNATURE_ROWS;
    const makeSolidSig = (luma: number) => {
      const rgba = new Uint8ClampedArray(pixelCount * 4);
      for (let i = 0; i < pixelCount; i += 1) {
        rgba[i * 4] = luma;
        rgba[i * 4 + 1] = luma;
        rgba[i * 4 + 2] = luma;
        rgba[i * 4 + 3] = 255;
      }
      return computeRgbaLumaSignature(rgba, pixelCount);
    };

    const pageA = makeSolidSig(240);
    const first = decideVideoFrameAction({
      kind: "screen",
      nowMs: 1000,
      currentSig: pageA,
      prevTickSig: null,
      lastSentSig: null,
      lastSentAtMs: 0,
      lastSentWasPreview: false,
      pendingChangeSinceMs: null,
    });
    expect(first.action).toBe("send_hd");
    expect(first.maxEdge).toBe(1600);
    expect(first.quality).toBe(0.84);

    // Static page stays skipped until keepalive interval
    const staticTick1 = decideVideoFrameAction({
      kind: "screen",
      nowMs: 2000,
      currentSig: pageA,
      prevTickSig: pageA,
      lastSentSig: pageA,
      lastSentAtMs: 1000,
      lastSentWasPreview: false,
      pendingChangeSinceMs: null,
    });
    expect(staticTick1.action).toBe("skip");

    const staticTick10s = decideVideoFrameAction({
      kind: "screen",
      nowMs: 11_000,
      currentSig: pageA,
      prevTickSig: pageA,
      lastSentSig: pageA,
      lastSentAtMs: 1000,
      lastSentWasPreview: false,
      pendingChangeSinceMs: null,
    });
    expect(staticTick10s.action).toBe("skip");

    const keepalive = decideVideoFrameAction({
      kind: "screen",
      nowMs: 1000 + VIDEO_KEEPALIVE_INTERVAL_MS,
      currentSig: pageA,
      prevTickSig: pageA,
      lastSentSig: pageA,
      lastSentAtMs: 1000,
      lastSentWasPreview: false,
      pendingChangeSinceMs: null,
    });
    expect(keepalive.action).toBe("send_hd");

    // Localized formula edit (~1.4% of grid cells changed, settled) triggers HD update
    const pageAEdited = new Uint8Array(pageA);
    for (let i = 0; i < 8; i += 1) {
      pageAEdited[i] = 180;
    }
    expect(measureFrameSignatureDiff(pageA, pageAEdited).changedRatio).toBeGreaterThan(0.01);
    const localized = decideVideoFrameAction({
      kind: "screen",
      nowMs: 5000,
      currentSig: pageAEdited,
      prevTickSig: pageAEdited,
      lastSentSig: pageA,
      lastSentAtMs: 1000,
      lastSentWasPreview: false,
      pendingChangeSinceMs: null,
    });
    expect(localized.action).toBe("send_hd");
    expect(localized.maxEdge).toBe(1600);

    // Fast mid-scroll frames are suppressed initially, emit a preview after >=2.4s,
    // and upgrade to 1600px HD immediately once settled (even if signature matches preview)
    const scrollMid1 = makeSolidSig(140);
    const scrollMid2 = makeSolidSig(80);
    const scrollingEarly = decideVideoFrameAction({
      kind: "screen",
      nowMs: 6000,
      currentSig: scrollMid1,
      prevTickSig: pageAEdited,
      lastSentSig: pageAEdited,
      lastSentAtMs: 5000,
      lastSentWasPreview: false,
      pendingChangeSinceMs: null,
    });
    expect(scrollingEarly.action).toBe("skip");
    expect(scrollingEarly.nextPendingChangeSinceMs).toBe(6000);

    const scrollingLong = decideVideoFrameAction({
      kind: "screen",
      nowMs: 8500,
      currentSig: scrollMid2,
      prevTickSig: scrollMid1,
      lastSentSig: pageAEdited,
      lastSentAtMs: 5000,
      lastSentWasPreview: false,
      pendingChangeSinceMs: 6000,
    });
    expect(scrollingLong.action).toBe("send_preview");
    expect(scrollingLong.maxEdge).toBe(960);

    const settledAfterPreview = decideVideoFrameAction({
      kind: "screen",
      nowMs: 9200,
      currentSig: scrollMid2,
      prevTickSig: scrollMid2,
      lastSentSig: scrollMid2,
      lastSentAtMs: 8500,
      lastSentWasPreview: true,
      pendingChangeSinceMs: 8500,
    });
    expect(settledAfterPreview.action).toBe("send_hd");
    expect(settledAfterPreview.maxEdge).toBe(1600);
  });
});
