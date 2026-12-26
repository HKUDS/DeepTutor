/**
 * Pure geometry for a `coco-figure`: math coordinates (y up) are fitted into a
 * fixed-width SVG view, labels are pushed away from the figure's centre, and
 * step visibility is resolved here so the component only draws.
 */

import { resolvePoints } from "./construct";
import type { FigurePoint, FigureShape, FigureSpec } from "./spec";

export const VIEW = { width: 640, maxHeight: 420, pad: 44 } as const;
export const NODE_R = 17;
const ANGLE_R = 24;
const RIGHT_SIZE = 13;

interface Vec {
  readonly x: number;
  readonly y: number;
}

export interface Label {
  readonly x: number;
  readonly y: number;
  readonly text: string;
  readonly anchor: "start" | "middle" | "end";
}

interface ItemBase {
  readonly id: string;
  readonly focus: boolean;
  /** First shown at the current step (fades in). */
  readonly fresh: boolean;
  readonly label?: Label;
}

export type FigureItem =
  | (ItemBase & { readonly type: "grid"; readonly lines: readonly (readonly [Vec, Vec])[] })
  | (ItemBase & { readonly type: "polygon"; readonly d: string; readonly shade: boolean })
  | (ItemBase & { readonly type: "circle"; readonly c: Vec; readonly r: number; readonly dashed: boolean })
  | (ItemBase & {
      readonly type: "segment";
      readonly a: Vec;
      readonly b: Vec;
      readonly dashed: boolean;
      readonly arrow: boolean;
      readonly ticks: string;
    })
  | (ItemBase & { readonly type: "angle"; readonly d: string })
  | (ItemBase & { readonly type: "point"; readonly p: Vec; readonly node?: string })
  | (ItemBase & { readonly type: "text"; readonly p: Vec; readonly text: string });

export interface FigureLayout {
  readonly width: number;
  readonly height: number;
  /** Draw order: grids, areas, circles, lines, angles, points, texts. */
  readonly items: readonly FigureItem[];
  readonly formulas: readonly string[];
}

const LAYER: Record<FigureItem["type"], number> = {
  grid: 0,
  polygon: 1,
  circle: 2,
  segment: 3,
  angle: 4,
  point: 5,
  text: 6,
};

const add = (a: Vec, b: Vec): Vec => ({ x: a.x + b.x, y: a.y + b.y });
const sub = (a: Vec, b: Vec): Vec => ({ x: a.x - b.x, y: a.y - b.y });
const scale = (a: Vec, k: number): Vec => ({ x: a.x * k, y: a.y * k });
const len = (a: Vec): number => Math.hypot(a.x, a.y);
const unit = (a: Vec, fallback: Vec = { x: 0.7071, y: -0.7071 }): Vec => {
  const l = len(a);
  return l < 1e-6 ? fallback : scale(a, 1 / l);
};
const fmt = (n: number): string => (Math.round(n * 10) / 10).toString();

function anchorFor(dir: Vec): Label["anchor"] {
  if (dir.x > 0.35) return "start";
  if (dir.x < -0.35) return "end";
  return "middle";
}

function labelAt(p: Vec, dir: Vec, distance: number, text: string | undefined): Label | undefined {
  if (!text) return undefined;
  const at = add(p, scale(dir, distance));
  return { x: at.x, y: at.y, text, anchor: anchorFor(dir) };
}

/** Bounding box of everything in math coordinates, so steps never rescale. */
function bounds(spec: FigureSpec, points: ReadonlyMap<string, FigurePoint>) {
  const xs: number[] = [];
  const ys: number[] = [];
  const take = (x: number, y: number) => {
    xs.push(x);
    ys.push(y);
  };
  for (const p of spec.points) take(p.x, p.y);
  for (const s of spec.shapes) {
    if (s.kind === "circle") {
      const c = points.get(s.center)!;
      take(c.x - s.r, c.y - s.r);
      take(c.x + s.r, c.y + s.r);
    } else if (s.kind === "grid") {
      take(s.x, s.y);
      take(s.x + s.w, s.y + s.h);
    } else if (s.kind === "text") {
      take(s.x, s.y);
    }
  }
  const minX = Math.min(...xs);
  const minY = Math.min(...ys);
  return { minX, minY, w: Math.max(Math.max(...xs) - minX, 1e-6), h: Math.max(Math.max(...ys) - minY, 1e-6) };
}

