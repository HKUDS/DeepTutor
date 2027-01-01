import assert from "node:assert/strict";
import test from "node:test";

import {
  extractPdfPageLinks,
  normalizePdfLinkAnnotations,
  pdfRectToNormalisedBox,
  resolveInternalPdfLinkLocator,
  safeExternalPdfUrl,
} from "../lib/pdf-links";

test("safeExternalPdfUrl allows only http, https, and mailto", () => {
  assert.equal(
    safeExternalPdfUrl("https://github.com/HKUDS/DeepTutor"),
    "https://github.com/HKUDS/DeepTutor",
  );
  assert.equal(
    safeExternalPdfUrl("  http://example.com/path?a=1  "),
    "http://example.com/path?a=1",
  );
  assert.equal(
    safeExternalPdfUrl("mailto:test@example.com"),
    "mailto:test@example.com",
  );
  assert.equal(safeExternalPdfUrl("javascript:alert(1)"), null);
  assert.equal(safeExternalPdfUrl("file:///etc/passwd"), null);
  assert.equal(safeExternalPdfUrl("data:text/html,<h1>x</h1>"), null);
  assert.equal(safeExternalPdfUrl("not a url"), null);
  assert.equal(safeExternalPdfUrl(""), null);
  assert.equal(safeExternalPdfUrl(null), null);
});

test("pdfRectToNormalisedBox converts PDF space via transform and handles rotation", () => {
  const unrotated = {
    width: 600,
    height: 800,
    transform: [1, 0, 0, -1, 0, 800],
  };
  const box = pdfRectToNormalisedBox([60, 600, 300, 640], unrotated);
  assert.deepEqual(box, {
    x0: 0.1,
    y0: 0.2,
    x1: 0.5,
    y1: 0.25,
  });

  // 90-degree clockwise rotated page (width=800, height=600).
  const rotated = {
    width: 800,
    height: 600,
    transform: [0, 1, 1, 0, 0, 0],
  };
  const rotatedBox = pdfRectToNormalisedBox([60, 80, 120, 400], rotated);
  assert.deepEqual(rotatedBox, {
    x0: 0.1,
    y0: 0.1,
    x1: 0.5,
    y1: 0.2,
  });

  assert.equal(pdfRectToNormalisedBox([10, 10, 10, 50], unrotated), null);
});

test("normalizePdfLinkAnnotations filters unsafe schemes, non-links, and splits quadPoints", () => {
  const viewport = {
    width: 600,
    height: 800,
    transform: [1, 0, 0, -1, 0, 800],
  };
  const links = normalizePdfLinkAnnotations(
    [
      {
        id: "highlight-1",
        subtype: "Highlight",
        rect: [60, 600, 300, 640],
        url: "https://example.com",
      },
      {
        id: "evil-link",
        subtype: "Link",
        rect: [60, 600, 300, 640],
        unsafeUrl: "javascript:alert(1)",
      },
      {
        id: "multiline-ext",
        subtype: "Link",
        rect: [0, 0, 600, 800],
        quadPoints: [
          60, 640, 300, 640, 60, 600, 300, 600,
          60, 560, 180, 560, 60, 520, 180, 520,
        ],
        url: "https://example.com/docs",
      },
      {
        id: "toc-entry",
        subtype: "Link",
        rect: [60, 400, 300, 440],
        dest: "section-3",
      },
      {
        id: "next-action",
        subtype: "Link",
        rect: [60, 300, 300, 340],
        action: "NextPage",
      },
    ],
    viewport,
  );

  assert.equal(links.length, 3);
  assert.equal(links[0].kind, "external");
  if (links[0].kind === "external") {
    assert.equal(links[0].url, "https://example.com/docs");
    assert.equal(links[0].boxes.length, 2);
    assert.deepEqual(links[0].boxes[0], {
      x0: 0.1,
      y0: 0.2,
      x1: 0.5,
      y1: 0.25,
    });
    assert.deepEqual(links[0].boxes[1], {
      x0: 0.1,
      y0: 0.3,
      x1: 0.3,
      y1: 0.35,
    });
  }

  assert.equal(links[1].kind, "internal");
  if (links[1].kind === "internal") {
    assert.equal(links[1].dest, "section-3");
  }

  assert.equal(links[2].kind, "internal");
  if (links[2].kind === "internal") {
    assert.equal(links[2].action, "NextPage");
  }
});

test("extractPdfPageLinks degrades cleanly when getAnnotations is absent", async () => {
  const result = await extractPdfPageLinks({
    getViewport: () => ({ width: 600, height: 800 }),
  });
  assert.deepEqual(result, []);
});

test("resolveInternalPdfLinkLocator resolves named destinations, explicit refs, and actions", async () => {
  const pageRef3 = { num: 30, gen: 0 };
  const pageRef5 = { num: 50, gen: 0 };
  const doc = {
    numPages: 6,
    getDestination: async (name: string) =>
      name === "chapter-5" ? [pageRef5, { name: "XYZ" }, 0, 700, null] : null,
    getPageIndex: async (ref: unknown) => {
      if (ref === pageRef3) return 2;
      if (ref === pageRef5) return 4;
      throw new Error("unknown ref");
    },
  };

  const box = { x0: 0.1, y0: 0.1, x1: 0.5, y1: 0.2 };
  assert.equal(
    await resolveInternalPdfLinkLocator(
      doc,
      { kind: "internal", id: "a", dest: [pageRef3, { name: "Fit" }], boxes: [box] },
      1,
    ),
    3,
  );
  assert.equal(
    await resolveInternalPdfLinkLocator(
      doc,
      { kind: "internal", id: "b", dest: "chapter-5", boxes: [box] },
      1,
    ),
    5,
  );
  assert.equal(
    await resolveInternalPdfLinkLocator(
      doc,
      { kind: "internal", id: "c", dest: [1], boxes: [box] },
      1,
    ),
    2,
  );
  assert.equal(
    await resolveInternalPdfLinkLocator(
      doc,
      { kind: "internal", id: "d", dest: "missing", boxes: [box] },
      1,
    ),
    null,
  );
  assert.equal(
    await resolveInternalPdfLinkLocator(
      doc,
      { kind: "internal", id: "e", action: "FirstPage", boxes: [box] },
      4,
    ),
    1,
  );
  assert.equal(
    await resolveInternalPdfLinkLocator(
      doc,
      { kind: "internal", id: "f", action: "LastPage", boxes: [box] },
      2,
    ),
    6,
  );
  assert.equal(
    await resolveInternalPdfLinkLocator(
      doc,
      { kind: "internal", id: "g", action: "PrevPage", boxes: [box] },
      1,
    ),
    1,
  );
  assert.equal(
    await resolveInternalPdfLinkLocator(
      doc,
      { kind: "internal", id: "h", action: "NextPage", boxes: [box] },
      6,
    ),
    6,
  );
});


test("a destroyed document can reject a named destination", async () => {
  const doc = { numPages: 3, getDestination: async () => { throw new Error("closed"); } };
  assert.equal(await resolveInternalPdfLinkLocator(doc, {kind: "internal", id: "old", dest: "chapter", boxes: []}, 1), null);
});
