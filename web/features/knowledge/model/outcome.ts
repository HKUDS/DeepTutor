/**
 * The request left, but no usable answer came back. The server keeps working
 * after a disconnect, so the change may have been made, or may still be.
 */
export class OutcomeUnknownError extends Error {
  constructor(options?: ErrorOptions) {
    super("The server did not confirm the result.", options);
    this.name = "OutcomeUnknownError";
  }
}

/** A linked-folder request, with what the list showed before it was sent. */
export type FolderChange =
  | { action: "link"; path: string; knownIds: string[] }
  | { action: "unlink"; path: string; folderId: string }
  | {
      action: "sync";
      path: string;
      folderId: string;
      lastSync: string | null;
    };

/**
 * Whether a fresh list proves the change went through. `false` proves nothing:
 * the server may still be scanning the folder.
 */
export function folderChangeConfirmed(
  change: FolderChange,
  folders: { id: string; path: string; last_sync: string | null }[],
): boolean {
  if (change.action === "unlink")
    return !folders.some((folder) => folder.id === change.folderId);

  if (change.action === "sync") {
    const lastSync = folders.find(
      (folder) => folder.id === change.folderId,
    )?.last_sync;
    return Boolean(lastSync) && lastSync !== change.lastSync;
  }

  const trim = (path: string) => path.replace(/[\\/]+$/, "") || path;
  const asked = trim(change.path);
  // The server stores "~/notes" as an absolute path. Accept that match only
  // for a folder that was not listed before.
  const suffix = /^~[\\/]./.test(asked) ? asked.slice(1) : null;
  return folders.some((folder) => {
    const path = trim(folder.path);
    return (
      path === asked ||
      (suffix !== null &&
        path.endsWith(suffix) &&
        !change.knownIds.includes(folder.id))
    );
  });
}
