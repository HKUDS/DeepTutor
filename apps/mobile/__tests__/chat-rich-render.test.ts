import {
  parseMarkdown,
  visibleAnswer,
  type MarkdownNode,
} from '../src/features/chat/render/markdown';
import { mathSvg } from '../src/features/chat/render/mathSvg';
import { clearCodeHighlightCache, codeSegments } from '../src/features/chat/render/codeHighlight';

function tokens(nodes: readonly MarkdownNode[]): string[] {
  return nodes.flatMap(node => [node.token.type, ...tokens(node.children)]);
}

const fence = String.fromCharCode(96).repeat(3);
const tick = String.fromCharCode(96);

test('renders CommonMark structures, tables, and both inline and display math', () => {
  const text = [
    '## 解题',
    '',
    '算式 $x+1$ 与 \\(y-1\\)。',
    '',
    '$$',
    '\\frac{1}{2}',
    '$$',
    '',
    '> 提示',
    '',
    '1. 列式',
    '',
    '| 项 | 值 |',
    '| --- | --- |',
    '| x | 2 |',
  ].join('\n');
  expect(tokens(parseMarkdown(text, false))).toEqual(
    expect.arrayContaining([
      'heading_open',
      'math_inline',
      'math_display',
      'blockquote_open',
      'ordered_list_open',
      'table_open',
    ]),
  );
});

test('streaming does not typeset unmatched delimiters or parse unfinished code as math', () => {
  expect(tokens(parseMarkdown('待续：\\(x + 1', true))).not.toContain(
    'math_inline',
  );
  expect(tokens(parseMarkdown('待续：\\(x + 1\\)', true))).toContain(
    'math_inline',
  );
  expect(tokens(parseMarkdown('价格是 $5 和 $10', true))).not.toContain(
    'math_inline',
  );
  expect(tokens(parseMarkdown(fence + 'python\nx = "$x$"', true))).toEqual([
    'fence',
  ]);
  expect(tokens(parseMarkdown('$$\na_n', true))).not.toContain('math_display');
});

test('HTML is never a renderable node, and highlighting round-trips source characters', () => {
  const payload = '<script>void(0)</script><img src="https://example.invalid">';
  const graph = tokens(parseMarkdown(payload, false));
  expect(graph.some(type => type.startsWith('html'))).toBe(false);
  const code = 'value = "<&>\'" # learner';
  const segments = codeSegments(code, 'python');
  expect(segments.some(segment => segment.scope === 'string')).toBe(true);
  expect(segments.map(segment => segment.text).join('')).toBe(code);
  expect(codeSegments(code, 'unknown-grammar')).toEqual([{ text: code }]);
});

test('unfinished display math does not absorb headings, other formulas, or fenced examples', () => {
  const unfinished = '\\[\n未闭合\n\n### 标题\n\n\\[z=3\\]';
  const nodes = tokens(parseMarkdown(unfinished, true));
  expect(nodes).toContain('heading_open');
  expect(nodes.filter(type => type === 'math_display')).toHaveLength(1);
  const withCode = '$$\n未闭合\n\n' + fence + 'text\n$$\n' + fence;
  expect(tokens(parseMarkdown(withCode, true))).toContain('fence');
  expect(tokens(parseMarkdown(withCode, true))).not.toContain('math_display');
});

test('hides reasoning markup without removing code examples', () => {
  const example = '语法示例：' + tick + '<think>' + tick + '。';
  expect(visibleAnswer('<think>private</think>' + example)).toBe(example);
  expect(visibleAnswer(example + '<thinking>still streaming')).toBe(example);
  expect(visibleAnswer(fence + '\n<think>literal\n' + fence)).toBe(
    fence + '\n<think>literal\n' + fence,
  );
});

test('math graphics are self-contained and unsupported commands fall back', () => {
  const svg = mathSvg('\\frac{a_1}{2}', true);
  expect(svg?.ratio).toBeGreaterThan(0);
  expect(svg?.xml).toContain('<path');
  expect(svg?.xml).not.toMatch(/href=|<script\b|<image\b/);
  expect(mathSvg('\\href{https://example.invalid}{x}', false)).toBeNull();
  expect(mathSvg('\\frac{', false)).toBeNull();
});

test('large answer retains all formula and code blocks', () => {
  const formulas = Array.from({ length: 80 }, (_, i) => '$x_' + i + '=2$').join(
    '\n\n',
  );
  const code = Array.from({ length: 1000 }, () => 'total += value\n').join('');
  const nodes = parseMarkdown(
    formulas + '\n\n' + fence + 'python\n' + code + fence,
    false,
  );
  expect(tokens(nodes).filter(type => type === 'math_inline')).toHaveLength(80);
  expect(nodes[nodes.length - 1].token.content).toBe(code);
  expect(codeSegments(code, 'python')).toEqual([{ text: code }]);
});
test('revisited code shares a cached highlight while keeping language in the key', () => {
  const code = 'const cacheProbe = total + 1;';
  const first = codeSegments(code, 'javascript');
  expect(codeSegments(code, 'javascript')).toBe(first);
  expect(codeSegments(code, 'typescript')).not.toBe(first);
  expect(first.map(segment => segment.text).join('')).toBe(code);
  clearCodeHighlightCache();
  expect(codeSegments(code, 'javascript')).not.toBe(first);
});
