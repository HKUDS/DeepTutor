import { expect, it, vi } from "vitest";

it("retries after repeated preload failures even when no renderer mounted", async () => {
  vi.resetModules();
  const failImport = () => {
    throw new Error("Math chunk unavailable");
  };
  vi.doMock("remark-math", failImport);

  try {
    const { preloadMarkdownMath, getMarkdownMathPlugins } =
      await import("../components/common/markdown-math-loader");

    const first = preloadMarkdownMath();
    expect(preloadMarkdownMath()).toBe(first);
    await expect(first).rejects.toThrow();
    expect(getMarkdownMathPlugins()).toBeNull();

    const second = preloadMarkdownMath();
    await expect(second).rejects.toThrow();
    expect(second).not.toBe(first);
    expect(getMarkdownMathPlugins()).toBeNull();

    vi.doUnmock("remark-math");
    await preloadMarkdownMath();
    const plugins = getMarkdownMathPlugins();
    expect(plugins?.renderToString("x^2")).toContain('encoding="application/x-tex"');
    await preloadMarkdownMath();
    expect(getMarkdownMathPlugins()).toBe(plugins);
  } finally {
    vi.doUnmock("remark-math");
    vi.resetModules();
  }
});
