import { copyFile, lstat, mkdir, mkdtemp, readdir, realpath, rename, rm, stat } from 'node:fs/promises';
import path from 'node:path';

// An in-place core switch copies the workspace aside first and puts it back if
// the new core does not start. Both directions have to survive a data folder
// that is a junction or a symlink, and neither may destroy a tree: that is how
// a workspace looked lost in #2721.

/**
 * Copy a workspace tree over an existing one.
 *
 * Reparse points are followed instead of re-created. `fs.cp` decides for itself
 * whether to copy a junction's contents or to recreate the link, and recreating
 * it needs SeCreateSymbolicLinkPrivilege on Windows, which a normal user does
 * not have: that is the EPERM that aborted the upgrade in #2721. Following the
 * link here is deterministic across Node versions, and it also keeps a backup
 * self-contained: it holds the files, not a pointer to the live tree.
 *
 * Writing through the existing paths rather than replacing them is what keeps a
 * user's linked data folder on the drive they chose: files are written into the
 * folder the link points at, and the link itself is never touched.
 */
export async function copyWorkspace(source, destination) {
  await copyTree(source, destination, []);
  return destination;
}

async function copyTree(source, destination, ancestors) {
  // realpath also resolves the links we are writing through, and throws for a
  // dangling one, so an incomplete tree fails the copy instead of succeeding.
  const resolved = await realpath(source);
  // A junction that points back up its own tree must not recurse forever.
  if (ancestors.includes(resolved)) return;
  const chain = [...ancestors, resolved];
  await mkdir(destination, { recursive: true, mode: 0o700 });
  for (const entry of await readdir(resolved, { withFileTypes: true })) {
    const from = path.join(resolved, entry.name);
    const to = path.join(destination, entry.name);
    if (entry.isFile()) {
      await copyFile(from, to);
    } else if (entry.isDirectory() && !entry.isSymbolicLink()) {
      await copyTree(from, to, chain);
    } else if (entry.isSymbolicLink()) {
      // The target, not the link: a backup has to stand on its own. A link may
      // point at a file or a directory, and recursing into a file target made
      // `readdir` throw ENOTDIR — which `snapshotWorkspace` swallows, so the
      // upgrade silently continued without a rollback point. Resolve first.
      const target = await stat(from);
      if (target.isFile()) await copyFile(from, to);
      else if (target.isDirectory()) await copyTree(from, to, chain);
      // Sockets, FIFOs and devices are not workspace content: skip them.
    }
  }
}

/**
 * Back the workspace up before a core switch.
 *
 * Returns the backup path, or `undefined` when there is nothing to back up yet
 * or the copy failed. A backup only protects a rollback; it is never a reason
 * to refuse to start, so the caller logs the failure and keeps going rather
 * than aborting every launch. A partial copy is removed so it can never be
 * restored over the user's own tree, and the path is returned only once the
 * copy finished, so a folder that is not a backup cannot become a restore
 * source.
 */
export async function snapshotWorkspace(source, destination, { warn = () => {} } = {}) {
  try {
    await stat(source);
  } catch (error) {
    // First launch: there is no workspace to roll back to.
    if (error.code === 'ENOENT') return undefined;
    throw error;
  }
  try {
    await copyWorkspace(source, destination);
    return destination;
  } catch (error) {
    // The destination only ever holds what this copy wrote, so it is safe to
    // drop as a whole; nothing in the workspace is touched by it.
    await rm(destination, { recursive: true, force: true, maxRetries: 3 }).catch(() => {});
    await warn(error);
    return undefined;
  }
}

/**
 * Stage the restore on the destination volumes before changing live files.
 * Existing links stay in place. Original entries are moved aside by rename so
 * a failed installation can undo its earlier changes without copying data.
 */
export async function restoreWorkspace(backup, destination) {
  const changes = [];
  await planRestore(backup, destination, changes, []);
  // Links can make two logical paths resolve to overlapping live entries.
  // Refuse that layout before staging or moving either entry.
  const targets = new Set();
  for (const { target } of changes) {
    const key = process.platform === 'win32' ? target.toLowerCase() : target;
    if (targets.has(key)) throw new Error(`Overlapping workspace restore at ${target}`);
    targets.add(key);
  }
  for (const target of targets) {
    for (let parent = path.dirname(target); parent !== path.dirname(parent); parent = path.dirname(parent)) {
      if (targets.has(parent)) throw new Error(`Overlapping workspace restore at ${parent}`);
    }
  }
  const staging = new Map();
  const undo = [];
  let keepStaging = false;
  try {
    for (const [index, change] of changes.entries()) {
      const parent = path.dirname(change.target);
      if (!staging.has(parent)) {
        staging.set(parent, await mkdtemp(path.join(parent, '.restore-')));
      }
      const folder = staging.get(parent);
      change.previous = path.join(folder, `old-${index}`);
      if (!change.source) continue;
      change.staged = path.join(folder, `new-${index}`);
      if (change.directory) await copyWorkspace(change.source, change.staged);
      else await copyFile(change.source, change.staged);
    }
    for (const { target, exists, previous, staged } of changes) {
      if (exists) {
        await rename(target, previous);
        undo.push(() => rename(previous, target));
      }
      if (staged) {
        await rename(staged, target);
        undo.push(() => rename(target, staged));
      }
    }
  } catch (error) {
    const failures = [];
    for (const reverse of undo.reverse()) {
      try { await reverse(); } catch (failure) { failures.push(failure); }
    }
    if (failures.length) {
      keepStaging = true;
      throw new AggregateError(
        [error, ...failures],
        `Workspace restore failed and could not be undone. Recovery files: ${[...staging.values()].join(', ')}`,
      );
    }
    throw error;
  } finally {
    if (!keepStaging) {
      await Promise.allSettled([...staging.values()].map(folder =>
        rm(folder, { recursive: true, force: true, maxRetries: 3 }),
      ));
    }
  }
}

async function planRestore(backup, destination, changes, ancestors) {
  const source = await realpath(backup);
  if (ancestors.includes(source)) return;
  const from = await stat(source);
  if (!from.isDirectory() && !from.isFile()) return;
  const entry = await lstat(destination).catch(error => {
    if (error.code === 'ENOENT') return null;
    throw error;
  });
  const target = entry ? await realpath(destination) : destination;
  const to = entry?.isSymbolicLink() ? await stat(target) : entry;
  const typeChanged = to && (from.isDirectory() ? !to.isDirectory() : !to.isFile());
  // A failed upgrade can replace an ordinary file with a directory or vice
  // versa. Replace that entry as a unit, but never change a link target's type.
  if (typeChanged && (entry.isSymbolicLink() || (!to.isDirectory() && !to.isFile()))) {
    throw new Error(`Workspace restore type conflict at ${destination}`);
  }
  if (!to || from.isFile() || typeChanged) {
    changes.push({ source, target, exists: Boolean(to), directory: from.isDirectory() });
    return;
  }

  const names = new Set(await readdir(source));
  const chain = [...ancestors, source];
  for (const name of names) {
    await planRestore(path.join(source, name), path.join(target, name), changes, chain);
  }
  for (const name of await readdir(target)) {
    // Move extra entries themselves, including links, without walking them.
    if (!names.has(name)) changes.push({ target: path.join(target, name), exists: true });
  }
}
