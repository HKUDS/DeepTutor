import { StateEffect, StateField, type EditorState } from '@codemirror/state'
import { Decoration, EditorView, type DecorationSet } from '@codemirror/view'
import type { NoteBlock } from '@/lib/notes-api'
import {
  DEEPTUTOR_BLOCK_FENCE_LANG,
  parseMarkdownWithSpans,
  type ParsedMarkdownBlockSpan,
} from '../model/document-bridge'

export interface BlockTrackState {
  spans: ParsedMarkdownBlockSpan[]
  blocks: NoteBlock[]
}

export const seedBlocksEffect = StateEffect.define<NoteBlock[]>()

function buildBlockTrackState(
  doc: EditorState['doc'],
  previousBlocks?: NoteBlock[]
): BlockTrackState {
  const spans = parseMarkdownWithSpans(doc.toString(), previousBlocks)
  return {
    spans,
    blocks: spans.map(s => s.block),
  }
}

export const blockTrackerField = StateField.define<BlockTrackState>({
  create(state) {
    return buildBlockTrackState(state.doc)
  },
  update(value, tr) {
    for (const effect of tr.effects) {
      if (effect.is(seedBlocksEffect)) {
        return buildBlockTrackState(tr.state.doc, effect.value)
      }
    }
    if (tr.docChanged) {
      return buildBlockTrackState(tr.state.doc, value.blocks)
    }
    return value
  },
  provide(field) {
    return EditorView.decorations.compute([field], state => {
      const track = state.field(field)
      const doc = state.doc
      const builder: { from: number; deco: Decoration }[] = []
      for (const span of track.spans) {
        // deeptutor-block widgets manage their own data-note-block-id attribute.
        if (
          span.block.type !== 'paragraph' &&
          span.block.type !== 'heading' &&
          span.block.type !== 'bulletListItem' &&
          span.block.type !== 'numberedListItem' &&
          span.block.type !== 'checkListItem' &&
          span.block.type !== 'quote' &&
          span.block.type !== 'blockquote' &&
          span.block.type !== 'codeBlock' &&
          span.block.type !== 'math' &&
          span.block.type !== 'table' &&
          span.block.type !== 'image' &&
          span.block.type !== 'divider'
        ) {
          continue
        }
        const lineNo = Math.max(1, Math.min(doc.lines, span.fromLine))
        const line = doc.line(lineNo)
        if (line.text.trim().startsWith(`\`\`\`${DEEPTUTOR_BLOCK_FENCE_LANG}`)) {
          continue
        }
        builder.push({
          from: line.from,
          deco: Decoration.line({
            attributes: { 'data-note-block-id': span.block.id },
          }),
        })
      }
      return Decoration.set(
        builder.map(item => item.deco.range(item.from)),
        true
      )
    })
  },
})

export function getBlockIdAtPos(state: EditorState, pos: number): string | null {
  const track = state.field(blockTrackerField, false)
  if (!track || !track.spans.length) return null
  const line = state.doc.lineAt(Math.max(0, Math.min(pos, state.doc.length))).number
  for (const span of track.spans) {
    if (line >= span.fromLine && line <= span.toLine) {
      return span.block.id
    }
  }
  return track.spans[0]?.block.id ?? null
}

export function getSpanForBlockId(
  state: EditorState,
  blockId: string
): ParsedMarkdownBlockSpan | null {
  const track = state.field(blockTrackerField, false)
  if (!track) return null
  return track.spans.find(span => span.block.id === blockId) ?? null
}
