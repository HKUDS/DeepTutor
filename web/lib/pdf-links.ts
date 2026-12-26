/**
 * Embedded hyperlink extraction and destination resolution for the PDF reader.
 *
 * Kept free of `pdfjs-dist` imports (mirroring `pdf-page-geometry.ts`) so the
 * Node test runner compiles and verifies this module directly without bundling
 * pdf.js.
 */

import type { NormalisedBox } from "./pdf-page-geometry";

export type PdfLinkNamedAction =
  | "FirstPage"
  | "LastPage"
  | "PrevPage"
  | "NextPage";

export interface PdfViewportLike {
  width: number;
  height: number;
  transform?: number[];
  convertToViewportRectangle?: (rect: number[]) => number[];
}

export interface PdfRawLinkAnnotation {
  id?: string;
  subtype?: string;
  rect?: number[];
  quadPoints?: ArrayLike<number> | null;
  url?: string | null;
  unsafeUrl?: string | null;
  dest?: string | unknown[] | null;
  action?: string | null;
}

export interface PdfPageLinksSource {
  getViewport(parameters: { scale: number }): PdfViewportLike;
  getAnnotations?(parameters?: { intent?: string }): Promise<unknown[]>;
}

export interface PdfDestinationDocument {
  numPages: number;
  getDestination?(id: string): Promise<unknown[] | null>;
  getPageIndex?(ref: unknown): Promise<number>;
}

export interface PdfExternalLink {
  kind: "external";
  id: string;
  url: string;
  boxes: NormalisedBox[];
}

export interface PdfInternalLink {
  kind: "internal";
  id: string;
  dest?: string | unknown[];
  action?: PdfLinkNamedAction;
  boxes: NormalisedBox[];
}

export type PdfPageLink = PdfExternalLink | PdfInternalLink;

const SAFE_EXTERNAL_PROTOCOLS = new Set(["http:", "https:", "mailto:"]);
const SUPPORTED_NAMED_ACTIONS = new Set<PdfLinkNamedAction>([
  "FirstPage",
  "LastPage",
  "PrevPage",
  "NextPage",
]);

function clamp01(value: number): number {
  if (!Number.isFinite(value)) return 0;
  return Math.min(1, Math.max(0, value));
}

/**
 * Validate and normalize an external URL embedded in a PDF link annotation.
 *
 * PDFs are untrusted user files: only `http:`, `https:`, and `mailto:` are
 * allowed, rejecting `javascript:`, `file:`, `data:`, and malformed strings.
 */
export function safeExternalPdfUrl(raw: unknown): string | null {
  if (typeof raw !== "string") return null;
  const trimmed = raw.trim();
  if (!trimmed) return null;
  try {
    const parsed = new URL(trimmed);
    if (!SAFE_EXTERNAL_PROTOCOLS.has(parsed.protocol)) return null;
    return parsed.href;
  } catch {
    return null;
  }
}

function applyTransform(
  transform: number[],
  x: number,
  y: number,
): [number, number] {
  const [a, b, c, d, e, f] = transform;
  return [a * x + c * y + e, b * x + d * y + f];
}

/**
 * Convert a PDF user-space rectangle `[x1, y1, x2, y2]` into a page-normalised
 * `[0..1]` box using the page viewport.
 */
export function pdfRectToNormalisedBox(
  rect: readonly number[],
  viewport: PdfViewportLike,
): NormalisedBox | null {
  if (rect.length < 4 || viewport.width <= 0 || viewport.height <= 0) {
    return null;
  }
  const [rx1, ry1, rx2, ry2] = rect;
  if (
    !Number.isFinite(rx1) ||
    !Number.isFinite(ry1) ||
    !Number.isFinite(rx2) ||
    !Number.isFinite(ry2)
  ) {
    return null;
  }

  let vx0: number;
  let vy0: number;
  let vx1: number;
  let vy1: number;

  if (typeof viewport.convertToViewportRectangle === "function") {
    const converted = viewport.convertToViewportRectangle([rx1, ry1, rx2, ry2]);
    vx0 = Math.min(converted[0], converted[2]);
    vx1 = Math.max(converted[0], converted[2]);
    vy0 = Math.min(converted[1], converted[3]);
    vy1 = Math.max(converted[1], converted[3]);
  } else if (Array.isArray(viewport.transform) && viewport.transform.length >= 6) {
    const corners = [
      applyTransform(viewport.transform, rx1, ry1),
      applyTransform(viewport.transform, rx2, ry1),
      applyTransform(viewport.transform, rx2, ry2),
      applyTransform(viewport.transform, rx1, ry2),
    ];
    const xs = corners.map(([x]) => x);
    const ys = corners.map(([, y]) => y);
    vx0 = Math.min(...xs);
    vx1 = Math.max(...xs);
    vy0 = Math.min(...ys);
    vy1 = Math.max(...ys);
  } else {
    // Fallback for lightweight test viewports that omit `transform`: standard
    // PDF origin sits at bottom-left, viewport origin sits at top-left.
    vx0 = Math.min(rx1, rx2);
    vx1 = Math.max(rx1, rx2);
    vy0 = viewport.height - Math.max(ry1, ry2);
    vy1 = viewport.height - Math.min(ry1, ry2);
  }

  const x0 = clamp01(vx0 / viewport.width);
  const y0 = clamp01(vy0 / viewport.height);
  const x1 = clamp01(vx1 / viewport.width);
  const y1 = clamp01(vy1 / viewport.height);
  if (x1 - x0 <= 0 || y1 - y0 <= 0) return null;
  return { x0, y0, x1, y1 };
}

