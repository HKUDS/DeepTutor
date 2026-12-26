/**
 * `coco-figure` fenced-block contract: geometry and number-array diagrams.
 * The tutor model names points (math coordinates, y up) and the shapes built
 * on them; the renderer owns scaling, label placement and style. Dependency-
 * free like `coco-bars`.
 */

export interface FigurePoint {
  readonly id: string;
  readonly x: number;
  readonly y: number;
  /** Name drawn beside the point, e.g. "A". */
  readonly label?: string;
  /** Number-array node: a circle with this text inside, e.g. "6" or "?". */
  readonly node?: string;
  /**
   * Circle / segment ids the point lies on. Two ids: the renderer moves the
   * point to their intersection nearest (x, y); one id: onto that shape.
   * The model then only needs rough coordinates.
   */
  readonly on?: readonly string[];
}

interface ShapeBase {
  readonly id: string;
  readonly label?: string;
}

export interface SegmentShape extends ShapeBase {
  readonly kind: "segment";
  readonly from: string;
  readonly to: string;
  readonly dashed?: boolean;
  readonly arrow?: boolean;
  /** Equal-length tick marks (1–3). */
  readonly ticks?: number;
}

export interface CircleShape extends ShapeBase {
  readonly kind: "circle";
  readonly center: string;
  readonly r: number;
  readonly dashed?: boolean;
}

export interface PolygonShape extends ShapeBase {
  readonly kind: "polygon";
  readonly points: readonly string[];
  /** Light fill, e.g. the area being asked about. */
  readonly shade?: boolean;
}

export interface AngleShape extends ShapeBase {
  readonly kind: "angle";
  readonly at: string;
  readonly from: string;
  readonly to: string;
  readonly right?: boolean;
}

export interface TextShape {
  readonly kind: "text";
  readonly id: string;
  readonly x: number;
  readonly y: number;
  readonly text: string;
}

export interface GridShape {
  readonly kind: "grid";
  readonly id: string;
  readonly x: number;
  readonly y: number;
  readonly w: number;
  readonly h: number;
}

export type FigureShape = SegmentShape | CircleShape | PolygonShape | AngleShape | TextShape | GridShape;

export interface FigureStep {
  readonly say: string;
  /** Ids first shown at this step; elements never listed are shown from the start. */
  readonly show: readonly string[];
  /** Ids highlighted at this step only. */
  readonly focus: readonly string[];
  readonly formula?: string;
}

export interface FigureSpec {
  readonly title?: string;
  readonly points: readonly FigurePoint[];
  readonly shapes: readonly FigureShape[];
  readonly steps: readonly FigureStep[];
}

export type ParseResult =
  | { readonly ok: true; readonly spec: FigureSpec }
  /** `incomplete`: not (yet) valid JSON — usually the reply is still streaming. */
  | { readonly ok: false; readonly error: string; readonly incomplete: boolean };

export const LIMITS = {
  points: 40,
  shapes: 60,
  steps: 10,
  idsPerStep: 30,
  polygonPoints: 12,
  text: 120,
  // Room for 「下坡 18千米 9千米/时」: distance and speed on one line.
  label: 20,
  magnitude: 10_000,
  gridCells: 30,
  rawChars: 50_000,
} as const;

class SpecError extends Error {}

type Obj = Record<string, unknown>;

function fail(path: string, message: string): never {
  throw new SpecError(`${path}: ${message}`);
}

function asObject(value: unknown, path: string): Obj {
  if (typeof value !== "object" || value === null || Array.isArray(value)) fail(path, "应为对象");
  return value as Obj;
}

/** Arrays over `max` are cut rather than rejected (models overshoot limits). */
function asArray(value: unknown, path: string, max: number, min = 0): unknown[] {
  if (value === undefined && min === 0) return [];
  if (!Array.isArray(value)) fail(path, "应为数组");
  if (value.length < min) fail(path, `至少需要 ${min} 项`);
  return value.slice(0, max);
}

function asCoord(value: unknown, path: string): number {
  if (typeof value !== "number" || !Number.isFinite(value)) fail(path, "应为数字");
  if (Math.abs(value) > LIMITS.magnitude) fail(path, "数值过大");
  return value;
}

function asPositive(value: unknown, path: string): number {
  const n = asCoord(value, path);
  if (n <= 0) fail(path, "应大于 0");
  return n;
}

function asText(value: unknown, path: string, max: number = LIMITS.text): string {
  if (typeof value === "number" && Number.isFinite(value)) return String(value);
  if (typeof value !== "string" || !value.trim()) fail(path, "应为非空文字");
  const text = value.trim();
  return text.length > max ? `${text.slice(0, max - 1)}…` : text;
}

function optText(value: unknown, path: string, max: number = LIMITS.text): string | undefined {
  if (value === undefined || value === null) return undefined;
  if (typeof value === "string" && !value.trim()) return undefined;
  return asText(value, path, max);
}

function optFlag(value: unknown): boolean | undefined {
  return value === true ? true : undefined;
}

function pointRef(value: unknown, path: string, points: ReadonlySet<string>): string {
  const id = asText(value, path);
  if (!points.has(id)) fail(path, `没有 id 为「${id}」的点`);
  return id;
}

function parsePoint(value: unknown, i: number): FigurePoint {
  const path = `points[${i}]`;
  const o = asObject(value, path);
  return {
    id: asText(o.id, `${path}.id`),
    x: asCoord(o.x, `${path}.x`),
    y: asCoord(o.y, `${path}.y`),
    label: optText(o.label, `${path}.label`, LIMITS.label),
    node: optText(o.node, `${path}.node`, 4),
    on:
      o.on === undefined || o.on === null
        ? undefined
        : asArray(o.on, `${path}.on`, 2, 1).map((v, j) => asText(v, `${path}.on[${j}]`)),
  };
}

