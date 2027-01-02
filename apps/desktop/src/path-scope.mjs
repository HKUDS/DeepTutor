import { readFile, realpath, stat } from 'node:fs/promises';
import path from 'node:path';

/**
 * Whether `candidate` is a file path inside `root`.
 *
 * The desktop shell reads an absolute path from the backend's
 * `x-deeptutor-local-file` response header. That header is only trusted to point
 * inside the desktop workspace; anything outside it is treated as "no local
 * original", so shell launch and clipboard actions never act on an arbitrary
 * path supplied by whatever the window happens to be showing.
 */
export function withinWorkspace(candidate, root) {
  if (typeof candidate !== 'string' || typeof root !== 'string') return false;
  if (!path.isAbsolute(candidate) || !path.isAbsolute(root)) return false;
  const relative = path.relative(path.resolve(root), path.resolve(candidate));
  if (!relative) return false;
  return relative !== '..' && !relative.startsWith(`..${path.sep}`) && !path.isAbsolute(relative);
}

// Resolve only the workspace named in the approved file URL. Never accept
// a workspace root from a page or from the file metadata response.
async function registeredRoot(user, id) {
  try {
    const { DatabaseSync } = await import('node:sqlite');
    const db = new DatabaseSync(path.join(user, '.runtime', 'workspaces.sqlite3'), { readOnly: true });
    try {
      const row = db.prepare('SELECT payload FROM workspaces WHERE id = ?').get(id);
      if (row) {
        const entry = JSON.parse(row.payload);
        return entry.workspace_id === id ? entry.path : null;
      }
    } finally { db.close(); }
  } catch { /* Older installations have only the bindings file. */ }
  try {
    const file = path.join(user, 'settings', 'content_workspace.json');
    const settings = JSON.parse(await readFile(file, 'utf8'));
    return settings.bindings?.find(item => item.id === id)?.path;
  } catch { return null; }
}

export async function localOriginal(candidate, runtimeHome, pathname) {
  if (!candidate || !path.isAbsolute(candidate) || !runtimeHome) return '';
  try {
    const user = await realpath(path.join(runtimeHome, 'data', 'user'));
    const file = await realpath(candidate);
    const workspace = path.join(user, 'workspace');
    const id = /^\/files\/workspace-items\/(ws_[a-f0-9]{32})\//.exec(pathname)?.[1];
    const registered = id && await registeredRoot(user, id);
    const root = registered || workspace;
    // Compare physical paths on both sides. Windows may abbreviate TEMP
    // with an 8.3 alias while realpath expands the same directory.
    if (!path.isAbsolute(root)) return '';
    const physical = await realpath(root);
    // The application keeps settings, history and private state next to
    // its content. A link must not turn them into documents.
    if (!withinWorkspace(file, physical)) return '';
    const home = await realpath(runtimeHome);
    if (withinWorkspace(file, home) &&
        !withinWorkspace(file, workspace) &&
        !(registered && withinWorkspace(file, path.join(user, 'workspaces'))) &&
        !(registered && withinWorkspace(file, path.join(user, '.runtime', 'session_workspaces')))) return '';
    if (path.relative(physical, file).split(path.sep).includes('.deeptutor')) return '';
    return (await stat(file)).isFile() ? file : '';
  } catch { return ''; }
}
