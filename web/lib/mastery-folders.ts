/** The folder id that means "not filed anywhere". */
export const UNCATEGORIZED_FOLDER = ''

export interface FolderRef {
  id: string
  name: string
}

export interface FolderGroup<T> extends FolderRef {
  items: T[]
}

/** Folder display order, shared by every list that names folders. */
export function compareFolders(a: FolderRef, b: FolderRef): number {
  return (
    a.name.localeCompare(b.name, undefined, { sensitivity: 'base' }) || a.id.localeCompare(b.id)
  )
}

/**
 * Items under their folders, folders by name and Uncategorized last.
 *
 * `folders` are listed even when nothing is filed in them; an item whose
 * folder is unknown to `folderOf` (null) lands in Uncategorized, which is
 * left out when it would be empty. Items keep their relative order.
 */
export function groupByFolder<T>(
  items: readonly T[],
  folderOf: (item: T) => FolderRef | null,
  folders: readonly FolderRef[] = []
): FolderGroup<T>[] {
  const named = new Map<string, FolderGroup<T>>(
    folders.map(folder => [folder.id, { id: folder.id, name: folder.name, items: [] }])
  )
  const loose: T[] = []
  for (const item of items) {
    const folder = folderOf(item)
    if (!folder || folder.id === UNCATEGORIZED_FOLDER) {
      loose.push(item)
      continue
    }
    let group = named.get(folder.id)
    if (!group) {
      group = { id: folder.id, name: folder.name, items: [] }
      named.set(folder.id, group)
    }
    group.items.push(item)
  }
  const groups = [...named.values()].sort(compareFolders)
  return loose.length ? [...groups, { id: UNCATEGORIZED_FOLDER, name: '', items: loose }] : groups
}
