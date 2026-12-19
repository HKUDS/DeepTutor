import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { useChatAutoScroll } from "@/hooks/useChatAutoScroll";
import { useLayoutEffect } from "react";

let height: number;
let viewport: number;
let bottomRounding: number;
let top: number;
let following: { current: boolean };
let frames: Map<number, FrameRequestCallback>;
let nextFrame: number;
let mutations: Array<() => void>;
let resizes: Array<() => void>;
let scrollHeightReads: number;

function flushLayout() {
  act(() => {
    mutations.forEach(callback => callback());
    resizes.forEach(callback => callback());
    const pending = [...frames.values()];
    frames.clear();
    pending.forEach(callback => callback(performance.now()));
  });
}

function Harness({
  streaming = true, composerHeight = 0, onScrollAwayChange,
}: { streaming?: boolean; composerHeight?: number; onScrollAwayChange?: (away: boolean) => void }) {
  const { containerRef, endRef, handleScroll, shouldAutoScrollRef } = useChatAutoScroll({ hasMessages: true, isStreaming: streaming,
    composerHeight, messageCount: 2, lastMessageContent: "Reply", onScrollAwayChange });
  useLayoutEffect(() => { following = shouldAutoScrollRef; }, [shouldAutoScrollRef]);
  return <div data-testid="scroll" onScroll={handleScroll} ref={containerRef}>
    <div><p>Question</p><p>Reply</p><button>Open working notes</button><div ref={endRef} /></div>
  </div>;
}

beforeEach(() => {
  height = 1000; viewport = 200; bottomRounding = 0; top = 0; nextFrame = 0;
  scrollHeightReads = 0;
  frames = new Map(); mutations = []; resizes = [];
  vi.spyOn(Element.prototype, "clientHeight", "get").mockImplementation(() => viewport);
  vi.spyOn(Element.prototype, "scrollHeight", "get").mockImplementation(() => {
    scrollHeightReads += 1;
    return height;
  });
  vi.spyOn(Element.prototype, "scrollTop", "get").mockImplementation(() => top);
  vi.spyOn(Element.prototype, "scrollTop", "set").mockImplementation(value => {
    top = Math.max(0, Math.min(value, height - viewport - bottomRounding));
  });
  vi.useFakeTimers();
  vi.stubGlobal("requestAnimationFrame", (callback: FrameRequestCallback) => {
    frames.set(++nextFrame, callback); return nextFrame;
  });
  vi.stubGlobal("cancelAnimationFrame", (id: number) => frames.delete(id));
  vi.stubGlobal("MutationObserver", class {
    callback: () => void;
    constructor(callback: () => void) { this.callback = callback; }
    observe() { mutations.push(this.callback); }
    disconnect() { mutations = mutations.filter(callback => callback !== this.callback); }
  });
  vi.stubGlobal("ResizeObserver", class {
    callback: () => void;
    constructor(callback: () => void) { this.callback = callback; }
    observe() { resizes.push(this.callback); }
    unobserve() {}
    disconnect() { resizes = resizes.filter(callback => callback !== this.callback); }
  });
});
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });

it("does not mistake automatic scroll clamping on a collapsing trace for user scrolling", () => {
  render(<Harness />); flushLayout();
  expect(top).toBe(800);
  // The browser clamps scrollTop when a disclosure makes the document shorter.
  height = 500; top = 300;
  fireEvent.scroll(screen.getByTestId("scroll")); flushLayout();
  expect(following.current).toBe(true);
  height = 1400; flushLayout();
  expect(top).toBe(1200);
});

it.each(["content", "viewport"])("keeps following when %s geometry clamps to a fractional bottom", (change) => {
  bottomRounding = 0.4;
  const onScrollAwayChange = vi.fn();
  render(<Harness onScrollAwayChange={onScrollAwayChange} />); flushLayout();
  expect(top).toBe(799.6);
  if (change === "content") height -= 150;
  else viewport += 150;
  bottomRounding = 0.8;
  top = 649.2;
  fireEvent.scroll(screen.getByTestId("scroll"));
  expect(following.current).toBe(true);
  height += 150;
  flushLayout();
  expect(top).toBe(799.2);
  expect(onScrollAwayChange).not.toHaveBeenCalled();
});

it("keeps a one-pixel drag distinct from rounding at the end", () => {
  const onScrollAwayChange = vi.fn();
  render(<Harness onScrollAwayChange={onScrollAwayChange} />); flushLayout();
  const transcript = screen.getByTestId("scroll");
  top = 799;
  fireEvent.scroll(transcript);
  expect(following.current).toBe(false);
  expect(onScrollAwayChange.mock.calls).toEqual([[true]]);
  top = 800;
  fireEvent.scroll(transcript);
  height = 950;
  top = 749;
  fireEvent.scroll(transcript);
  expect(following.current).toBe(false);
  expect(onScrollAwayChange.mock.calls).toEqual([[true], [false], [true]]);
});

it("keeps the latest messages in view when late content grows after stream settlement", () => {
  render(<Harness streaming={false} />); flushLayout();
  act(() => vi.advanceTimersByTime(15000));
  height = 1800;
  act(() => resizes.forEach(callback => callback()));
  expect(top).toBe(1600);
  expect(frames.size).toBe(0);
});

it("coalesces streaming layout changes into the next frame", () => {
  render(<Harness />); flushLayout();
  height = 1400;
  act(() => resizes.forEach(callback => { callback(); callback(); }));
  expect(top).toBe(800);
  expect(frames.size).toBe(1);
  flushLayout();
  expect(top).toBe(1200);
});

