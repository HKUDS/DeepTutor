import { parse, type DefaultTreeAdapterTypes } from "parse5";

/**
 * Helpers for rendering AI-generated HTML inside a sandboxed `<iframe>`:
 * - {@link injectKaTeX} ensures the page can render `$...$` / `$$...$$`
 *   even if the model didn't include KaTeX itself.
 * - {@link injectColorScheme} themes the widget canvas to match the app's
 *   resolved palette, so an HTML widget is never an opaque light panel
 *   inside a dark card (#2600).
 * - {@link sanitizeIframeHtml} strips navigation escapes while leaving
 *   interactive scripts isolated by the caller's sandboxed iframe.
 *
 * These were originally written for the (now-deprecated) Guided Learning
 * page; the visualize capability now reuses them for `render_mode=html`.
 */

// A widget can also open in a blob: document with no relative URL base.
const KATEX_ROOT =
  (typeof window === "undefined" ? "" : window.location.origin) + "/katex";
const KATEX_RESOURCES = [
  `<link rel="stylesheet" href="${KATEX_ROOT}/katex.min.css" crossorigin="anonymous">`,
  `<script defer src="${KATEX_ROOT}/katex.min.js" crossorigin="anonymous"></script>`,
  `<script defer src="${KATEX_ROOT}/contrib/auto-render.min.js" crossorigin="anonymous"></script>`,
].join("\n  ");

// Math a widget writes after load (step-by-step reveals, slider readouts) is
// rendered too: DOM changes schedule another pass, and the observer is
// disconnected while KaTeX writes so its own output does not loop.
const KATEX_INIT_SCRIPT =
  `<script data-katex-init>
(function () {
  var options = {
    delimiters: [
      { left: "$$", right: "$$", display: true },
      { left: "$", right: "$", display: false },
      { left: "\\\\(", right: "\\\\)", display: false },
      { left: "\\\\[", right: "\\\\]", display: true }
    ],
    ignoredClasses: ["katex"],
    throwOnError: false
  };
  var observed = { characterData: true, childList: true, subtree: true };
  var observer = null;
  var scheduled = 0;

  function render() {
    try {
      renderMathInElement(document.body, options);
    } catch (error) {
      console.error("[KaTeX] Error:", error);
    }
  }

  function rerender() {
    scheduled = 0;
    observer.disconnect();
    render();
    observer.takeRecords();
    observer.observe(document.body, observed);
  }

  function start() {
    render();
    if (typeof MutationObserver === "undefined") return;
    observer = new MutationObserver(function () {
      if (!scheduled) scheduled = setTimeout(rerender, 80);
    });
    observer.observe(document.body, observed);
  }

  document.addEventListener("DOMContentLoaded", function () {
    var tries = 0;
    var timer = setInterval(function () {
      if (typeof renderMathInElement === "function") {
        clearInterval(timer);
        start();
      } else if (++tries > 50) {
        clearInterval(timer);
        console.warn("[KaTeX] Timeout");
      }
    }, 100);
  });
})();
<` + "/script>";

const KATEX_HEAD = KATEX_RESOURCES + "\n  " + KATEX_INIT_SCRIPT;

/**
 * Inject KaTeX (CSS + JS + auto-render init) into the document's `<head>`.
 * No-op if the document already references KaTeX.
 */
export function injectKaTeX(html: string): string {
  const lower = html.toLowerCase();
  const hasKaTeX =
    lower.includes("katex.min.css") ||
    lower.includes("katex.min.js") ||
    lower.includes("katex@") ||
    lower.includes("cdn.jsdelivr.net/npm/katex") ||
    lower.includes("unpkg.com/katex");

  if (hasKaTeX) return html;

  // Replacer functions, not strings: in a replacement string "$$" means "$",
  // which would turn the "$$" delimiter above into "$".
  if (html.includes("</head>")) {
    return html.replace("</head>", () => KATEX_HEAD + "\n</head>");
  }
  if (html.includes("<head>")) {
    return html.replace(
      /<head([^>]*)>/i,
      (_tag, attributes: string) => `<head${attributes}>\n` + KATEX_HEAD,
    );
  }
  if (html.includes("<html")) {
    return html.replace(
      /(<html[^>]*>)/i,
      (tag: string) =>
        tag +
        '\n<head>\n  <meta charset="UTF-8">\n  <meta name="viewport" content="width=device-width, initial-scale=1.0">\n' +
        KATEX_HEAD +
        "\n</head>",
    );
  }

  return (
    '<!DOCTYPE html>\n<html lang="en">\n<head>\n  <meta charset="UTF-8">\n  <meta name="viewport" content="width=device-width, initial-scale=1.0">\n' +
    KATEX_HEAD +
    "\n</head>\n<body>\n" +
    html +
    "\n</body>\n</html>"
  );
}

