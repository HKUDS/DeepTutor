import hljs from 'highlight.js/lib/core';
import bash from 'highlight.js/lib/languages/bash';
import cpp from 'highlight.js/lib/languages/cpp';
import css from 'highlight.js/lib/languages/css';
import java from 'highlight.js/lib/languages/java';
import javascript from 'highlight.js/lib/languages/javascript';
import json from 'highlight.js/lib/languages/json';
import python from 'highlight.js/lib/languages/python';
import sql from 'highlight.js/lib/languages/sql';
import typescript from 'highlight.js/lib/languages/typescript';
import xml from 'highlight.js/lib/languages/xml';

for (const [name, grammar] of Object.entries({
  bash,
  cpp,
  css,
  java,
  javascript,
  json,
  python,
  sql,
  typescript,
  xml,
})) {
  hljs.registerLanguage(name, grammar);
}

const entities: Record<string, string> = {
  amp: '&',
  lt: '<',
  gt: '>',
  quot: '"',
  '#x27': "'",
};
export type CodeSegment = { text: string; scope?: string };
const highlightCache = new Map<string, { segments: readonly CodeSegment[]; size: number }>();
const maxCachedSize = 512_000;
let cachedSize = 0;

export function clearCodeHighlightCache() {
  highlightCache.clear();
  cachedSize = 0;
}

export function codeSegments(code: string, language: string): readonly CodeSegment[] {
  if (code.length > 12_000 || !hljs.getLanguage(language))
    return [{ text: code }];
  const key = language + '\0' + code;
  const cached = highlightCache.get(key);
  if (cached) {
    highlightCache.delete(key);
    highlightCache.set(key, cached);
    return cached.segments;
  }
  try {
    const markup = hljs.highlight(code, {
      language,
      ignoreIllegals: true,
    }).value;
    const scopes: (string | undefined)[] = [];
    const result: CodeSegment[] = [];
    // Interpret only the spans emitted by highlight.js. They are never passed
    // to a DOM or a WebView, and user characters came through escaped.
    for (const part of markup.split(/(<span class="[^"]*">|<\/span>)/)) {
      if (part.startsWith('<span '))
        scopes.push(part.match(/hljs-([\w-]+)/)?.[1]);
      else if (part === '</span>') scopes.pop();
      else if (part) {
        result.push({
          text: part.replace(
            /&(amp|lt|gt|quot|#x27);/g,
            (_, entity: string) => entities[entity],
          ),
          scope: scopes[scopes.length - 1],
        });
      }
    }
    // Bound both the text retained and the number of token objects, including
    // when a long code block is being streamed and its key keeps changing.
    const size = key.length * 2 + result.length * 64;
    if (size <= maxCachedSize) {
      while (cachedSize + size > maxCachedSize || highlightCache.size >= 64) {
        const oldest = highlightCache.entries().next().value;
        if (!oldest) break;
        const [oldKey, old] = oldest;
        cachedSize -= old.size;
        highlightCache.delete(oldKey);
      }
      highlightCache.set(key, { segments: result, size });
      cachedSize += size;
    }
    return result;
  } catch {
    return [{ text: code }];
  }
}
