import { HighlightStyle, syntaxHighlighting } from '@codemirror/language'
import { EditorView } from '@codemirror/view'
import { tags } from '@lezer/highlight'

export const editorBaseTheme = EditorView.theme({
  '&': {
    color: 'var(--foreground)',
    backgroundColor: 'transparent',
    fontFamily: 'var(--font-sans, inherit)',
    fontSize: '15.5px',
    lineHeight: '1.72',
  },
  '&.cm-focused': {
    outline: 'none',
  },
  '.cm-scroller': {
    fontFamily: 'inherit',
    lineHeight: 'inherit',
    overflow: 'visible',
  },
  '.cm-content': {
    caretColor: 'var(--primary)',
    padding: '0',
    minHeight: '100%',
  },
  '.cm-line': {
    padding: '0',
  },
  '.cm-cursor, .cm-dropCursor': {
    borderLeftColor: 'var(--primary)',
    borderLeftWidth: '1.8px',
  },
  '&.cm-focused > .cm-scroller > .cm-selectionLayer .cm-selectionBackground, .cm-selectionBackground, .cm-content ::selection':
    {
      backgroundColor: 'color-mix(in srgb, var(--primary) 22%, transparent)',
    },
  '.cm-activeLine': {
    backgroundColor: 'transparent',
  },
  '.cm-gutters': {
    backgroundColor: 'color-mix(in srgb, var(--foreground) 2%, transparent)',
    color: 'var(--muted-foreground)',
    borderRight: '1px solid var(--border)',
    fontFamily: 'var(--font-mono, ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace)',
    fontSize: '12.5px',
  },
  '.cm-lineNumbers .cm-gutterElement': {
    padding: '0 10px 0 8px',
    minWidth: '40px',
  },
  '.cm-searchMatch': {
    backgroundColor: 'color-mix(in srgb, var(--primary) 22%, transparent)',
    borderRadius: '2px',
  },
  '.cm-searchMatch.cm-searchMatch-selected': {
    backgroundColor: 'color-mix(in srgb, var(--primary) 42%, transparent)',
    outline: '1px solid var(--primary)',
  },
})

export const markdownHighlightStyle = HighlightStyle.define([
  { tag: tags.heading1, fontWeight: '700' },
  { tag: tags.heading2, fontWeight: '650' },
  { tag: tags.heading3, fontWeight: '600' },
  { tag: tags.heading4, fontWeight: '600' },
  { tag: tags.heading5, fontWeight: '600' },
  { tag: tags.heading6, fontWeight: '600', color: 'var(--muted-foreground)' },
  { tag: tags.strong, fontWeight: '700' },
  { tag: tags.emphasis, fontStyle: 'italic' },
  { tag: tags.strikethrough, textDecoration: 'line-through', opacity: '0.75' },
  { tag: tags.link, color: 'var(--primary)', textDecoration: 'underline', textUnderlineOffset: '3px' },
  { tag: tags.url, color: 'var(--muted-foreground)' },
  {
    tag: tags.monospace,
    fontFamily: 'var(--font-mono, ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace)',
  },
  { tag: tags.quote, color: 'var(--muted-foreground)' },
  { tag: tags.meta, color: 'var(--muted-foreground)' },
  { tag: tags.processingInstruction, color: 'var(--muted-foreground)' },
  { tag: tags.comment, color: 'var(--muted-foreground)', fontStyle: 'italic' },
  { tag: tags.keyword, color: 'var(--primary)' },
  { tag: tags.string, color: 'var(--success, #237a4b)' },
  { tag: tags.number, color: 'var(--info, #2563eb)' },
])

export const editorThemeExtension = [
  editorBaseTheme,
  syntaxHighlighting(markdownHighlightStyle),
]