const URL_ATTRIBUTES = new Set(["href", "src", "formaction", "action", "xlink:href"]);

/**
 * Only edit parsed attributes. Scripts, CSS and text can contain strings that
 * look like attributes, and must remain byte-for-byte intact. The sandbox
 * still provides isolation: scripts and event handlers are intentionally kept.
 */
export function sanitizeIframeHtml(html: string): string {
  const document = parse(html, { sourceCodeLocationInfo: true });
  const nodes: DefaultTreeAdapterTypes.Node[] = [document];
  const edits: Array<{ start: number; end: number; value: string }> = [];
  while (nodes.length) {
    const node = nodes.pop()!;
    if ("childNodes" in node) {
      for (const child of node.childNodes) nodes.push(child);
    }
    if ("content" in node) nodes.push(node.content);
    if (!("attrs" in node)) continue;
    for (const { name, prefix, value } of node.attrs) {
      const key = prefix ? `${prefix}:${name}` : name;
      const location = node.sourceCodeLocation?.attrs?.[key];
      if (!location) continue;
      // parse5 has already decoded HTML character references in value.
      const { startOffset: start, endOffset: end } = location;
      if (key === "target" && /^_(top|parent)$/i.test(value)) {
        edits.push({ start, end, value: 'target="_self"' });
      } else if (URL_ATTRIBUTES.has(key) && /^(javascript|vbscript):/i.test(value.trim().replace(/[\t\r\n]/g, ""))) {
        edits.push({ start, end, value: "" });
      }
    }
  }

  let result = "";
  let cursor = 0;
  for (const edit of edits.sort((a, b) => a.start - b.start)) {
    result += html.slice(cursor, edit.start) + edit.value;
    cursor = edit.end;
  }
  return result + html.slice(cursor);
}

/**
 * The scheme the host resolves for the widget canvas:
 * - `light` / `dark` — the app shows an explicit palette (Snow / Dark / Glass).
 * - `system` — the app follows the OS, so the canvas supports both and the
 *   browser picks per `prefers-color-scheme`, exactly like the app does.
 */
export type WidgetColorScheme = "light" | "dark" | "system";

const COLOR_SCHEME_CONTENT: Record<WidgetColorScheme, string> = {
  light: "light",
  dark: "dark",
  system: "dark light",
};

/** True when the document declares its own color-scheme — the host must not override it. */
function declaresColorScheme(html: string): boolean {
  const lower = html.toLowerCase();
  if (
    lower.includes('name="color-scheme"') ||
    lower.includes("name='color-scheme'")
  ) {
    return true;
  }
  return /color-scheme\s*:/.test(lower);
}

/**
 * Declare the iframe document's color-scheme so the browser gives the widget
 * a canvas matching the app's palette. Without it the srcdoc document has no
 * declared scheme and renders an opaque light canvas in dark themes, whatever
 * the app shows around it (#2600). A document that declares a scheme itself
 * wins — the host only fills the gap.
 */
export function injectColorScheme(
  html: string,
  scheme: WidgetColorScheme,
): string {
  if (declaresColorScheme(html)) return html;
  const meta = `<meta name="color-scheme" content="${COLOR_SCHEME_CONTENT[scheme]}">`;
  if (html.includes("</head>")) {
    return html.replace("</head>", `${meta}\n</head>`);
  }
  if (/<head[^>]*>/i.test(html)) {
    return html.replace(/(<head[^>]*>)/i, `$1\n  ${meta}`);
  }
  if (/<html[^>]*>/i.test(html)) {
    return html.replace(
      /(<html[^>]*>)/i,
      `$1\n<head>\n  ${meta}\n</head>`,
    );
  }
  return `<!DOCTYPE html>\n<html lang="en">\n<head>\n  <meta charset="UTF-8">\n  <meta name="viewport" content="width=device-width, initial-scale=1.0">\n  ${meta}\n</head>\n<body>\n${html}\n</body>\n</html>`;
}