it("pauses on a four-pixel drag and keeps the position until the true bottom", () => {
  const onScrollAwayChange = vi.fn();
  render(<Harness onScrollAwayChange={onScrollAwayChange} />); flushLayout();
  const transcript = screen.getByTestId("scroll");
  top = 796; fireEvent.scroll(transcript);
  expect(following.current).toBe(false);
  height = 1100; flushLayout();
  expect(top).toBe(796);
  top = 835; fireEvent.scroll(transcript);
  expect(following.current).toBe(false);
  expect(onScrollAwayChange.mock.calls).toEqual([[true]]);
  for (const distance of [4, 3, 2, 1]) {
    top = 900 - distance; fireEvent.scroll(transcript);
    expect(following.current).toBe(false);
  }
  top = 900; fireEvent.scroll(transcript);
  expect(following.current).toBe(true);
  expect(onScrollAwayChange.mock.calls).toEqual([[true], [false]]);
});

it("hides the action when layout clamps to the end without resuming a paused transcript", () => {
  const onScrollAwayChange = vi.fn();
  render(<Harness streaming={false} onScrollAwayChange={onScrollAwayChange} />); flushLayout();
  const transcript = screen.getByTestId("scroll");
  top = 400; fireEvent.scroll(transcript);
  height = 500; top = 300; flushLayout();
  fireEvent.scroll(transcript);
  expect(following.current).toBe(false);
  expect(onScrollAwayChange.mock.calls).toEqual([[true], [false]]);
  height = 700; flushLayout();
  expect(top).toBe(300);
  expect(onScrollAwayChange).toHaveBeenLastCalledWith(true);
  height = 200; top = 0; flushLayout();
  expect(following.current).toBe(true);
  expect(onScrollAwayChange).toHaveBeenLastCalledWith(false);
});

it.each([649.2, 650.4])("keeps a paused transcript paused after a fractional clamp to %s", (clampedTop) => {
  const onScrollAwayChange = vi.fn();
  render(<Harness streaming={false} onScrollAwayChange={onScrollAwayChange} />); flushLayout();
  const transcript = screen.getByTestId("scroll");
  top = 700;
  fireEvent.scroll(transcript);
  height = 850;
  top = clampedTop;
  flushLayout();
  fireEvent.scroll(transcript);
  expect(following.current).toBe(false);
  expect(onScrollAwayChange.mock.calls).toEqual([[true], [false]]);
  height = 1000;
  flushLayout();
  expect(top).toBe(clampedTop);
  expect(onScrollAwayChange).toHaveBeenLastCalledWith(true);
});

it("does not pull a reader back down after an upward wheel gesture", () => {
  render(<Harness />); flushLayout();
  fireEvent.wheel(screen.getByTestId("scroll"), { deltaY: -20 });
  top = 400; fireEvent.scroll(screen.getByTestId("scroll"));
  height = 1800; flushLayout();
  expect(top).toBe(400);
  expect(following.current).toBe(false);
});

it("recognizes manual scrollbar movement without requiring a wheel gesture", () => {
  render(<Harness />); flushLayout();
  top = 400; fireEvent.scroll(screen.getByTestId("scroll"));
  height = 1800; flushLayout();
  expect(top).toBe(400);
  expect(following.current).toBe(false);
});

it("respects even a small deliberate upward scroll near the live end", () => {
  render(<Harness />); flushLayout();
  fireEvent.wheel(screen.getByTestId("scroll"), { deltaY: -20 });
  top = 780; fireEvent.scroll(screen.getByTestId("scroll"));
  height = 1800; flushLayout();
  expect(top).toBe(780);
  expect(following.current).toBe(false);
  top = 1600; fireEvent.scroll(screen.getByTestId("scroll"));
  expect(following.current).toBe(true);
});

it("does not yank the viewport when the reader opens working notes", () => {
  render(<Harness streaming={false} />); flushLayout();
  fireEvent.pointerDown(screen.getByRole("button", { name: "Open working notes" }));
  height = 1800; flushLayout();
  expect(top).toBe(800);
  expect(following.current).toBe(false);
});

it("lets the reader drag the scrollbar up while the reply is still growing (#2072)", () => {
  render(<Harness />); flushLayout();
  expect(top).toBe(800);
  // A scrollbar drag fires no wheel/key event, and while streaming the reply
  // grows between the drag and its scroll event.
  top = 300; height = 1100;
  fireEvent.scroll(screen.getByTestId("scroll")); flushLayout();
  expect(following.current).toBe(false);
  height = 1400; flushLayout();
  expect(top).toBe(300);
  // Dragging back to the live end follows again, even as it grows.
  top = 1220; height = 1420;
  fireEvent.scroll(screen.getByTestId("scroll")); flushLayout();
  expect(following.current).toBe(true);
  height = 1600; flushLayout();
  expect(top).toBe(1400);
});

it("does not pin the transcript when only the composer height changes (#2743)", () => {
  const { rerender } = render(<Harness composerHeight={80} />);
  flushLayout();
  expect(top).toBe(800);
  expect(following.current).toBe(true);
  scrollHeightReads = 0;

  rerender(<Harness composerHeight={160} />);
  expect(scrollHeightReads).toBe(0);
  expect(top).toBe(800);
  expect(following.current).toBe(true);
});
