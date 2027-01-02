import { afterEach, describe, expect, it, vi } from "vitest";
import { pdfPageSelectionParts } from "@/lib/reading-selection";

const initialRects = Object.getOwnPropertyDescriptor(Range.prototype, "getClientRects");
afterEach(() => {
  if (initialRects) Object.defineProperty(Range.prototype, "getClientRects", initialRects);
  else Reflect.deleteProperty(Range.prototype, "getClientRects");
  window.getSelection()?.removeAllRanges();
  document.querySelectorAll("[data-pdf-selection-fixture]").forEach(root => root.remove());
});

function fixture() {
  const root = document.createElement("div");
  root.dataset.pdfSelectionFixture = "";
  document.body.append(root);
  const words = ["before ALPHA", "BRAVO", "CHARLIE after"];
  const nodes = words.map((word, index) => {
    const page = document.createElement("section");
    page.dataset.readerUnit = String(index + 1);
    const layer = document.createElement("div");
    layer.className = "textLayer";
    const span = document.createElement("span");
    const node = document.createTextNode(word);
    span.append(node);
    layer.append(span);
    page.append(layer);
    root.append(page);
    return node;
  });
  const boxes = Array.from({ length: 3 }, (_, i) => new DOMRect(0, i * 416, 320, 400));
  // jsdom doesn't lay out text. Inject glyph boxes only; retain its genuine Selection/Range.
  Object.defineProperty(Range.prototype, "getClientRects", {
    configurable: true,
    value: function (this: Range) {
      const i = nodes.indexOf(this.startContainer as Text);
      return i < 0 || this.collapsed
        ? []
        : [new DOMRect(20 + 5 * this.startOffset, boxes[i].y + 30, 5 * (this.endOffset - this.startOffset), 12)];
    },
  });
  const selection = window.getSelection()!;
  function parts(from: number, start: number, to: number, end: number) {
    selection.setBaseAndExtent(nodes[from], start, nodes[to], end);
    return pdfPageSelectionParts(selection.getRangeAt(0), root, (page) => boxes[Number(page.dataset.readerUnit) - 1]);
  }
  return { parts, root, selection, nodes };
}

describe("PDF page-local selection", () => {
  it.each([false, true])("pairs each page with only its quote and rectangles (reverse: %s)", (reverse) => {
    const { parts, root } = fixture();
    const result = reverse ? parts(2, 7, 0, 7) : parts(0, 7, 2, 7);
    expect(result.map(p => [p.locator, p.quote])).toEqual([[1, "ALPHA"], [2, "BRAVO"], [3, "CHARLIE"]]);
    expect(result.map(p => p.rects.length)).toEqual([1, 1, 1]);
    expect(result[1].rects[0][1]).toBeCloseTo(30 / 400);
    root.remove();
  });
  it("does not assign an empty page-endpoint to the selection", () => {
    const { parts, root } = fixture();
    expect(parts(0, 7, 1, 0).map(p => [p.locator, p.quote])).toEqual([[1, "ALPHA"]]);
    expect(parts(0, 12, 1, 5).map(p => [p.locator, p.quote])).toEqual([[2, "BRAVO"]]);
    root.remove();
  });
  it("preserves selected text but refuses to fabricate geometry for an unmeasurable page", () => {
    const { parts, root } = fixture();
    const mock = vi.spyOn(Range.prototype, "getClientRects").mockReturnValue([] as unknown as DOMRectList);
    expect(parts(0, 7, 1, 5).map(p => [p.locator, p.quote, p.rects])).toEqual([[1, "ALPHA", []], [2, "BRAVO", []]]);
    mock.mockRestore();
    root.remove();
  });
});
