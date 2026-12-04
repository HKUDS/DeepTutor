import { RangeSet, StateEffect, StateField, type EditorState } from '@codemirror/state'
import { Decoration, EditorView, WidgetType } from '@codemirror/view'
import type { NoteBlock } from '@/lib/notes-api'
import {
  DEEPTUTOR_BLOCK_FENCE_LANG,
  parseDeepTutorBlockJson,
  serializeDeepTutorBlockFence,
} from '../model/document-bridge'
import type { DeepTutorPortalSlot } from '../model/types'

export interface DeepTutorBlockEntry extends DeepTutorPortalSlot {
  from: number
  to: number
}

export const setDeepTutorLiveModeEffect = StateEffect.define<boolean>()

let portalSeq = 0
function nextPortalId(): string {
  portalSeq += 1
  return `dt-portal-${portalSeq}`
}

function createSlotDomNode(blockId: string, portalId: string): HTMLElement {
  const el = document.createElement('div')
  el.className = 'cm-dt-rich-block'
  el.setAttribute('contenteditable', 'false')
  el.setAttribute('data-note-block-id', blockId)
  el.setAttribute('data-dt-portal-id', portalId)
  return el
}

class DeepTutorBlockWidget extends WidgetType {
  constructor(readonly entry: DeepTutorBlockEntry) {
    super()
  }

  override eq(other: DeepTutorBlockWidget): boolean {
    return (
      other.entry.portalId === this.entry.portalId &&
      other.entry.blockId === this.entry.blockId &&
      other.entry.domNode === this.entry.domNode
    )
  }

  override toDOM(): HTMLElement {
    return this.entry.domNode
  }

  override ignoreEvent(): boolean {
    return true
  }
}

function scanDeepTutorBlocks(
  doc: EditorState['doc'],
  previous: DeepTutorBlockEntry[] = []
): DeepTutorBlockEntry[] {
  const prevByBlockId = new Map<string, DeepTutorBlockEntry>()
  for (const item of previous) {
    prevByBlockId.set(item.blockId, item)
  }

  const entries: DeepTutorBlockEntry[] = []
  let lineNo = 1
  const totalLines = doc.lines

  while (lineNo <= totalLines) {
    const line = doc.line(lineNo)
    const openMatch = /^\s*(`{3,}|~{3,})\s*deeptutor-block\s*$/.exec(line.text)
    if (!openMatch) {
      lineNo += 1
      continue
    }

    const fenceChar = openMatch[1][0]
    const fenceLen = openMatch[1].length
    const closeRe = new RegExp(`^\\s*${fenceChar}{${fenceLen},}\\s*$`)

    let endLineNo = lineNo + 1
    while (endLineNo <= totalLines && !closeRe.test(doc.line(endLineNo).text)) {
      endLineNo += 1
    }

    if (endLineNo > totalLines) {
      break
    }

    const from = line.from
    const closeLine = doc.line(endLineNo)
    const to = closeLine.to
    const rawText =
      endLineNo > lineNo + 1
        ? doc.sliceString(doc.line(lineNo + 1).from, doc.line(endLineNo - 1).to)
        : ''
    const parsed = parseDeepTutorBlockJson(rawText)
    const blockId = parsed?.id || `dt-block-${lineNo}`
    const reused = prevByBlockId.get(blockId)
    const portalId = reused?.portalId || nextPortalId()
    const domNode = reused?.domNode || createSlotDomNode(blockId, portalId)
    domNode.setAttribute('data-note-block-id', blockId)
    domNode.setAttribute('data-dt-portal-id', portalId)

    entries.push({
      from,
      to,
      portalId,
      blockId,
      payload: parsed ? (parsed as unknown as Record<string, unknown>) : null,
      rawText,
      domNode,
    })

    lineNo = endLineNo + 1
  }

  return entries
}

export interface DeepTutorFieldState {
  live: boolean
  entries: DeepTutorBlockEntry[]
}

export const deepTutorBlocksField = StateField.define<DeepTutorFieldState>({
  create(state) {
    return {
      live: true,
      entries: scanDeepTutorBlocks(state.doc),
    }
  },
  update(value, tr) {
    let live = value.live
    for (const effect of tr.effects) {
      if (effect.is(setDeepTutorLiveModeEffect)) {
        live = effect.value
      }
    }
    if (tr.docChanged) {
      return {
        live,
        entries: scanDeepTutorBlocks(tr.state.doc, value.entries),
      }
    }
    if (live !== value.live) {
      return {
        live,
        entries: value.entries,
      }
    }
    return value
  },
  provide(field) {
    return [
      EditorView.decorations.compute([field], state => {
        const { live, entries } = state.field(field)
        if (!live || !entries.length) return Decoration.none
        return Decoration.set(
          entries.map(entry =>
            Decoration.replace({
              widget: new DeepTutorBlockWidget(entry),
              block: true,
            }).range(entry.from, entry.to)
          ),
          true
        )
      }),
      EditorView.atomicRanges.of(view => {
        const { live, entries } = view.state.field(field)
        if (!live || !entries.length) return RangeSet.empty
        return RangeSet.of(
          entries.map(entry => Decoration.mark({}).range(entry.from, entry.to)),
          true
        )
      }),
    ]
  },
})

export function getDeepTutorPortalSlots(state: EditorState): DeepTutorPortalSlot[] {
  const field = state.field(deepTutorBlocksField, false)
  if (!field || !field.live) return []
  return field.entries.map(({ portalId, blockId, payload, rawText, domNode }) => ({
    portalId,
    blockId,
    payload,
    rawText,
    domNode,
  }))
}

export function updateDeepTutorBlockInView(
  view: EditorView,
  blockId: string,
  payloadOrBlock: NoteBlock | Record<string, unknown>
): boolean {
  const field = view.state.field(deepTutorBlocksField, false)
  if (!field) return false
  const target = field.entries.find(entry => entry.blockId === blockId)
  if (!target) return false

  const nextBlock: NoteBlock = {
    id: blockId,
    type: String((payloadOrBlock as NoteBlock).type || target.payload?.type || 'paragraph'),
    props:
      (payloadOrBlock as NoteBlock).props &&
      typeof (payloadOrBlock as NoteBlock).props === 'object'
        ? (payloadOrBlock as NoteBlock).props
        : ((target.payload?.props as Record<string, unknown>) || {}),
    ...((payloadOrBlock as NoteBlock).content !== undefined
      ? { content: (payloadOrBlock as NoteBlock).content }
      : target.payload?.content !== undefined
        ? { content: target.payload.content }
        : {}),
    children: Array.isArray((payloadOrBlock as NoteBlock).children)
      ? (payloadOrBlock as NoteBlock).children
      : Array.isArray(target.payload?.children)
        ? (target.payload.children as NoteBlock[])
        : [],
  }

  const nextFence = serializeDeepTutorBlockFence(nextBlock)
  const currentSlice = view.state.doc.sliceString(target.from, target.to)
  if (currentSlice === nextFence) return true

  view.dispatch({
    changes: {
      from: target.from,
      to: target.to,
      insert: nextFence,
    },
  })
  return true
}

export function isDeepTutorFenceLine(text: string): boolean {
  return new RegExp(`^\\s*(\`{3,}|~{3,})\\s*${DEEPTUTOR_BLOCK_FENCE_LANG}\\s*$`).test(text)
}
