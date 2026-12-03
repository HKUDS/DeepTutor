/**
 * Constructed points: a point with `on` is moved onto its circle / segment, or
 * to the intersection of two of them nearest its rough coordinates. Exact
 * crossings come from here, not from the model's arithmetic.
 */

import type { FigurePoint, FigureShape, FigureSpec } from "./spec";

interface Vec {
  readonly x: number;
  readonly y: number;
}

type Curve =
  | { readonly kind: "circle"; readonly c: Vec; readonly r: number }
  | { readonly kind: "line"; readonly a: Vec; readonly b: Vec };

const EPS = 1e-9;

function circleCircle(p: Curve & { kind: "circle" }, q: Curve & { kind: "circle" }): Vec[] {
  const dx = q.c.x - p.c.x;
  const dy = q.c.y - p.c.y;
  const d = Math.hypot(dx, dy);
  if (d < EPS || d > p.r + q.r + EPS || d < Math.abs(p.r - q.r) - EPS) return [];
  const a = (p.r * p.r - q.r * q.r + d * d) / (2 * d);
  const h = Math.sqrt(Math.max(p.r * p.r - a * a, 0));
  const mx = p.c.x + (a * dx) / d;
  const my = p.c.y + (a * dy) / d;
  return [
    { x: mx + (h * dy) / d, y: my - (h * dx) / d },
    { x: mx - (h * dy) / d, y: my + (h * dx) / d },
  ];
}

function lineLine(p: Curve & { kind: "line" }, q: Curve & { kind: "line" }): Vec[] {
  const r = { x: p.b.x - p.a.x, y: p.b.y - p.a.y };
  const s = { x: q.b.x - q.a.x, y: q.b.y - q.a.y };
  const cross = r.x * s.y - r.y * s.x;
  if (Math.abs(cross) < EPS) return [];
  const t = ((q.a.x - p.a.x) * s.y - (q.a.y - p.a.y) * s.x) / cross;
  return [{ x: p.a.x + t * r.x, y: p.a.y + t * r.y }];
}

function lineCircle(l: Curve & { kind: "line" }, c: Curve & { kind: "circle" }): Vec[] {
  const d = { x: l.b.x - l.a.x, y: l.b.y - l.a.y };
  const f = { x: l.a.x - c.c.x, y: l.a.y - c.c.y };
  const A = d.x * d.x + d.y * d.y;
  if (A < EPS) return [];
  const B = 2 * (f.x * d.x + f.y * d.y);
  const C = f.x * f.x + f.y * f.y - c.r * c.r;
  const disc = B * B - 4 * A * C;
  if (disc < -EPS) return [];
  const root = Math.sqrt(Math.max(disc, 0));
  return [(-B - root) / (2 * A), (-B + root) / (2 * A)].map((t) => ({ x: l.a.x + t * d.x, y: l.a.y + t * d.y }));
}

function intersections(p: Curve, q: Curve): Vec[] {
  if (p.kind === "circle" && q.kind === "circle") return circleCircle(p, q);
  if (p.kind === "line" && q.kind === "line") return lineLine(p, q);
  return p.kind === "line" ? lineCircle(p, q as Curve & { kind: "circle" }) : lineCircle(q as Curve & { kind: "line" }, p);
}

function project(p: Vec, curve: Curve): Vec {
  if (curve.kind === "circle") {
    const dx = p.x - curve.c.x;
    const dy = p.y - curve.c.y;
    const d = Math.hypot(dx, dy);
    return d < EPS ? { x: curve.c.x + curve.r, y: curve.c.y } : { x: curve.c.x + (dx / d) * curve.r, y: curve.c.y + (dy / d) * curve.r };
  }
  const d = { x: curve.b.x - curve.a.x, y: curve.b.y - curve.a.y };
  const len2 = d.x * d.x + d.y * d.y;
  if (len2 < EPS) return curve.a;
  const t = ((p.x - curve.a.x) * d.x + (p.y - curve.a.y) * d.y) / len2;
  return { x: curve.a.x + t * d.x, y: curve.a.y + t * d.y };
}

/** Points with `on` resolved, in order: later points see earlier results. */
export function resolvePoints(spec: FigureSpec): FigurePoint[] {
  const shapes = new Map<string, FigureShape>(spec.shapes.map((s) => [s.id, s]));
  const at = new Map<string, Vec>(spec.points.map((p) => [p.id, { x: p.x, y: p.y }]));
  const curve = (id: string): Curve | undefined => {
    const s = shapes.get(id);
    if (s?.kind === "circle") return { kind: "circle", c: at.get(s.center)!, r: s.r };
    if (s?.kind === "segment") return { kind: "line", a: at.get(s.from)!, b: at.get(s.to)! };
    return undefined;
  };
  return spec.points.map((point) => {
    const curves = (point.on ?? []).map(curve).filter((c): c is Curve => c !== undefined);
    const rough = { x: point.x, y: point.y };
    let best: Vec | undefined;
    if (curves.length === 1) best = project(rough, curves[0]);
    if (curves.length === 2) {
      const dist = (v: Vec) => Math.hypot(v.x - rough.x, v.y - rough.y);
      best = intersections(curves[0], curves[1]).sort((u, v) => dist(u) - dist(v))[0];
    }
    if (!best) return point;
    at.set(point.id, best);
    return { ...point, x: best.x, y: best.y };
  });
}
