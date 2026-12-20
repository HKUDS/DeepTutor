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
    silentMode: false,
    setSilentMode: vi.fn(),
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
  it("keeps stage distraction-free without model debug chrome or duplicate exit buttons", () => {
    const controller = makeController({ showCaptions: false });
    const onClose = vi.fn();
    render(<RealtimeCoControlPanel controller={controller} onClose={onClose} />);

    expect(screen.getByTestId("realtime-co-control-panel")).toBeInTheDocument();
    expect(screen.getByTestId("center-board-frame")).toBeInTheDocument();
    expect(screen.getByTestId("live-html-sandbox")).toBeInTheDocument();
    expect(screen.queryByTestId("live-caption")).not.toBeInTheDocument();
    expect(screen.queryByTestId("realtime-text-input")).not.toBeInTheDocument();
    // Removed debug chrome & duplicate buttons
    expect(screen.queryByTestId("realtime-quick-prefs-trigger")).not.toBeInTheDocument();
    expect(screen.queryByTestId("close-realtime-stage")).not.toBeInTheDocument();
    expect(screen.queryByTestId("realtime-settings-button")).not.toBeInTheDocument();
    expect(screen.queryByTestId("toggle-vibe-drawer")).not.toBeInTheDocument();

    fireEvent.click(screen.getByTestId("realtime-end-call-button"));
    expect(onClose).toHaveBeenCalledTimes(1);

    fireEvent.keyDown(window, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(2);
  });

  it("renders C2 pure soundfield without empty dot-grid placeholder when no canvas is mounted", () => {
    const controller = makeController({
      sandboxHtml: "",
      sandboxSceneId: "",
      stageBuildingTopic: null,
    });
    render(<RealtimeCoControlPanel controller={controller} onClose={vi.fn()} initialTopic="口语对练" />);

    expect(screen.getByTestId("pure-soundfield-stage")).toBeInTheDocument();
    expect(screen.queryByTestId("live-sandbox-empty")).not.toBeInTheDocument();
    expect(screen.queryByTestId("center-board-frame")).not.toBeInTheDocument();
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

  it("collapses to non-blocking companion bar during screen share instead of hijacking fullscreen", () => {
    const fakeStream = { getTracks: () => [] } as unknown as MediaStream;
    const controller = makeController({
      screenShareActive: true,
      videoStream: fakeStream,
    });
    render(<RealtimeCoControlPanel controller={controller} onClose={vi.fn()} />);

    expect(screen.getByTestId("screen-share-companion")).toBeInTheDocument();
    expect(screen.queryByTestId("realtime-co-control-panel")).not.toBeInTheDocument();
    expect(screen.getByTestId("realtime-pip-preview")).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("screen-share-indicator"));
    expect(controller.toggleScreenShare).toHaveBeenCalledTimes(1);
  });

  it("toggles floating companion window from folded plus menu", () => {
    const controller = makeController();
    render(<RealtimeCoControlPanel controller={controller} onClose={vi.fn()} />);

    fireEvent.click(screen.getByTestId("realtime-plus-button"));
    fireEvent.click(screen.getByTestId("realtime-companion-button"));
    expect(controller.toggleCompanion).toHaveBeenCalledTimes(1);
  });

  it("supports 1-line top branch breadcrumb synced with live tutor and layered Escape closing", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/vibe/branches/fork")) {
        return new Response(
          JSON.stringify({
            branch: {
              name: "branch/kp/nuclear-charge",
              head_commit_id: "12345678",
              parent_branch: "main",
              parent_commit_id: null,
              anchor_step: 1,
              concept: "核电荷数",
              created_at: 1700000000,
            },
          }),
          { status: 200 },
        );
      }
      if (url.includes("/vibe/branches/merge")) {
        return new Response(JSON.stringify({ commit: { commit_id: "87654321" } }), { status: 200 });
      }
      return new Response("{}", { status: 404 });
    });
    vi.stubGlobal("fetch", fetchMock);

    const controller = makeController();
    const onClose = vi.fn();
    try {
      render(<RealtimeCoControlPanel controller={controller} onClose={onClose} />);

      fireEvent.click(screen.getByTestId("open-branch-popover"));
      expect(screen.getByTestId("branch-fork-popover")).toBeInTheDocument();

      // Escape closes the branch popover instead of killing the entire voice lesson
      fireEvent.keyDown(window, { key: "Escape" });
      expect(screen.queryByTestId("branch-fork-popover")).not.toBeInTheDocument();
      expect(onClose).not.toHaveBeenCalled();

      // Reopen and fork a side branch
      fireEvent.click(screen.getByTestId("open-branch-popover"));
      fireEvent.change(screen.getByTestId("branch-concept-input"), {
        target: { value: "核电荷数" },
      });
      fireEvent.click(screen.getByTestId("branch-fork-submit"));

      await waitFor(() => {
        expect(screen.getByTestId("branch-breadcrumb")).toHaveTextContent("核电荷数");
      });
      expect(controller.sendUiEvent).toHaveBeenCalledWith(
        "branch.forked",
        expect.objectContaining({ concept: "核电荷数" }),
      );
      expect(controller.sendText).toHaveBeenCalled();

      fireEvent.click(screen.getByTestId("branch-return-main"));
      await waitFor(() => {
        expect(screen.queryByTestId("branch-breadcrumb")).not.toBeInTheDocument();
      });
      expect(controller.sendUiEvent).toHaveBeenCalledWith(
        "branch.merged",
        expect.objectContaining({ concept: "核电荷数" }),
      );
    } finally {
      vi.restoreAllMocks();
    }
  });

  it("runs two-stage full-screen Feynman retell (C2 pure soundfield -> C1 dual-diagram comparison)", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      if (String(input).includes("/vibe/retell-diff")) {
        return new Response(
          JSON.stringify({
            diff: {
              is_mastered: false,
              learner_model: {
                role: "learner",
                title: "你的模型",
                nodes: [
                  {
                    node_id: "n1",
                    slot_index: 0,
                    label: "只看电子数",
                    status: "error",
                    color: "red",
                    border_style: "solid",
                    is_empty_box: false,
                    note: "应由质子数决定元素种类",
                    expected_label: "质子数决定元素种类",
                  },
                ],
              },
              corrected_model: {
                role: "corrected",
                title: "修正模型",
                nodes: [
                  {
                    node_id: "c1",
                    slot_index: 0,
                    label: "质子数决定元素种类",
                    status: "corrected",
                    color: "yellow",
                    border_style: "solid",
                    is_empty_box: false,
                    note: "",
                    expected_label: "质子数决定元素种类",
                  },
                ],
              },
              error_count: 1,
              missing_count: 0,
              matched_count: 0,
              summary: "1 mismatch",
            },
            artifact: null,
          }),
          { status: 200 },
        );
      }
      return new Response("{}", { status: 404 });
    });
    vi.stubGlobal("fetch", fetchMock);

    const controller = makeController({
      micActive: false,
      silentMode: true,
    });
    try {
      render(<RealtimeCoControlPanel controller={controller} onClose={vi.fn()} initialTopic="原子结构" />);

      // Start retell: hides whiteboard and enters C2 pure soundfield speak phase
      fireEvent.click(screen.getByTestId("start-feynman-retell"));
      expect(screen.getByTestId("retell-speak-phase")).toBeInTheDocument();
      expect(screen.queryByTestId("live-html-sandbox")).not.toBeInTheDocument();
      expect(screen.getByTestId("silent-text-mode-badge")).toBeInTheDocument();

      fireEvent.change(screen.getByTestId("retell-silent-fallback-input"), {
        target: { value: "我记得是只看电子数" },
      });
      fireEvent.click(screen.getByTestId("retell-finish-button"));

      // Phase 2: full-screen dual-diagram comparison in C1 central canvas
      await waitFor(() => {
        expect(screen.getByTestId("retell-dual-compare")).toBeInTheDocument();
      });
      expect(screen.getByText("你的模型")).toBeInTheDocument();
      expect(screen.getByText("修正模型")).toBeInTheDocument();
      expect(screen.getAllByText(/质子数决定元素种类/).length).toBeGreaterThanOrEqual(2);
    } finally {
      vi.restoreAllMocks();
    }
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

  it("never auto-saves blank free_board scratchpads into Space 2 artifacts", async () => {
    const fetchMock = vi.fn(async (_input: RequestInfo | URL) => new Response("{}", { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    try {
      const controller = makeController({
        sandboxHtml: "<html><body><canvas id='free-canvas'></canvas></body></html>",
        sandboxSceneId: "free_board",
      });
      render(<RealtimeCoControlPanel controller={controller} onClose={vi.fn()} />);
      await new Promise((resolve) => setTimeout(resolve, 40));
      const artifactPosts = fetchMock.mock.calls.filter(([url]) =>
        String(url).includes("/vibe/artifacts"),
      );
      expect(artifactPosts.length).toBe(0);
    } finally {
      vi.restoreAllMocks();
    }
  });

  it("keeps audio unmuted when sending text during active voice mode and allows one-click unmute when muted", () => {
    const setSilentMode = vi.fn();
    const resumeAudio = vi.fn(async () => {});
    const sendText = vi.fn();
    const controller = makeController({
      micActive: true,
      silentMode: false,
      sendText,
      setSilentMode,
      resumeAudio,
    });
    const { rerender } = render(<RealtimeCoControlPanel controller={controller} onClose={vi.fn()} />);

    fireEvent.click(screen.getByTestId("realtime-keyboard-toggle"));
    fireEvent.change(screen.getByTestId("realtime-text-input"), {
      target: { value: "y = sin(2x + π/3)" },
    });
    fireEvent.click(screen.getByTestId("realtime-send-button"));
    expect(sendText).toHaveBeenCalledWith("y = sin(2x + π/3)");

    // In explicit silent mode, shows full multi-line reply and 1-tap unmute badge
    rerender(
      <RealtimeCoControlPanel
        controller={makeController({
          micActive: false,
          silentMode: true,
          setSilentMode,
          resumeAudio,
        })}
        onClose={vi.fn()}
      />,
    );
    expect(screen.getByTestId("live-caption")).toHaveTextContent("我把斜率调到 2.0 给你看。");
    fireEvent.click(screen.getByTestId("silent-text-mode-badge"));
    expect(setSilentMode).toHaveBeenCalledWith(false);
    expect(resumeAudio).toHaveBeenCalledTimes(1);
  });
});
