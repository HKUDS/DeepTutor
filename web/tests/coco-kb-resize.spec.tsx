import { fireEvent, render, renderHook, act } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import {
  DEFAULT_WIDTH,
  MAX_WIDTH,
  MIN_WIDTH,
  ResizeHandle,
  clampWidth,
  useFileListWidth,
} from "@/components/coco/knowledge/ResizeHandle";

describe("knowledge file list width", () => {
  it("clamps to the allowed range", () => {
    expect(clampWidth(10)).toBe(MIN_WIDTH);
    expect(clampWidth(5000)).toBe(MAX_WIDTH);
    expect(clampWidth(Number.NaN)).toBe(DEFAULT_WIDTH);
    expect(clampWidth(333.4)).toBe(333);
  });

  it("remembers the chosen width", () => {
    const first = renderHook(() => useFileListWidth());
    act(() => first.result.current[1](400));
    expect(first.result.current[0]).toBe(400);
    const again = renderHook(() => useFileListWidth());
    expect(again.result.current[0]).toBe(400);
  });

  it("drags by the pointer distance and resets on double-click", () => {
    const widths: number[] = [];
    const { getByTestId } = render(<ResizeHandle width={220} onResize={(w) => widths.push(w)} />);
    const handle = getByTestId("coco-kb-resize");
    fireEvent.pointerDown(handle, { clientX: 100 });
    fireEvent.pointerMove(window, { clientX: 180 });
    fireEvent.pointerUp(window);
    fireEvent.pointerMove(window, { clientX: 400 });
    fireEvent.doubleClick(handle);
    expect(widths).toEqual([300, DEFAULT_WIDTH]);
  });
});
