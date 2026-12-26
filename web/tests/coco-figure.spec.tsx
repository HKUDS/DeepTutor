import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import CocoFigureCard from "@/components/coco/figure/CocoFigureCard";
import { resolvePoints } from "@/components/coco/figure/construct";
import { layoutFigure, NODE_R, VIEW } from "@/components/coco/figure/layout";
import { parseFigureSpec, type FigureSpec } from "@/components/coco/figure/spec";

// Invented example: an isosceles triangle, revealed in three steps.
const TRIANGLE = {
  title: "等腰三角形",
  points: [
    { id: "A", x: 0, y: 4, label: "A" },
    { id: "B", x: -3, y: 0, label: "B" },
    { id: "C", x: 3, y: 0, label: "C" },
  ],
  shapes: [
    { kind: "segment", id: "AB", from: "A", to: "B", ticks: 1 },
    { kind: "segment", id: "AC", from: "A", to: "C", ticks: 1 },
    { kind: "segment", id: "BC", from: "B", to: "C", label: "6" },
    { kind: "angle", id: "angB", at: "B", from: "C", to: "A", label: "?" },
  ],
  steps: [
    { say: "AB 和 AC 一样长。", focus: ["AB", "AC"] },
    { say: "看 ∠B。", show: ["angB"], focus: ["angB"], formula: "∠B ＝ ∠C" },
  ],
};

// Invented example: a small number array with circled nodes.
const ARRAY = {
  points: [
    { id: "a", x: 0, y: 2, node: "5" },
    { id: "b", x: -2, y: 0, node: "?" },
    { id: "c", x: 2, y: 0, node: "3" },
  ],
  shapes: [
    { kind: "segment", id: "ab", from: "a", to: "b" },
    { kind: "segment", id: "ac", from: "a", to: "c" },
  ],
};

function spec(data: unknown): FigureSpec {
  const parsed = parseFigureSpec(JSON.stringify(data));
  if (!parsed.ok) throw new Error(parsed.error);
  return parsed.spec;
}

describe("parseFigureSpec", () => {
  it("accepts a figure without steps", () => {
    expect(spec(ARRAY).steps).toEqual([]);
  });

  it("names the bad reference", () => {
    const bad = { ...TRIANGLE, shapes: [{ kind: "segment", id: "s", from: "A", to: "Z" }] };
    const parsed = parseFigureSpec(JSON.stringify(bad));
    expect(parsed.ok).toBe(false);
    expect(!parsed.ok && parsed.error).toContain("「Z」");
  });

  it("rejects unknown shapes and duplicate ids", () => {
    const unknown = parseFigureSpec(JSON.stringify({ ...ARRAY, shapes: [{ kind: "star", id: "s" }] }));
    expect(unknown.ok).toBe(false);
    const dup = parseFigureSpec(JSON.stringify({ ...ARRAY, shapes: [{ kind: "segment", id: "a", from: "a", to: "b" }] }));
    expect(!dup.ok && dup.error).toContain("重复");
  });

  it("treats half-streamed JSON as incomplete", () => {
    const parsed = parseFigureSpec('{"points": [');
    expect(parsed.ok === false && parsed.incomplete).toBe(true);
  });

  it("caps grid size and accepts numeric node text", () => {
    expect(parseFigureSpec(JSON.stringify({ shapes: [{ kind: "grid", id: "g", w: 99, h: 2 }] })).ok).toBe(false);
    expect(spec({ points: [{ id: "n", x: 0, y: 0, node: 7 }] }).points[0].node).toBe("7");
  });
});

