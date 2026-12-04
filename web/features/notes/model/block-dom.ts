export function findNoteBlockElement(container: ParentNode, blockId: string): HTMLElement | null {
  const escaped = CSS.escape(blockId)
  return container.querySelector<HTMLElement>(`[data-note-block-id="${escaped}"]`)
}

export function closestNoteBlockId(target: EventTarget | null): string | null {
  if (!(target instanceof HTMLElement)) return null
  const el = target.closest<HTMLElement>('[data-note-block-id]')
  return el?.dataset.noteBlockId || null
}