/**
 * Bridge injected into every widget iframe. The iframe runs in a null origin
 * (sandbox="allow-scripts", no allow-same-origin), so it talks to the host only
 * via postMessage:
 *   - `window.sendPrompt(text)` → posts a follow-up question; the host prefills
 *     it into the composer (the widget analogue of an SVG node's data-prompt).
 *   - observers post the current body content height so the host can grow and
 *     shrink the iframe instead of retaining an old viewport height.
 */
const BRIDGE_SCRIPT =
  `<script data-dt-bridge>
(function () {
  window.sendPrompt = function (text) {
    try {
      parent.postMessage({
        type: "dt:visualize-prompt",
        text: String(text || "")
      }, "*");
    } catch (error) {}
  };

  function reportHeight() {
    try {
      var body = document.body;
      var root = document.documentElement;
      // root.scrollHeight is at least the iframe viewport height. Once the host
      // grows that viewport it becomes a historical floor, so body content is
      // the primary measurement and the root is only a defensive fallback.
      var height = body && body.scrollHeight > 0
        ? body.scrollHeight
        : root.scrollHeight;
      if (!height || !isFinite(height)) height = root.scrollHeight || 0;
      parent.postMessage({
        type: "dt:visualize-height",
        height: height
      }, "*");
    } catch (error) {}
  }

  var scheduledFrame = 0;
  function scheduleHeightReport() {
    if (scheduledFrame) return;
    var run = function () {
      scheduledFrame = 0;
      reportHeight();
    };
    scheduledFrame = typeof requestAnimationFrame === "function"
      ? requestAnimationFrame(run)
      : setTimeout(run, 0);
  }

  function startHeightObservers() {
    try {
      var body = document.body;
      if (body && typeof ResizeObserver !== "undefined") {
        var resizeObserver = new ResizeObserver(scheduleHeightReport);
        resizeObserver.observe(body);
      }
      if (body && typeof MutationObserver !== "undefined") {
        var mutationObserver = new MutationObserver(scheduleHeightReport);
        mutationObserver.observe(body, {
          attributes: true,
          characterData: true,
          childList: true,
          subtree: true
        });
      }
      scheduleHeightReport();
    } catch (error) {
      reportHeight();
    }
  }

  // Gate on document.body, not readyState. This script is injected just
  // before </body>, so the body already exists while readyState is still
  // "loading" — and deferred scripts (the KaTeX tags injectKaTeX adds) must
  // all run before DOMContentLoaded fires. Waiting for that event means a
  // slow resource leaves the observers unattached and every
  // visualization frozen at the iframe's initial height.
  if (document.body) {
    startHeightObservers();
  } else {
    document.addEventListener("DOMContentLoaded", startHeightObservers, { once: true });
  }
  window.addEventListener("load", scheduleHeightReport);
})();
<` + "/script>";

/**
 * Offset of the document's real `</body>` (or, failing that, `</html>`) end
 * tag. A plain string search would also match the same text inside a script
 * string, a comment or an attribute, so use the parser's source locations.
 */
function closingTagOffset(html: string): number | undefined {
  const document = parse(html, { sourceCodeLocationInfo: true });
  const root = document.childNodes.find(
    (node): node is DefaultTreeAdapterTypes.Element => node.nodeName === "html",
  );
  const body = root?.childNodes.find(
    (node): node is DefaultTreeAdapterTypes.Element => node.nodeName === "body",
  );
  return (
    body?.sourceCodeLocation?.endTag?.startOffset ??
    root?.sourceCodeLocation?.endTag?.startOffset
  );
}

function injectBridge(html: string): string {
  const offset = closingTagOffset(html);
  if (offset === undefined) return html + "\n" + BRIDGE_SCRIPT;
  return html.slice(0, offset) + BRIDGE_SCRIPT + "\n" + html.slice(offset);
}

/**
 * Convenience: inject KaTeX, sanitize, optionally declare the color-scheme,
 * then add the host bridge. Suitable for a one-shot iframe `srcdoc` write.
 * `colorScheme` is omitted for callers that don't theme (or that want the
 * widget's own declaration to stand alone).
 */
export function prepareIframeHtml(
  html: string,
  colorScheme?: WidgetColorScheme,
): string {
  const sanitized = sanitizeIframeHtml(injectKaTeX(html));
  return injectBridge(
    colorScheme ? injectColorScheme(sanitized, colorScheme) : sanitized,
  );
}