describe("layoutFigure", () => {
  it("fits the figure in the view with y pointing up", () => {
    const layout = layoutFigure(spec(TRIANGLE), -1);
    const points = layout.items.filter((i) => i.type === "point");
    for (const item of points) {
      if (item.type !== "point") continue;
      expect(item.p.x).toBeGreaterThanOrEqual(VIEW.pad - 0.01);
      expect(item.p.x).toBeLessThanOrEqual(VIEW.width - VIEW.pad + 0.01);
    }
    const a = points.find((i) => i.id === "A");
    const b = points.find((i) => i.id === "B");
    expect(a?.type === "point" && b?.type === "point" && a.p.y < b.p.y).toBe(true);
    expect(layout.height).toBeLessThanOrEqual(VIEW.maxHeight);
  });

  it("keeps long labels on slanted lines whole and inside the view", () => {
    // Invented example: a route down a slope, along a flat, and up again.
    const route = spec({
      points: [
        { id: "A", x: 0, y: 4, label: "A" },
        { id: "B", x: 4, y: 0, label: "B" },
        { id: "C", x: 8, y: 0, label: "C" },
        { id: "D", x: 11, y: 3, label: "D" },
      ],
      shapes: [
        { kind: "segment", id: "AB", from: "A", to: "B", label: "下坡 18千米 9千米/时" },
        { kind: "segment", id: "BC", from: "B", to: "C", label: "平路 10千米 5千米/时" },
        { kind: "segment", id: "CD", from: "C", to: "D", label: "上坡 12千米 3千米/时" },
      ],
    });
    const layout = layoutFigure(route, -1);
    for (const id of ["AB", "BC", "CD"]) {
      const label = layout.items.find((i) => i.id === id)?.label;
      expect(label?.text).not.toContain("…");
      const width = [...label!.text].reduce((w, ch) => w + (ch.charCodeAt(0) > 0x2e80 ? 17 : 10), 4);
      const x0 = label!.anchor === "start" ? label!.x : label!.anchor === "end" ? label!.x - width : label!.x - width / 2;
      expect(x0).toBeGreaterThanOrEqual(0);
      expect(x0 + width).toBeLessThanOrEqual(VIEW.width);
    }
  });

  it("hides shapes until their step, and highlights only the current focus", () => {
    const s = spec(TRIANGLE);
    const first = layoutFigure(s, 0);
    expect(first.items.some((i) => i.id === "angB")).toBe(false);
    expect(first.items.find((i) => i.id === "AB")?.focus).toBe(true);
    const second = layoutFigure(s, 1);
    expect(second.items.find((i) => i.id === "angB")).toMatchObject({ focus: true, fresh: true });
    expect(second.items.find((i) => i.id === "AB")?.focus).toBe(false);
    expect(second.formulas).toEqual(["∠B ＝ ∠C"]);
  });

  it("stops lines at a node's rim and puts labels outside the figure", () => {
    const layout = layoutFigure(spec(ARRAY), -1);
    const a = layout.items.find((i) => i.id === "a");
    const ab = layout.items.find((i) => i.id === "ab");
    if (a?.type !== "point" || ab?.type !== "segment") throw new Error("missing items");
    expect(Math.hypot(ab.a.x - a.p.x, ab.a.y - a.p.y)).toBeCloseTo(NODE_R);
    const bc = layoutFigure(spec(TRIANGLE), -1).items.find((i) => i.id === "BC");
    // BC is the bottom edge: its label sits below it.
    expect(bc?.type === "segment" && bc.label && bc.label.y > bc.a.y).toBe(true);
  });

  it("does not draw unnamed circle centres as dots", () => {
    const rings = spec({
      points: [
        { id: "o", x: 0, y: 0 },
        { id: "O", x: 4, y: 0, label: "O" },
        { id: "p", x: 2, y: 0 },
      ],
      shapes: [
        { kind: "circle", id: "c1", center: "o", r: 2 },
        { kind: "circle", id: "c2", center: "O", r: 2 },
      ],
    });
    const ids = layoutFigure(rings, -1).items.map((i) => i.id);
    expect(ids).not.toContain("o");
    expect(ids).toEqual(expect.arrayContaining(["O", "p", "c1", "c2"]));
  });

  it("snaps points to the exact crossing nearest their rough position", () => {
    const s = spec({
      points: [
        { id: "o1", x: 0, y: 0 },
        { id: "o2", x: 3, y: 0 },
        { id: "A", x: 0, y: 4 },
        { id: "B", x: 4, y: -4 },
        { id: "top", x: 1.4, y: 1.5, on: ["c1", "c2"] },
        { id: "low", x: 1.6, y: -1, on: ["c1", "c2"] },
        { id: "mid", x: 1, y: 1, on: ["AB", "c1"] },
        { id: "rim", x: 9, y: 0, on: ["c2"] },
      ],
      shapes: [
        { kind: "circle", id: "c1", center: "o1", r: 2 },
        { kind: "circle", id: "c2", center: "o2", r: 2 },
        { kind: "segment", id: "AB", from: "A", to: "B" },
      ],
    });
    const p = Object.fromEntries(resolvePoints(s).map((q) => [q.id, q]));
    expect(p.top.x).toBeCloseTo(1.5);
    expect(p.top.y).toBeCloseTo(Math.sqrt(4 - 2.25));
    expect(p.low.y).toBeCloseTo(-Math.sqrt(4 - 2.25));
    expect(Math.hypot(p.mid.x, p.mid.y)).toBeCloseTo(2);
    expect(p.mid.x + p.mid.y / 2).toBeCloseTo(2); // on line AB: y = 4 - 2x
    expect(p.rim).toMatchObject({ x: 5, y: 0 });
  });

  it("keeps a point's rough position when its shapes do not cross", () => {
    const s = spec({
      points: [
        { id: "o1", x: 0, y: 0 },
        { id: "o2", x: 10, y: 0 },
        { id: "p", x: 5, y: 1, on: ["c1", "c2"] },
      ],
      shapes: [
        { kind: "circle", id: "c1", center: "o1", r: 1 },
        { kind: "circle", id: "c2", center: "o2", r: 1 },
      ],
    });
    expect(resolvePoints(s)[2]).toMatchObject({ x: 5, y: 1 });
  });

  it("rejects `on` that names a non-curve or the point itself", () => {
    const self = parseFigureSpec(
      JSON.stringify({
        points: [
          { id: "a", x: 0, y: 0, on: ["s"] },
          { id: "b", x: 1, y: 0 },
        ],
        shapes: [{ kind: "segment", id: "s", from: "a", to: "b" }],
      }),
    );
    expect(!self.ok && self.error).toContain("自己");
    const text = parseFigureSpec(
      JSON.stringify({ points: [{ id: "a", x: 0, y: 0, on: ["t"] }], shapes: [{ kind: "text", id: "t", x: 0, y: 0, text: "x" }] }),
    );
    expect(text.ok).toBe(false);
  });

  it("moves labels of crowded points apart", () => {
    const s = spec({
      points: [
        { id: "a", x: 0, y: 0, label: "1" },
        { id: "b", x: 0.08, y: 0, label: "3" },
        { id: "far1", x: -5, y: -3 },
        { id: "far2", x: 5, y: 3 },
      ],
    });
    const labels = layoutFigure(s, -1).items.flatMap((i) => (i.type === "point" && i.label ? [i.label] : []));
    expect(labels).toHaveLength(2);
    const [l1, l3] = labels;
    const box = (l: (typeof labels)[number]) => {
      const x0 = l.anchor === "start" ? l.x : l.anchor === "end" ? l.x - 14 : l.x - 7;
      return { x0, x1: x0 + 14, y0: l.y - 10, y1: l.y + 10 };
    };
    const a = box(l1);
    const b = box(l3);
    const separate = a.x1 <= b.x0 || b.x1 <= a.x0 || a.y1 <= b.y0 || b.y1 <= a.y0;
    expect(separate).toBe(true);
  });

  it("draws equal-length ticks and right angles", () => {
    const right = spec({
      points: [
        { id: "O", x: 0, y: 0 },
        { id: "X", x: 3, y: 0 },
        { id: "Y", x: 0, y: 3 },
      ],
      shapes: [{ kind: "angle", id: "r", at: "O", from: "X", to: "Y", right: true }],
    });
    const angle = layoutFigure(right, -1).items.find((i) => i.id === "r");
    expect(angle?.type === "angle" && angle.d.includes("A")).toBe(false);
    const ab = layoutFigure(spec(TRIANGLE), -1).items.find((i) => i.id === "AB");
    expect(ab?.type === "segment" && ab.ticks.startsWith("M")).toBe(true);
  });
});

describe("CocoFigureCard", () => {
  it("steps through the figure", () => {
    render(<CocoFigureCard raw={JSON.stringify(TRIANGLE)} />);
    expect(screen.getByText("AB 和 AC 一样长。")).toBeTruthy();
    expect(document.querySelector('[data-testid="fig-angB"]')).toBeNull();
    fireEvent.click(screen.getByText("下一步"));
    expect(screen.getByText("看 ∠B。")).toBeTruthy();
    expect(document.querySelector('[data-testid="fig-angB"]')).not.toBeNull();
    expect(screen.getByText("∠B ＝ ∠C")).toBeTruthy();
  });

  it("shows a still figure without step buttons", () => {
    render(<CocoFigureCard raw={JSON.stringify(ARRAY)} />);
    expect(screen.getByText("?")).toBeTruthy();
    expect(screen.queryByText("下一步")).toBeNull();
  });

  it("explains a broken figure instead of crashing", () => {
    render(<CocoFigureCard raw='{"points": []}' />);
    expect(screen.getByText(/图暂时画不出来/)).toBeTruthy();
  });
});
