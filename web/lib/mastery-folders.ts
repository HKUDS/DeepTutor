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

export function topicFolders(topic: {
  folders?: readonly { folder_id: string; name: string }[]
  metadata: { folder_id?: string }
  folder_name?: string
}): FolderRef[] {
  if (topic.folders) return topic.folders.map(folder => ({ id: folder.folder_id, name: folder.name }))
  // Existing single-folder responses may still be cached when the client updates.
  return topic.metadata.folder_id
    ? [{ id: topic.metadata.folder_id, name: topic.folder_name ?? '' }]
    : []
}

/** Expand one item into every matching group only at display time. */
export function groupByFolder<T>(
  items: readonly T[],
  foldersOf: (item: T) => readonly FolderRef[],
  folders: readonly FolderRef[] = []
): FolderGroup<T>[] {
  const named = new Map<string, FolderGroup<T>>(
    folders.map(folder => [folder.id, { id: folder.id, name: folder.name, items: [] }])
  )
  const loose: T[] = []
  for (const item of items) {
    const memberships = foldersOf(item)
    if (!memberships.length) loose.push(item)
    for (const folder of memberships) {
      let group = named.get(folder.id)
      if (!group) {
        group = { id: folder.id, name: folder.name, items: [] }
        named.set(folder.id, group)
      }
      group.items.push(item)
    }
  }
  const groups = [...named.values()].sort(compareFolders)
  return loose.length ? [...groups, { id: UNCATEGORIZED_FOLDER, name: '', items: loose }] : groups
}
