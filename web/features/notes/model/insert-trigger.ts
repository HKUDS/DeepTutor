import type { Transaction } from '@tiptap/pm/state'

/**
 * Whether typing a trigger here asks for the block menu.
 *
 * "/" is also a division sign, a date separator and a path, so it is a command
 * only where nothing has been written before it in the block. "、" is ordinary
 * punctuation in Chinese and needs the whole block to be empty.
 */
export function opensInsertMenu(tr: Transaction, trigger: string): boolean {
  const { parent, parentOffset } = tr.selection.$from
  if (parent.type.spec.code || parent.type.isInGroup('tableContent')) return false
  if (trigger === '、') return parent.textContent.length === 0
  // A formula or a page link holds no text of its own but is still content.
  return parent.textBetween(0, parentOffset, undefined, '\ufffc').trim() === ''
}