/** `on` may only name circles or segments that do not depend on the point itself. */
function checkOn(points: readonly FigurePoint[], shapes: readonly FigureShape[]): void {
  const byId = new Map(shapes.map((s) => [s.id, s]));
  points.forEach((point, i) => {
    point.on?.forEach((id, j) => {
      const path = `points[${i}].on[${j}]`;
      const shape = byId.get(id);
      if (!shape || (shape.kind !== "circle" && shape.kind !== "segment")) {
        fail(path, `「${id}」应为圆（circle）或线段（segment）的 id`);
      }
      const uses = shape.kind === "circle" ? [shape.center] : [shape.from, shape.to];
      if (uses.includes(point.id)) fail(path, `「${id}」用到了这个点自己`);
    });
  });
}

function parseShape(value: unknown, i: number, points: ReadonlySet<string>): FigureShape {
  const path = `shapes[${i}]`;
  const o = asObject(value, path);
  const id = asText(o.id, `${path}.id`);
  const label = optText(o.label, `${path}.label`, LIMITS.label);
  const ref = (key: string) => pointRef(o[key], `${path}.${key}`, points);
  switch (o.kind) {
    case "segment": {
      const ticks = o.ticks === undefined ? undefined : Math.round(asPositive(o.ticks, `${path}.ticks`));
      return {
        kind: "segment",
        id,
        label,
        from: ref("from"),
        to: ref("to"),
        dashed: optFlag(o.dashed),
        arrow: optFlag(o.arrow),
        ticks: ticks === undefined ? undefined : Math.min(ticks, 3),
      };
    }
    case "circle":
      return { kind: "circle", id, label, center: ref("center"), r: asPositive(o.r, `${path}.r`), dashed: optFlag(o.dashed) };
    case "polygon":
      return {
        kind: "polygon",
        id,
        label,
        points: asArray(o.points, `${path}.points`, LIMITS.polygonPoints, 3).map((p, j) =>
          pointRef(p, `${path}.points[${j}]`, points),
        ),
        shade: optFlag(o.shade),
      };
    case "angle":
      return { kind: "angle", id, label, at: ref("at"), from: ref("from"), to: ref("to"), right: optFlag(o.right) };
    case "text":
      return { kind: "text", id, x: asCoord(o.x, `${path}.x`), y: asCoord(o.y, `${path}.y`), text: asText(o.text, `${path}.text`, 30) };
    case "grid": {
      const cells = (key: "w" | "h") => {
        const n = Math.round(asPositive(o[key], `${path}.${key}`));
        if (n > LIMITS.gridCells) fail(`${path}.${key}`, `最多 ${LIMITS.gridCells} 格`);
        return n;
      };
      return { kind: "grid", id, x: asCoord(o.x ?? 0, `${path}.x`), y: asCoord(o.y ?? 0, `${path}.y`), w: cells("w"), h: cells("h") };
    }
    default:
      return fail(`${path}.kind`, "应为 segment、circle、polygon、angle、text 或 grid");
  }
}

function idRefs(value: unknown, path: string, ids: ReadonlySet<string>): string[] {
  return asArray(value, path, LIMITS.idsPerStep).map((v, j) => {
    const id = asText(v, `${path}[${j}]`);
    if (!ids.has(id)) fail(`${path}[${j}]`, `没有 id 为「${id}」的点或图形`);
    return id;
  });
}

function parseStep(value: unknown, i: number, ids: ReadonlySet<string>): FigureStep {
  const path = `steps[${i}]`;
  const o = asObject(value, path);
  return {
    say: asText(o.say, `${path}.say`),
    show: idRefs(o.show, `${path}.show`, ids),
    focus: idRefs(o.focus, `${path}.focus`, ids),
    formula: optText(o.formula, `${path}.formula`),
  };
}

function buildSpec(data: unknown): FigureSpec {
  const root = asObject(data, "根");
  const points = asArray(root.points, "points", LIMITS.points).map(parsePoint);
  const pointIds = new Set(points.map((p) => p.id));
  if (pointIds.size !== points.length) fail("points", "点的 id 不能重复");
  const shapes = asArray(root.shapes, "shapes", LIMITS.shapes).map((s, i) => parseShape(s, i, pointIds));
  if (points.length === 0 && shapes.length === 0) fail("根", "没有要画的点或图形");
  const ids = new Set<string>(pointIds);
  for (const shape of shapes) {
    if (ids.has(shape.id)) fail("shapes", `id「${shape.id}」重复`);
    ids.add(shape.id);
  }
  checkOn(points, shapes);
  return {
    title: optText(root.title, "title"),
    points,
    shapes,
    steps: asArray(root.steps, "steps", LIMITS.steps).map((s, i) => parseStep(s, i, ids)),
  };
}

/** Parse and validate the raw fence body. Never throws. */
export function parseFigureSpec(raw: string): ParseResult {
  if (raw.length > LIMITS.rawChars) return { ok: false, error: "数据过大", incomplete: false };
  let data: unknown;
  try {
    data = JSON.parse(raw);
  } catch {
    return { ok: false, error: "数据还不完整", incomplete: true };
  }
  try {
    return { ok: true, spec: buildSpec(data) };
  } catch (error: unknown) {
    if (error instanceof SpecError) return { ok: false, error: error.message, incomplete: false };
    throw error;
  }
}
