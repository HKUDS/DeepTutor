import { createExtension, createStore, type ExtensionOptions } from '@blocknote/core'
import { SideMenuExtension, SuggestionMenu } from '@blocknote/core/extensions'
import { closeHistory } from '@tiptap/pm/history'
import { Plugin, PluginKey, Selection, type EditorState, type Transaction } from '@tiptap/pm/state'
import {
  addRowAfter,
  CellSelection,
  goToNextCell,
  isInTable,
  selectedRect,
} from '@tiptap/pm/tables'
import { Decoration, DecorationSet } from '@tiptap/pm/view'

/**
 * From the last cell of a table: append a row and put the caret in its first
 * cell, as one transaction. False, with nothing dispatched, anywhere else, for
 * a selection of cells, and for a table whose cells do not line up.
 */
export function appendRowFromLastCell(
  state: EditorState,
  dispatch?: (tr: Transaction) => void
): boolean {
  const { selection } = state
  if (selection instanceof CellSelection || !selection.$anchor.sameParent(selection.$head))
    return false
  if (!isInTable(state) || goToNextCell(1)(state)) return false
  const { map, table, tableStart, bottom } = selectedRect(state)
  if (map.problems?.length || bottom !== map.height) return false
  if (!dispatch) return true
  return addRowAfter(state, tr => {
    // The new row starts where the table's content ended.
    const row = tr.doc.resolve(tableStart + table.content.size + 1)
    dispatch(tr.setSelection(Selection.near(row, 1)).scrollIntoView())
  })
}

/** Marks the table the caret is in, so the page can name its keys beside it.
 *  View state only: the document, the selection and the focus are untouched. */
export const activeTable = new Plugin({
  key: new PluginKey('note-active-table'),
  props: {
    decorations({ doc, selection: { $head } }) {
      for (let depth = $head.depth; depth > 0; depth--)
        if ($head.node(depth).type.spec.tableRole === 'table')
          return DecorationSet.create(doc, [
            Decoration.node($head.before(depth), $head.after(depth), {
              class: 'dt-note-table-active',
            }),
          ])
      return null
    },
  },
})

/**
 * Keys inside a table: Tab in the last cell adds a row; Alt+F10 opens the
 * table's block menu, which otherwise needs a pointer. The store holds the
 * block whose menu was opened by keyboard.
 */
export const noteTableKeys = createExtension(({ editor }: ExtensionOptions) => {
  const store = createStore<string | null>(null)
  const available = (event: KeyboardEvent) =>
    editor.isEditable &&
    !editor.prosemirrorView.composing &&
    // These keys belong to the input method while it is composing.
    !event.isComposing &&
    event.keyCode !== 229 &&
    !editor.getExtension(SuggestionMenu)?.shown()
  return {
    key: 'note-table-keys',
    store,
    prosemirrorPlugins: [activeTable],
    keyboardShortcuts: {
      Tab: ({ event }: { event: KeyboardEvent }) => {
        if (!available(event)) return false
        const view = editor.prosemirrorView
        // One undo step of its own, apart from the typing before and after.
        const added = appendRowFromLastCell(view.state, tr => view.dispatch(closeHistory(tr)))
        if (added) view.dispatch(closeHistory(view.state.tr))
        return added
      },
      'Alt-F10': ({ event }: { event: KeyboardEvent }) => {
        if (!available(event) || !isInTable(editor.prosemirrorState)) return false
        const menu = editor.getExtension(SideMenuExtension)
        const { block } = editor.getTextCursorPosition()
        const element = editor.domElement?.querySelector(
          `.bn-block-outer[data-id="${CSS.escape(block.id)}"]`
        )
        if (!menu || !element || block.type !== 'table') return false
        store.setState(block.id)
        menu.store.setState({
          show: true,
          referencePos: element.getBoundingClientRect(),
          block,
        })
        menu.freezeMenu()
        return true
      },
    },
  }
})
