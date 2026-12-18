import test from "node:test";
import assert from "node:assert/strict";

import { injectKaTeX, injectColorScheme, prepareIframeHtml, sanitizeIframeHtml } from "../lib/iframe-html";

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

test("a sandboxed quiz submit handler still grades (#3606)", async () => {
  const source = bridgeSource();
  const feedback = { textContent: "Ready" };
  const form: {
    elements: unknown[];
    onsubmit: ((event: { preventDefault: () => void }) => void) | null;
    dispatchEvent: (event: { preventDefault: () => void }) => boolean;
  } = {
    elements: [],
    onsubmit: (event) => {
      event.preventDefault();
      feedback.textContent = "Graded";
    },
    dispatchEvent(event) {
      this.onsubmit?.(event);
      return true;
    },
  };
  const submitButton: {
    tagName: string;
    nodeType: number;
    form: typeof form;
    disabled: boolean;
    fieldsetDisabled: boolean;
    getAttribute: (name: string) => string | null;
    closest: () => unknown;
    matches: (selector: string) => boolean;
  } = {
    tagName: "BUTTON",
    nodeType: 1,
    form,
    disabled: false,
    fieldsetDisabled: false,
    getAttribute: (name: string) => (name === "type" ? "submit" : null),
    closest: () => submitButton,
    matches: (selector: string) =>
      selector === ":disabled" && (submitButton.disabled || submitButton.fieldsetDisabled),
  };
  const plainButton = {
    tagName: "BUTTON",
    nodeType: 1,
    form,
    getAttribute: (name: string) => (name === "type" ? "button" : null),
    closest: () => plainButton,
  };
  const answer = {
    tagName: "INPUT",
    type: "text",
    form,
    nodeType: 1,
  };
  form.elements = [answer, submitButton, plainButton];
  const listeners: Array<{ type: string; fn: (event: Record<string, unknown>) => void }> = [];
  const warnings: string[] = [];
  const documentStub = {
    body: { scrollHeight: 12 },
    documentElement: { scrollHeight: 12 },
    forms: [form],
    addEventListener: (type: string, fn: (event: Record<string, unknown>) => void) => {
      listeners.push({ type, fn });
    },
  };
  const windowStub = {
    addEventListener: () => undefined,
  };
  const run = new Function(
    "document",
    "window",
    "parent",
    "setTimeout",
    "console",
    source,
  ) as (
    document: unknown,
    window: unknown,
    parent: unknown,
    setTimeout: typeof globalThis.setTimeout,
    console: { warn: (message: string) => void },
  ) => void;
  run(documentStub, windowStub, { postMessage: () => undefined }, setTimeout, {
    warn: (message) => warnings.push(message),
  });

  assert.equal(warnings.length, 1);
  assert.match(warnings[0], /cannot submit forms/);

  const click = listeners.find((listener) => listener.type === "click");
  assert.ok(click);
  let prevented = false;
  click.fn({
    target: submitButton,
    preventDefault: () => {
      prevented = true;
    },
  });
  assert.equal(prevented, true);
  assert.equal(feedback.textContent, "Ready");
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.equal(feedback.textContent, "Graded");

  prevented = false;
  feedback.textContent = "Ready";
  click.fn({
    target: plainButton,
    preventDefault: () => {
      prevented = true;
    },
  });
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.equal(prevented, false);
  assert.equal(feedback.textContent, "Ready");

  const keydown = listeners.find((listener) => listener.type === "keydown");
  assert.ok(keydown);
  prevented = false;
  keydown.fn({
    key: "Enter",
    isComposing: false,
    target: answer,
    preventDefault: () => {
      prevented = true;
    },
  });
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.equal(prevented, true);
  assert.equal(feedback.textContent, "Graded");

  const select = { tagName: "SELECT", form, nodeType: 1 };
  prevented = false;
  feedback.textContent = "Ready";
  keydown.fn({
    key: "Enter",
    isComposing: false,
    target: select,
    preventDefault: () => {
      prevented = true;
    },
  });
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.equal(prevented, false);
  assert.equal(feedback.textContent, "Ready");

  for (const inputType of ["checkbox", "radio", "range"]) {
    const control = { tagName: "INPUT", type: inputType, form, nodeType: 1 };
    prevented = false;
    feedback.textContent = "Ready";
    keydown.fn({
      key: "Enter",
      isComposing: false,
      target: control,
      preventDefault: () => {
        prevented = true;
      },
    });
    await new Promise((resolve) => setTimeout(resolve, 0));
    assert.equal(prevented, false, inputType);
    assert.equal(feedback.textContent, "Ready", inputType);
  }

  const email = { tagName: "INPUT", type: "email", form, nodeType: 1 };
  prevented = false;
  feedback.textContent = "Ready";
  keydown.fn({
    key: "Enter",
    isComposing: false,
    target: email,
    preventDefault: () => {
      prevented = true;
    },
  });
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.equal(prevented, true);
  assert.equal(feedback.textContent, "Graded");

  submitButton.disabled = true;
  prevented = false;
  feedback.textContent = "Ready";
  keydown.fn({
    key: "Enter",
    isComposing: false,
    target: answer,
    preventDefault: () => {
      prevented = true;
    },
  });
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.equal(prevented, false);
  assert.equal(feedback.textContent, "Ready");
  submitButton.disabled = false;

  const secondSubmit = {
    tagName: "BUTTON",
    nodeType: 1,
    form,
    disabled: false,
    getAttribute: (name: string) => (name === "type" ? "submit" : null),
    closest: () => secondSubmit,
    matches: () => false,
  };
  const savedElements = form.elements;
  const savedSubmit = form.onsubmit;
  submitButton.fieldsetDisabled = true;
  form.elements = [answer, submitButton, secondSubmit];
  form.onsubmit = (event) => {
    event.preventDefault();
    const submitter = (event as { submitter?: unknown }).submitter;
    feedback.textContent = submitter === secondSubmit ? "Second" : "Graded";
  };
  prevented = false;
  feedback.textContent = "Ready";
  keydown.fn({
    key: "Enter",
    isComposing: false,
    target: answer,
    preventDefault: () => {
      prevented = true;
    },
  });
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.equal(prevented, false);
  assert.equal(feedback.textContent, "Ready");
  submitButton.fieldsetDisabled = false;
  form.elements = savedElements;
  form.onsubmit = savedSubmit;

  const formWithValidity = form as typeof form & {
    reportValidity?: () => boolean;
    noValidate?: boolean;
  };
  formWithValidity.reportValidity = () => false;
  prevented = false;
  feedback.textContent = "Ready";
  click.fn({
    target: submitButton,
    preventDefault: () => {
      prevented = true;
    },
  });
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.equal(prevented, true);
  assert.equal(feedback.textContent, "Ready");

  prevented = false;
  keydown.fn({
    key: "Enter",
    isComposing: false,
    target: answer,
    preventDefault: () => {
      prevented = true;
    },
  });
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.equal(prevented, true);
  assert.equal(feedback.textContent, "Ready");

  formWithValidity.noValidate = true;
  keydown.fn({
    key: "Enter",
    isComposing: false,
    target: answer,
    preventDefault: () => {
      prevented = true;
    },
  });
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.equal(feedback.textContent, "Graded");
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
