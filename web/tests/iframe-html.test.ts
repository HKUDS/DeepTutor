import test from "node:test";
import assert from "node:assert/strict";

import {
  injectKaTeX,
  injectColorScheme,
  prepareIframeHtml,
  prepareSandboxedHtmlFilePreview,
  sanitizeIframeHtml,
} from "../lib/iframe-html";

function bridgeSource(): string {
  const prepared = prepareIframeHtml(
    "<!doctype html><html><head></head><body><main>content</main></body></html>",
  );
  const match = prepared.match(/<script data-dt-bridge>([\s\S]*?)<\/script>/);
  assert.ok(match, "prepared iframe HTML should contain the host bridge");
  return match[1];
}

test("iframe bridge measures current body content instead of historical viewport height", () => {
  const source = bridgeSource();

  assert.match(source, /body\.scrollHeight > 0/);
  assert.doesNotMatch(
    source,
    /Math\.max\(document\.documentElement\.scrollHeight/,
  );
});

test("iframe bridge observes layout and tab-content changes with coalescing", () => {
  const source = bridgeSource();

  assert.match(source, /new ResizeObserver\(scheduleHeightReport\)/);
  assert.match(source, /new MutationObserver\(scheduleHeightReport\)/);
  assert.match(source, /characterData: true/);
  assert.match(source, /childList: true/);
  assert.match(source, /subtree: true/);
  assert.match(source, /requestAnimationFrame\(run\)/);
});

function katexInitSource(html: string): string {
  const match = injectKaTeX(html).match(
    /<script data-katex-init>([\s\S]*?)<\/script>/,
  );
  assert.ok(match, "injected HTML should contain the KaTeX init script");
  return match[1];
}

test("KaTeX init keeps the $$ display delimiter in every document shape", () => {
  for (const html of [
    "<html><head><title>t</title></head><body>$$x$$</body></html>",
    '<html><head lang="en"><body>$$x$$</body></html>',
    "<html><body>$$x$$</body></html>",
    "<div>$$x$$</div>",
  ]) {
    const source = katexInitSource(html);
    assert.match(source, /left:\s*"\$\$",\s*right:\s*"\$\$",\s*display:\s*true/);
    assert.match(source, /left:\s*"\$",\s*right:\s*"\$",\s*display:\s*false/);
  }
});

test("KaTeX injection keeps the html tag's attributes", () => {
  assert.match(
    injectKaTeX('<html lang="it"><body></body></html>'),
    /^<html lang="it">\n<head>/,
  );
});

test("KaTeX init renders math a widget writes after load", () => {
  const source = katexInitSource("<div></div>");

  assert.match(source, /new MutationObserver\(/);
  assert.match(source, /ignoredClasses: \["katex"\]/);
  assert.match(source, /observer\.disconnect\(\)/);
});

test("prepared html declares the requested color-scheme", () => {
  const dark = prepareIframeHtml("<p>hello figure</p>", "dark");
  assert.match(dark, /<meta name="color-scheme" content="dark">/);
  assert.match(dark, /data-dt-bridge/, "bridge still injected");

  const light = prepareIframeHtml("<p>hello figure</p>", "light");
  assert.match(light, /<meta name="color-scheme" content="light">/);
});

test("system declares both schemes so the browser follows prefers-color-scheme", () => {
  const prepared = prepareIframeHtml("<p>hello figure</p>", "system");
  assert.match(prepared, /<meta name="color-scheme" content="dark light">/);
});

test("a widget that declares its own color-scheme is left alone", () => {
  const declared =
    '<!doctype html><html><head><meta name="color-scheme" content="light"></head><body><p>x</p></body></html>';
  const prepared = prepareIframeHtml(declared, "dark");
  assert.equal(
    prepared.match(/name="color-scheme"/g)!.length,
    1,
    "host must not add a second declaration",
  );
  assert.match(prepared, /content="light"/);

  const cssDeclared =
    "<!doctype html><html><head><style>:root { color-scheme: dark; }</style></head><body><p>x</p></body></html>";
  assert.equal(
    prepareIframeHtml(cssDeclared, "light").match(/meta name="color-scheme"/g),
    null,
  );
});

test("omitting the color scheme keeps the prepared html untouched", () => {
  const prepared = prepareIframeHtml("<p>hello figure</p>");
  assert.doesNotMatch(prepared, /color-scheme/);
});

test("injectColorScheme covers headless and head-less-markup fragments", () => {
  // no head at all: the meta goes into a synthesized document head
  const synthesized = injectColorScheme("<p>x</p>", "dark");
  assert.match(synthesized, /<head>[\s\S]*content="dark"/);

  // <html> without <head>: a head is created for the declaration
  const htmlOnly = injectColorScheme(
    "<html><body><p>x</p></body></html>",
    "light",
  );
  assert.match(
    htmlOnly,
    /<head>\s*<meta name="color-scheme" content="light">/,
  );
});

test("sanitizeIframeHtml removes active URLs in quoted and unquoted forms", () => {
  const inputs = [
    '<a href=javascript:alert(1)>x</a>',
    '<a href="java&#115;cript:alert(1)">x</a>',
    '<a href="java&#x73;cript:alert(1)">x</a>',
    '<a href="java&Tab;script:alert(1)">x</a>',
    "<form action='vbscript:msgbox(1)'></form>",
    '<image xlink:href="javascript:alert(1)" />',
  ];
  for (const input of inputs) {
    const output = sanitizeIframeHtml(input);
    assert.doesNotMatch(output, /\s(?:href|src|action|formaction|xlink:href)\s*=/i, input);
  }
});

test("sanitizeIframeHtml rewrites unquoted parent targets", () => {
  assert.equal(
    sanitizeIframeHtml('<a target=_top href="/safe">x</a>'),
    '<a target="_self" href="/safe">x</a>',
  );
  assert.equal(
    sanitizeIframeHtml("<a target='_parent' href='/safe'>x</a>"),
    '<a target="_self" href=\'/safe\'>x</a>',
  );
});

test("sanitizeIframeHtml keeps ordinary URLs and targets", () => {
  const input = '<a href="/docs" target="_blank">docs</a><img src="data:image/png;base64,AA">';
  assert.equal(sanitizeIframeHtml(input), input);
});

test("sanitization preserves attribute-like literals in scripts, text and other attributes", () => {
  const input = [
    '<script>const label = " target=_top ";</script>',
    '<p title=" target=_parent "> target=_top </p>',
    '<style>a::after {content:" target=_parent "}</style>',
    '<!-- <a target="_top"> -->',
  ].join("\n");
  assert.equal(sanitizeIframeHtml(input), input);
});

test("sandboxed file preview keeps inline scripts but blocks external requests", () => {
  // The minimal acceptance sample from #3604: a self-contained fragment.
  const prepared = prepareSandboxedHtmlFilePreview(
    [
      "<!doctype html>",
      '<button id="check">Check answer</button>',
      '<output id="result"></output>',
      "<script>",
      '  document.getElementById("check").onclick = () => {',
      '    document.getElementById("result").textContent = "Correct!";',
      "  };",
      "</script>",
    ].join("\n"),
  );

  // Inline script survives untouched so the button can work after opt-in.
  assert.match(prepared, /textContent = "Correct!"/);
  // A restrictive CSP is injected: no external requests of any kind.
  assert.match(prepared, /http-equiv="Content-Security-Policy"/);
  assert.match(prepared, /default-src 'none'/);
  assert.match(prepared, /script-src 'unsafe-inline'/);
  assert.match(prepared, /style-src 'unsafe-inline'/);
  assert.match(prepared, /connect-src 'none'/);
  assert.match(prepared, /form-action 'none'/);
  assert.match(prepared, /base-uri 'none'/);
  // No host bridge: a saved file gets no privileged host interaction.
  assert.doesNotMatch(prepared, /data-dt-bridge/);
  assert.doesNotMatch(prepared, /sendPrompt/);
});

test("sandboxed file preview puts its CSP before any file content", () => {
  const prepared = prepareSandboxedHtmlFilePreview(
    '<html><head><script src="https://example.com/x.js"></script>' +
      '<meta http-equiv="Content-Security-Policy" content="default-src *">' +
      "</head><body><p>hi</p></body></html>",
  );
  const cspIndex = prepared.indexOf("Content-Security-Policy");
  assert.ok(cspIndex > -1);
  assert.ok(
    cspIndex < prepared.indexOf("example.com"),
    "host CSP must precede the file's own external script tag",
  );
  assert.ok(
    prepared.indexOf("default-src 'none'") <
      prepared.indexOf("default-src *"),
    "host CSP must precede (and intersect with) any file CSP",
  );
});

test("sandboxed file preview strips navigation escapes", () => {
  const prepared = prepareSandboxedHtmlFilePreview(
    "<html><head>" +
      '<meta http-equiv="refresh" content="0;url=https://example.com">' +
      '<base href="https://example.com/">' +
      "</head><body>" +
      '<a href="https://example.com" target="_top">leave</a>' +
      '<a href="javascript:alert(1)">run</a>' +
      '<a href="#section">jump</a>' +
      '<form action="https://example.com/submit"><button>go</button></form>' +
      "</body></html>",
  );
  assert.doesNotMatch(prepared, /http-equiv="refresh"/i);
  assert.doesNotMatch(prepared, /<base\b/i);
  assert.doesNotMatch(prepared, /target="_top"/i);
  assert.doesNotMatch(prepared, /href="javascript:/i);
  // In-page anchors keep working.
  assert.match(prepared, /href="#section"/);
  // A capture-phase guard blocks link/form navigation the markup strip
  // cannot see (e.g. anchors created by the file's own scripts).
  assert.match(prepared, /data-dt-file-preview-guard/);
});

function bridgeIndex(html: string): number {
  const index = html.indexOf("<script data-dt-bridge>");
  assert.notEqual(index, -1, "prepared iframe HTML should contain the host bridge");
  return index;
}

test("the bridge goes before the real closing body tag, not one inside a script string", () => {
  const script = '<script>\n  const closingTag = "</body>";\n  const page = "</html>";\n</script>';
  const prepared = prepareIframeHtml(
    `<!doctype html><html><head></head><body><p id="result">Waiting</p>${script}</body></html><!-- </body> -->`,
  );
  assert.ok(prepared.includes(script), "the inline script must stay byte-for-byte intact");
  const realBodyEnd = prepared.indexOf("</body></html>");
  assert.ok(realBodyEnd > prepared.indexOf(script));
  assert.ok(bridgeIndex(prepared) >= prepared.indexOf(script) + script.length);
  assert.ok(bridgeIndex(prepared) < realBodyEnd);
});

test("without a body end tag the bridge goes before the real closing html tag", () => {
  const script = '<script>const page = "</html>";</script>';
  const prepared = prepareIframeHtml(`<html><head></head><body><p>x</p>${script}</html>`);
  assert.ok(prepared.includes(script));
  assert.ok(bridgeIndex(prepared) >= prepared.indexOf(script) + script.length);
  assert.ok(prepared.trimEnd().endsWith("</html>"));
});

test("documents that omit both end tags get the bridge appended", () => {
  const script = '<script>const closingTag = "</body>"; const page = "</html>";</script>';
  const prepared = prepareIframeHtml(`<html><head></head><body><p>x</p>${script}`);
  assert.ok(prepared.includes(script));
  assert.ok(bridgeIndex(prepared) >= prepared.indexOf(script) + script.length);
  assert.ok(prepared.trimEnd().endsWith("</script>"));
});