interface Visibility {
  readonly visible: (id: string) => boolean;
  readonly fresh: (id: string) => boolean;
  readonly focus: (id: string) => boolean;
  readonly formulas: string[];
}

/** `step` < 0 (or a spec without steps) shows the whole figure. */
function visibility(spec: FigureSpec, step: number): Visibility {
  if (spec.steps.length === 0 || step < 0) {
    return { visible: () => true, fresh: () => false, focus: () => false, formulas: [] };
  }
  const current = Math.min(step, spec.steps.length - 1);
  const later = new Set<string>();
  const shown = new Set<string>();
  spec.steps.forEach((s, i) => s.show.forEach((id) => (i <= current ? shown : later).add(id)));
  const now = spec.steps[current];
  return {
    visible: (id) => shown.has(id) || !later.has(id),
    fresh: (id) => current > 0 && now.show.includes(id),
    focus: (id) => now.focus.includes(id),
    formulas: spec.steps.slice(0, current + 1).flatMap((s) => (s.formula ? [s.formula] : [])),
  };
}

function ticksPath(a: Vec, b: Vec, count: number): string {
  if (count <= 0) return "";
  const dir = unit(sub(b, a));
  const normal = { x: -dir.y, y: dir.x };
  const mid = scale(add(a, b), 0.5);
  return Array.from({ length: count }, (_, i) => {
    const c = add(mid, scale(dir, (i - (count - 1) / 2) * 5));
    const p = add(c, scale(normal, 6));
    const q = add(c, scale(normal, -6));
    return `M ${fmt(p.x)} ${fmt(p.y)} L ${fmt(q.x)} ${fmt(q.y)}`;
  }).join(" ");
}

function anglePath(at: Vec, from: Vec, to: Vec, right: boolean): { d: string; bisector: Vec; r: number } {
  const u = unit(sub(from, at));
  const v = unit(sub(to, at));
  const shortest = Math.min(len(sub(from, at)), len(sub(to, at)));
  const r = Math.max(12, Math.min(ANGLE_R, shortest * 0.4));
  const bisector = unit(add(u, v), { x: -u.y, y: u.x });
  if (right) {
    const s = Math.min(RIGHT_SIZE, r);
    const p = add(at, scale(u, s));
    const q = add(p, scale(v, s));
    const w = add(at, scale(v, s));
    return { d: `M ${fmt(p.x)} ${fmt(p.y)} L ${fmt(q.x)} ${fmt(q.y)} L ${fmt(w.x)} ${fmt(w.y)}`, bisector, r: s * 1.4 };
  }
  const p = add(at, scale(u, r));
  const q = add(at, scale(v, r));
  const sweep = u.x * v.y - u.y * v.x > 0 ? 1 : 0;
  return { d: `M ${fmt(p.x)} ${fmt(p.y)} A ${fmt(r)} ${fmt(r)} 0 0 ${sweep} ${fmt(q.x)} ${fmt(q.y)}`, bisector, r };
}

/**
 * Unnamed points used only as circle centres: drawing them as dots would read
 * as extra crossing points (e.g. the five rings' centres).
 */
function centreOnlyPoints(spec: FigureSpec): Set<string> {
  const centres = new Set<string>();
  const used = new Set<string>();
  for (const s of spec.shapes) {
    if (s.kind === "circle") centres.add(s.center);
    else if (s.kind === "segment") [s.from, s.to].forEach((id) => used.add(id));
    else if (s.kind === "polygon") s.points.forEach((id) => used.add(id));
    else if (s.kind === "angle") [s.at, s.from, s.to].forEach((id) => used.add(id));
  }
  for (const step of spec.steps) step.focus.forEach((id) => used.add(id));
  const named = new Set(spec.points.filter((p) => p.label || p.node).map((p) => p.id));
  return new Set([...centres].filter((id) => !used.has(id) && !named.has(id)));
}

