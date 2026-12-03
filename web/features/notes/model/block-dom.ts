export function findNoteBlockElement(container: ParentNode, blockId: string): HTMLElement | null {
  const escaped = CSS.escape(blockId)
  return container.querySelector<HTMLElement>(
    `[data-note-block-id="${escaped}"], .bn-block-outer[data-id="${escaped}"]`
  )
}

export function closestNoteBlockId(target: EventTarget | null): string | null {
  if (!(target instanceof HTMLElement)) return null
  const el = target.closest<HTMLElement>('[data-note-block-id], .bn-block-outer[data-id]')
  return el?.dataset.noteBlockId || el?.dataset.id || null
}

/** Where a block's first line sits, relative to the editor container. */
export function blockLineCenter(container: HTMLElement, blockId: string): number | null {
  const outer = findNoteBlockElement(container, blockId)
  if (!outer) return null
  const base = container.getBoundingClientRect().top
  const bnContent = outer.querySelector<HTMLElement>('.bn-block-content')
  if (bnContent) {
    const inline = bnContent.querySelector<HTMLElement>('.bn-inline-content')
    if (inline) {
      const style = getComputedStyle(inline)
      const line = parseFloat(style.lineHeight) || parseFloat(style.fontSize) * 1.5
      return inline.getBoundingClientRect().top - base + line / 2
    }
    return bnContent.getBoundingClientRect().top - base + 22
  }
  if (
    outer.classList.contains('dt-note-rich-card') ||
    outer.classList.contains('mu-deeptutor-block')
  ) {
    return outer.getBoundingClientRect().top - base + 22
  }
  const inline =
    outer.querySelector<HTMLElement>(
      '.mu-paragraph-content, .mu-atxheading-content, .mu-heading-content'
    ) || outer
  const style = getComputedStyle(inline)
  const line = parseFloat(style.lineHeight) || parseFloat(style.fontSize) * 1.5
  return inline.getBoundingClientRect().top - base + line / 2
}
