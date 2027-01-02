import path from 'node:path';
import { homedir } from 'node:os';
import { pathToFileURL } from 'node:url';

// Everything that differs between macOS and Windows at run time lives here;
// build-time differences live in platforms/<target>/.

export const WINDOWS = process.platform === 'win32';
export const LINUX = process.platform === 'linux';

/** Keep bundled runtimes first, then discover host CLIs when launched from Finder. */
export function runtimePath(nodePath, pythonPath) {
  const hostPaths = process.platform === 'darwin'
    ? ['/opt/homebrew/bin', '/usr/local/bin', path.join(homedir(), '.local', 'bin')]
    : [];
  return [...new Set([
    path.dirname(nodePath), path.dirname(pythonPath),
    ...(process.env.PATH ?? '').split(path.delimiter), ...hostPaths,
  ].filter(Boolean))].join(path.delimiter);
}

/**
 * The file URL Chromium reports for `filePath` as a frame's URL. On Windows it
 * upper-cases the drive letter (url/url_canon_fileurl.cc), while pathToFileURL
 * keeps the case the app was launched with, so `d:\...` never matched.
 */
export function frameFileURL(filePath, platform = process.platform) {
  const href = pathToFileURL(filePath, { windows: platform === 'win32' }).href;
  return platform === 'win32' ? href.replace(/^file:\/\/\/([a-z]):/, (_, drive) => `file:///${drive.toUpperCase()}:`) : href;
}

/** Build target folder name for a platform and architecture, e.g. macos-arm64. */
export function targetId(platform = process.platform, arch = process.arch) {
  if (platform === 'win32') return `windows-${arch}`;
  if (platform === 'linux') return `linux-${arch}`;
  return `macos-${arch}`;
}

/** Where Python, Node and npm sit inside a core bundle or a downloaded toolchain. */
export function runtimeLayout(platform = process.platform) {
  return platform === 'win32'
    ? { python: 'python/python.exe', node: 'node/node.exe', npm: 'node/node_modules/npm/bin/npm-cli.js' }
    : { python: 'python/bin/python3', node: 'node/bin/node', npm: 'node/lib/node_modules/npm/bin/npm-cli.js' };
}

/**
 * The client's name, which always precedes the version. `full` is used on the
 * start screen and in About; `short` where space is tight. The web UI keeps
 * the same table in web/lib/version.ts.
 */
const EDITIONS = {
  'macos-arm64': { full: 'Open DeepTutor for MacOS with Apple Silicon', short: 'MacOS (Apple Silicon)' },
  'macos-x64': { full: 'Open DeepTutor for MacOS with Intel Silicon', short: 'MacOS (Intel)' },
  'windows-x64': { full: 'Open DeepTutor for Windows', short: 'Windows' },
  'linux-x64': { full: 'Open DeepTutor for Linux', short: 'Linux (x64)' },
};

export function edition(platform = process.platform, arch = process.arch) {
  return EDITIONS[targetId(platform, arch)]
    ?? (platform === 'win32' ? EDITIONS['windows-x64']
      : platform === 'linux' ? EDITIONS['linux-x64']
      : { full: 'Open DeepTutor for MacOS', short: 'MacOS' });
}

/** The marker the web UI reads from the user agent: OpenDeepTutor/1.7.1 (macOS; arm64). */
export function agentMarker(version, platform = process.platform, arch = process.arch) {
  const name = platform === 'win32' ? 'Windows' : platform === 'linux' ? 'Linux' : 'macOS';
  return `OpenDeepTutor/${version} (${name}; ${arch})`;
}

/** The system tar: bsdtar on both macOS and Windows 10+, which also reads zip. */
export function systemTar() {
  return WINDOWS ? path.join(process.env.SystemRoot ?? 'C:\\Windows', 'System32', 'tar.exe') : '/usr/bin/tar';
}

/** A PATH that holds only operating system tools, so tests prove no developer toolchain is used. */
export function systemPath() {
  if (!WINDOWS) return '/usr/bin:/bin:/usr/sbin:/sbin';
  const root = process.env.SystemRoot ?? 'C:\\Windows';
  return [path.join(root, 'System32'), root, path.join(root, 'System32', 'Wbem')].join(';');
}