/** Lay out the figure as it looks at `step` (0-based). */
export function layoutFigure(input: FigureSpec, step: number): FigureLayout {
  const spec: FigureSpec = { ...input, points: resolvePoints(input) };
  const byId = new Map(spec.points.map((p) => [p.id, p]));
  const box = bounds(spec, byId);
  const inner = VIEW.width - 2 * VIEW.pad;
  const k = Math.min(inner / box.w, (VIEW.maxHeight - 2 * VIEW.pad) / box.h);
  const height = Math.round(box.h * k + 2 * VIEW.pad);
  const offsetX = VIEW.pad + (inner - box.w * k) / 2;
  const toScreen = (x: number, y: number): Vec => ({
    x: offsetX + (x - box.minX) * k,
    y: VIEW.pad + (box.minY + box.h - y) * k,
  });
  const screen = new Map(spec.points.map((p) => [p.id, toScreen(p.x, p.y)]));
  const centre = toScreen(box.minX + box.w / 2, box.minY + box.h / 2);
  const outward = (p: Vec): Vec => unit(sub(p, centre));
  const at = (id: string): Vec => screen.get(id)!;
  const vis = visibility(spec, step);
  const base = (id: string) => ({ id, focus: vis.focus(id), fresh: vis.fresh(id) });

  const centresOnly = centreOnlyPoints(spec);
  const items: FigureItem[] = [];
  for (const point of spec.points) {
    if (!vis.visible(point.id) || centresOnly.has(point.id)) continue;
    const p = at(point.id);
    items.push({
      ...base(point.id),
      type: "point",
      p,
      node: point.node,
      label: labelAt(p, outward(p), point.node ? NODE_R + 12 : 14, point.label),
    });
  }
  for (const shape of spec.shapes) {
    if (!vis.visible(shape.id)) continue;
    items.push(shapeItem(shape, base(shape.id), { at, toScreen, outward, k, byId }));
  }
  const placed = spreadPointLabels(items, height).map((item) =>
    item.label ? { ...item, label: keepInside(item.label, height) } : item,
  );
  placed.sort((a, b) => LAYER[a.type] - LAYER[b.type]);
  return { width: VIEW.width, height, items: placed, formulas: vis.formulas };
}

interface Box {
  readonly x0: number;
  readonly y0: number;
  readonly x1: number;
  readonly y1: number;
}

const LABEL_H = 20;
const DIRECTIONS: readonly Vec[] = Array.from({ length: 8 }, (_, i) => ({
  x: Math.cos((i * Math.PI) / 4),
  y: Math.sin((i * Math.PI) / 4),
}));

function labelBox(label: Label): Box {
  // CJK glyphs are about a full em wide, digits and Latin about 0.6 em.
  const width = [...label.text].reduce((w, ch) => w + (ch.charCodeAt(0) > 0x2e80 ? 17 : 10), 4);
  const x0 = label.anchor === "start" ? label.x : label.anchor === "end" ? label.x - width : label.x - width / 2;
  return { x0, y0: label.y - LABEL_H / 2, x1: x0 + width, y1: label.y + LABEL_H / 2 };
}

function overlap(a: Box, b: Box): number {
  const w = Math.min(a.x1, b.x1) - Math.max(a.x0, b.x0);
  const h = Math.min(a.y1, b.y1) - Math.max(a.y0, b.y0);
  return w > 0 && h > 0 ? w * h : 0;
}

function outside(box: Box, height: number): number {
  return Math.max(0, -box.x0) + Math.max(0, box.x1 - VIEW.width) + Math.max(0, -box.y0) + Math.max(0, box.y1 - height);
}

const EDGE = 4;

/**
 * Slide a label back into the view: a long label beside a slanted line (e.g.
 * 「下坡 18千米 9千米/时」) would otherwise run off the left or right edge.
 */
export function keepInside(label: Label, height: number): Label {
  const box = labelBox(label);
  const dx =
    box.x0 < EDGE ? EDGE - box.x0 : box.x1 > VIEW.width - EDGE ? VIEW.width - EDGE - box.x1 : 0;
  const dy = box.y0 < 0 ? -box.y0 : box.y1 > height ? height - box.y1 : 0;
  return dx === 0 && dy === 0 ? label : { ...label, x: label.x + dx, y: label.y + dy };
}

/**
 * Point labels near each other (e.g. two crossings a few pixels apart) would
 * sit side by side and read as "1 3". Each label tries its preferred side
 * first, then the other seven, and takes the first that collides with no
 * other label or point.
 */