function annotationBoxes(
  annotation: PdfRawLinkAnnotation,
  viewport: PdfViewportLike,
): NormalisedBox[] {
  const quadPoints = annotation.quadPoints;
  if (quadPoints && quadPoints.length >= 8 && quadPoints.length % 8 === 0) {
    const boxes: NormalisedBox[] = [];
    for (let offset = 0; offset < quadPoints.length; offset += 8) {
      const xs = [
        quadPoints[offset],
        quadPoints[offset + 2],
        quadPoints[offset + 4],
        quadPoints[offset + 6],
      ];
      const ys = [
        quadPoints[offset + 1],
        quadPoints[offset + 3],
        quadPoints[offset + 5],
        quadPoints[offset + 7],
      ];
      const box = pdfRectToNormalisedBox(
        [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)],
        viewport,
      );
      if (box) boxes.push(box);
    }
    if (boxes.length > 0) return boxes;
  }

  if (Array.isArray(annotation.rect)) {
    const box = pdfRectToNormalisedBox(annotation.rect, viewport);
    if (box) return [box];
  }
  return [];
}

function isNamedAction(value: unknown): value is PdfLinkNamedAction {
  return (
    typeof value === "string" &&
    SUPPORTED_NAMED_ACTIONS.has(value as PdfLinkNamedAction)
  );
}

/**
 * Filter raw PDF.js annotation objects down to actionable external and internal
 * hyperlinks positioned in page-normalised coordinates.
 */
export function normalizePdfLinkAnnotations(
  rawAnnotations: readonly unknown[],
  viewport: PdfViewportLike,
): PdfPageLink[] {
  const links: PdfPageLink[] = [];
  rawAnnotations.forEach((raw, index) => {
    if (!raw || typeof raw !== "object") return;
    const annotation = raw as PdfRawLinkAnnotation;
    if (annotation.subtype !== "Link") return;
    const boxes = annotationBoxes(annotation, viewport);
    if (boxes.length === 0) return;
    const id =
      typeof annotation.id === "string" && annotation.id.trim()
        ? annotation.id
        : `link-${index}`;

    const externalUrl = safeExternalPdfUrl(
      annotation.url ?? annotation.unsafeUrl,
    );
    if (externalUrl) {
      links.push({ kind: "external", id, url: externalUrl, boxes });
      return;
    }

    const hasDest =
      (typeof annotation.dest === "string" && annotation.dest.length > 0) ||
      (Array.isArray(annotation.dest) && annotation.dest.length > 0);
    if (hasDest) {
      links.push({
        kind: "internal",
        id,
        dest: annotation.dest as string | unknown[],
        boxes,
      });
      return;
    }

    if (isNamedAction(annotation.action)) {
      links.push({
        kind: "internal",
        id,
        action: annotation.action,
        boxes,
      });
    }
  });
  return links;
}

/** Read and normalise all display-intent hyperlinks on a single PDF page. */
export async function extractPdfPageLinks(
  page: PdfPageLinksSource,
): Promise<PdfPageLink[]> {
  if (typeof page.getAnnotations !== "function") return [];
  const raw = await page.getAnnotations({ intent: "display" });
  if (!Array.isArray(raw) || raw.length === 0) return [];
  return normalizePdfLinkAnnotations(raw, page.getViewport({ scale: 1 }));
}

/**
 * Resolve an internal PDF link to a 1-based page locator clamped to `[1, numPages]`.
 * Returns `null` when the destination cannot be resolved.
 */
export async function resolveInternalPdfLinkLocator(
  doc: PdfDestinationDocument,
  link: PdfInternalLink,
  currentLocator: number,
): Promise<number | null> {
  const totalPages = Math.max(0, Math.floor(doc.numPages || 0));
  if (totalPages === 0) return null;

  if (link.action) {
    switch (link.action) {
      case "FirstPage":
        return 1;
      case "LastPage":
        return totalPages;
      case "PrevPage":
        return Math.max(1, currentLocator - 1);
      case "NextPage":
        return Math.min(totalPages, currentLocator + 1);
    }
  }

  let explicitDest: unknown[] | null = null;
  if (typeof link.dest === "string") {
    if (typeof doc.getDestination !== "function") return null;
    try {
      explicitDest = await doc.getDestination(link.dest);
    } catch {
      return null;
    }
  } else if (Array.isArray(link.dest)) {
    explicitDest = link.dest;
  }
  if (!Array.isArray(explicitDest) || explicitDest.length === 0) return null;

  const pageRef = explicitDest[0];
  let pageIndex: number | null = null;
  if (typeof pageRef === "number" && Number.isInteger(pageRef)) {
    pageIndex = pageRef;
  } else if (pageRef && typeof doc.getPageIndex === "function") {
    try {
      pageIndex = await doc.getPageIndex(pageRef);
    } catch {
      return null;
    }
  }
  if (pageIndex === null || !Number.isInteger(pageIndex)) return null;
  const locator = pageIndex + 1;
  if (locator < 1 || locator > totalPages) return null;
  return locator;
}
