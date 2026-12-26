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