function spreadPointLabels(items: FigureItem[], height: number): FigureItem[] {
  const obstacles: { box: Box; owner: string }[] = [];
  for (const item of items) {
    if (item.type === "point") {
      const r = item.node ? NODE_R : 6;
      obstacles.push({ owner: item.id, box: { x0: item.p.x - r, y0: item.p.y - r, x1: item.p.x + r, y1: item.p.y + r } });
    } else if (item.label) {
      obstacles.push({ owner: "", box: labelBox(item.label) });
    }
  }
  return items.map((item) => {
    if (item.type !== "point" || !item.label) return item;
    const preferred = unit(sub(item.label, item.p));
    const distance = len(sub(item.label, item.p));
    const candidates = [...DIRECTIONS].sort(
      (u, v) => len(sub(u, preferred)) - len(sub(v, preferred)),
    );
    let best: { label: Label; cost: number } | undefined;
    for (const dir of [preferred, ...candidates]) {
      const label = labelAt(item.p, dir, distance, item.label.text)!;
      const box = labelBox(label);
      const cost =
        obstacles.reduce((sum, o) => sum + (o.owner === item.id ? 0 : overlap(box, o.box)), 0) +
        outside(box, height) * 50;
      if (!best || cost < best.cost) best = { label, cost };
      if (cost === 0) break;
    }
    obstacles.push({ owner: "", box: labelBox(best!.label) });
    return { ...item, label: best!.label };
  });
}

interface Ctx {
  readonly at: (id: string) => Vec;
  readonly toScreen: (x: number, y: number) => Vec;
  readonly outward: (p: Vec) => Vec;
  readonly k: number;
  readonly byId: ReadonlyMap<string, FigurePoint>;
}

function shapeItem(shape: FigureShape, base: { id: string; focus: boolean; fresh: boolean }, ctx: Ctx): FigureItem {
  switch (shape.kind) {
    case "segment": {
      let a = ctx.at(shape.from);
      let b = ctx.at(shape.to);
      const dir = unit(sub(b, a));
      // Lines stop at a number-array node's rim instead of crossing its text.
      if (ctx.byId.get(shape.from)?.node) a = add(a, scale(dir, NODE_R));
      if (ctx.byId.get(shape.to)?.node) b = sub(b, scale(dir, NODE_R));
      const mid = scale(add(a, b), 0.5);
      let normal = { x: -dir.y, y: dir.x };
      if (normal.x * ctx.outward(mid).x + normal.y * ctx.outward(mid).y < 0) normal = scale(normal, -1);
      return {
        ...base,
        type: "segment",
        a,
        b,
        dashed: !!shape.dashed,
        arrow: !!shape.arrow,
        ticks: ticksPath(a, b, shape.ticks ?? 0),
        label: labelAt(mid, normal, 14, shape.label),
      };
    }
    case "circle": {
      const c = ctx.at(shape.center);
      const r = shape.r * ctx.k;
      return { ...base, type: "circle", c, r, dashed: !!shape.dashed, label: labelAt(c, { x: 0, y: -1 }, r + 12, shape.label) };
    }
    case "polygon": {
      const pts = shape.points.map(ctx.at);
      const d = `M ${pts.map((p) => `${fmt(p.x)} ${fmt(p.y)}`).join(" L ")} Z`;
      const centroid = scale(pts.reduce(add, { x: 0, y: 0 }), 1 / pts.length);
      const label = shape.label ? { x: centroid.x, y: centroid.y, text: shape.label, anchor: "middle" as const } : undefined;
      return { ...base, type: "polygon", d, shade: !!shape.shade, label };
    }
    case "angle": {
      const vertex = ctx.at(shape.at);
      const { d, bisector, r } = anglePath(vertex, ctx.at(shape.from), ctx.at(shape.to), !!shape.right);
      return { ...base, type: "angle", d, label: labelAt(vertex, bisector, r + 14, shape.label) };
    }
    case "text":
      return { ...base, type: "text", p: ctx.toScreen(shape.x, shape.y), text: shape.text };
    case "grid": {
      const lines: (readonly [Vec, Vec])[] = [];
      for (let i = 0; i <= shape.w; i++) {
        lines.push([ctx.toScreen(shape.x + i, shape.y), ctx.toScreen(shape.x + i, shape.y + shape.h)]);
      }
      for (let j = 0; j <= shape.h; j++) {
        lines.push([ctx.toScreen(shape.x, shape.y + j), ctx.toScreen(shape.x + shape.w, shape.y + j)]);
      }
      return { ...base, type: "grid", lines };
    }
  }
}
