import type { renderToString } from 'katex'

export type MarkdownMathPlugins = {
  remarkMath?: unknown
  rehypeKatex?: unknown
  renderToString: typeof renderToString
}

let plugins: MarkdownMathPlugins | null = null
let pluginsPromise: Promise<void> | null = null

/**
 * Load remark-math + rehype-katex ahead of a transcript that contains maths.
 * Rendering the raw `$...$` first and swapping in KaTeX a frame later changes
 * the line boxes (and therefore the auto-scroll position), which is a CLS
 * source on narrow screens.
 */
export function preloadMarkdownMath(): Promise<void> {
  if (plugins) return Promise.resolve()
  pluginsPromise ??= Promise.all([import('remark-math'), import('rehype-katex'), import('katex')])
    .then(([remarkMath, rehypeKatex, katex]) => {
      plugins = {
        remarkMath: remarkMath.default,
        rehypeKatex: rehypeKatex.default,
        renderToString: katex.default.renderToString,
      }
    })
    .catch(error => {
      // A preload may fail before any Markdown renderer mounts. Let the
      // next caller retry without a renderer having to clear the cache.
      pluginsPromise = null
      throw error
    })
  return pluginsPromise
}

export function getMarkdownMathPlugins(): MarkdownMathPlugins | null {
  return plugins
}
