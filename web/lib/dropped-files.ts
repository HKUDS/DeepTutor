/**
 * Reading a drop that may contain folders.
 *
 * `dataTransfer.files` reports a folder as one unreadable file. Each dropped
 * folder is packed into a ZIP here instead, so it travels as an ordinary
 * attachment. What the folder is (a skill, a homework bundle) is for the
 * assistant to work out; nothing about its contents is judged here.
 */

/** Never part of what the user meant to share, and often huge. */
const IGNORED_FOLDERS = new Set(["node_modules", "__pycache__"]);
const MAX_FOLDER_FILES = 2000;
const MAX_FOLDER_BYTES = 60 * 1024 * 1024;

export interface DroppedFiles {
  files: File[];
  /** Names of folders that held nothing usable or were too large to read. */
  unreadable: string[];
}

function readEntries(
  reader: FileSystemDirectoryReader,
): Promise<FileSystemEntry[]> {
  return new Promise((resolve, reject) => reader.readEntries(resolve, reject));
}

function readFile(entry: FileSystemFileEntry): Promise<File> {
  return new Promise((resolve, reject) => entry.file(resolve, reject));
}

/** Every visible file of a folder by its path, or null when there are too many. */
async function folderContents(
  folder: FileSystemDirectoryEntry,
): Promise<Record<string, Uint8Array> | null> {
  const contents: Record<string, Uint8Array> = {};
  let count = 0;
  let bytes = 0;
  const pending: { entry: FileSystemDirectoryEntry; path: string }[] = [
    { entry: folder, path: folder.name },
  ];
  for (let next = pending.pop(); next; next = pending.pop()) {
    const reader = next.entry.createReader();
    // One call returns at most a hundred entries; an empty batch ends it.
    for (
      let batch = await readEntries(reader);
      batch.length;
      batch = await readEntries(reader)
    ) {
      for (const entry of batch) {
        if (entry.name.startsWith(".")) continue;
        const path = `${next.path}/${entry.name}`;
        if (entry.isDirectory) {
          if (!IGNORED_FOLDERS.has(entry.name))
            pending.push({ entry: entry as FileSystemDirectoryEntry, path });
          continue;
        }
        const file = await readFile(entry as FileSystemFileEntry);
        count += 1;
        bytes += file.size;
        if (count > MAX_FOLDER_FILES || bytes > MAX_FOLDER_BYTES) return null;
        contents[path] = new Uint8Array(await file.arrayBuffer());
      }
    }
  }
  return contents;
}

async function zipFolder(folder: FileSystemDirectoryEntry): Promise<File | null> {
  const contents = await folderContents(folder);
  if (!contents || !Object.keys(contents).length) return null;
  const { zipSync } = await import("fflate");
  return new File([zipSync(contents) as BlobPart], `${folder.name}.zip`, {
    type: "application/zip",
  });
}

export async function readDroppedFiles(data: DataTransfer): Promise<DroppedFiles> {
  // The browser empties `data` once the drop handler yields, so everything is
  // taken from it before the first await.
  const plain = Array.from(data.files);
  const entries = Array.from(data.items ?? [])
    .filter((item) => item.kind === "file")
    .map((item) => ({
      entry: item.webkitGetAsEntry?.() ?? null,
      file: item.getAsFile(),
    }));
  if (!entries.some(({ entry }) => entry?.isDirectory))
    return { files: plain, unreadable: [] };

  const files: File[] = [];
  const unreadable: string[] = [];
  for (const { entry, file } of entries) {
    if (!entry?.isDirectory) {
      if (file) files.push(file);
      continue;
    }
    const zipped = await zipFolder(entry as FileSystemDirectoryEntry).catch(
      () => null,
    );
    if (zipped) files.push(zipped);
    else unreadable.push(entry.name);
  }
  return { files, unreadable };
}
