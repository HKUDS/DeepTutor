import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { useChatAutoScroll } from "@/hooks/useChatAutoScroll";
import { useLayoutEffect } from "react";

let height: number;
let top: number;
let following: { current: boolean };
let frames: Map<number, FrameRequestCallback>;
let nextFrame: number;
let mutations: Array<() => void>;
let resizes: Array<() => void>;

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
  streaming = true, onScrollAwayChange,
}: { streaming?: boolean; onScrollAwayChange?: (away: boolean) => void }) {
  const { containerRef, endRef, handleScroll, shouldAutoScrollRef } = useChatAutoScroll({ hasMessages: true, isStreaming: streaming,
    composerHeight: 0, messageCount: 2, lastMessageContent: "Reply", onScrollAwayChange });
  useLayoutEffect(() => { following = shouldAutoScrollRef; }, [shouldAutoScrollRef]);
  return <div data-testid="scroll" onScroll={handleScroll} ref={containerRef}>
    <div><p>Question</p><p>Reply</p><button>Open working notes</button><div ref={endRef} /></div>
  </div>;
}

beforeEach(() => {
  height = 1000; top = 0; nextFrame = 0;
  frames = new Map(); mutations = []; resizes = [];
  vi.spyOn(Element.prototype, "clientHeight", "get").mockReturnValue(200);
  vi.spyOn(Element.prototype, "scrollHeight", "get").mockImplementation(() => height);
  vi.spyOn(Element.prototype, "scrollTop", "get").mockImplementation(() => top);
  vi.spyOn(Element.prototype, "scrollTop", "set").mockImplementation(value => {
    top = Math.max(0, Math.min(value, height - 200));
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

it("keeps the latest messages in view when late content grows after stream settlement", () => {
  render(<Harness streaming={false} />); flushLayout();
  act(() => vi.advanceTimersByTime(15000));
  height = 1800; flushLayout();
  expect(top).toBe(1600);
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

it("lets a short scrollbar drag leave the live end and a final small movement resume following", () => {
  render(<Harness />); flushLayout();
  const transcript = screen.getByTestId("scroll");
  top = 780; fireEvent.scroll(transcript);
  expect(following.current).toBe(false);
  // Simulate a trackpad returning in increments below the movement tolerance.
  for (const position of [784, 788, 792, 796, 800]) {
    top = position;
    fireEvent.scroll(transcript);
  }
  expect(following.current).toBe(true);
});

it("keeps reading position until the reader actually reaches the bottom", () => {
  const onScrollAwayChange = vi.fn();
  render(<Harness onScrollAwayChange={onScrollAwayChange} />); flushLayout();
  const transcript = screen.getByTestId("scroll");
  top = 600; fireEvent.scroll(transcript);
  top = 735; fireEvent.scroll(transcript);
  expect(following.current).toBe(false);
  expect(onScrollAwayChange.mock.calls).toEqual([[true]]);
  height = 1100; flushLayout();
  expect(top).toBe(735);
  top = 899; fireEvent.scroll(transcript);
  expect(following.current).toBe(false);
  top = 900; fireEvent.scroll(transcript);
  expect(following.current).toBe(true);
  expect(onScrollAwayChange.mock.calls).toEqual([[true], [false]]);
});

it("pauses following on consecutive small upward scrollbar movements", () => {
  const onScrollAwayChange = vi.fn();
  render(<Harness onScrollAwayChange={onScrollAwayChange} />); flushLayout();
  const transcript = screen.getByTestId("scroll");
  top = 796; fireEvent.scroll(transcript);
  expect(following.current).toBe(false);
  top = 792; fireEvent.scroll(transcript);
  height = 1100; flushLayout();
  expect(top).toBe(792);
  expect(onScrollAwayChange.mock.calls).toEqual([[true]]);
});

it("clears the jump action when a resize removes all overflow without a scroll event", () => {
  const onScrollAwayChange = vi.fn();
  render(<Harness onScrollAwayChange={onScrollAwayChange} />); flushLayout();
  top = 400; fireEvent.scroll(screen.getByTestId("scroll"));
  height = 200; top = 0; flushLayout();
  expect(onScrollAwayChange.mock.calls).toEqual([[true], [false]]);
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
