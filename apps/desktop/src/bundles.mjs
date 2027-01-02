import { createHash, verify } from 'node:crypto';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { createReadStream } from 'node:fs';
import { readFile, mkdir, mkdtemp, realpath, rename, rm, access, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { pipeline } from 'node:stream/promises';
import { runtimeLayout, systemTar } from './platform.mjs';

const TAR_DIAGNOSTIC_CHARS = 8192;
// Windows refuses to rename a directory while a file inside it is open without
// delete sharing. Antivirus and search indexers hold such handles on the
// executables that were just extracted and release them within moments, so a
// transient EPERM/EBUSY/EACCES from the final move must not fail startup.
const TRANSIENT_RENAME_CODES = new Set(['EPERM', 'EACCES', 'EBUSY']);
const RENAME_RETRY_DELAYS_MS = [100, 250, 500, 1000, 2000, 4000];

/**
 * Move the staging directory into place, retrying briefly while Windows
 * reports a transient sharing or access error. Any other error, or a lock that
 * outlives the retry schedule, is thrown as before.
 */
export async function renameWithRetry(from, to, {
  move = rename, wait = delay => new Promise(resolve => setTimeout(resolve, delay)), delays = RENAME_RETRY_DELAYS_MS,
} = {}) {
  for (let attempt = 0; ; attempt += 1) {
    try {
      await move(from, to);
      return;
    } catch (error) {
      if (!TRANSIENT_RENAME_CODES.has(error?.code) || attempt >= delays.length) throw error;
      await wait(delays[attempt]);
    }
  }
}

export function canonicalManifest(manifest) {
  return JSON.stringify(Object.fromEntries(Object.entries(manifest).filter(([key]) => key !== 'signature').sort(([a], [b]) => a.localeCompare(b))));
}

class InvalidRuntimeSignature extends Error {}

export function verifyManifest(manifest, publicKey, architecture = process.arch, platform = process.platform) {
  if (!manifest || manifest.formatVersion !== 1 || manifest.protocolVersion !== 1
    || manifest.platform !== platform || manifest.arch !== architecture
    || !/^[a-zA-Z0-9][a-zA-Z0-9.+_-]{0,100}$/.test(manifest.runtimeId)
    || !/^[a-zA-Z0-9][a-zA-Z0-9.+_-]*\.tar\.gz$/.test(manifest.archive)
    || !/^[a-f0-9]{64}$/.test(manifest.sha256)) throw new Error('This core bundle is not compatible with this app or this computer');
  if (!verify(null, Buffer.from(canonicalManifest(manifest)), publicKey, Buffer.from(manifest.signature ?? '', 'base64'))) {
    throw new InvalidRuntimeSignature('The core bundle signature is invalid');
  }
  return manifest;
}

/**
 * The installed manifest saved at `file`, or null when it is missing, not
 * valid JSON, or no longer matches the signing key. The caller then reinstalls
 * the runtime from the bundled seed instead of starting from a damaged file.
 */
export async function verifiedInstalledManifest(file, publicKey) {
  let content;
  try { content = await readFile(file, 'utf8'); }
  catch (error) {
    if (error.code === 'ENOENT') return null;
    throw error;
  }
  try { return verifyManifest(JSON.parse(content), publicKey); }
  catch { return null; }
}

function versionParts(value) {
  const match = /^(\d+)(?:\.(\d+))?(?:\.(\d+))?/.exec(String(value ?? ''));
  return match ? match.slice(1).map(part => Number(part ?? 0)) : null;
}

// An installer that overwrites the app ships a newer seed, but the saved runtime
// would otherwise keep winning. Only a strictly newer core replaces it, so a core
// the user installed by hand is never downgraded to an older bundled one.
export function newerRuntime(candidate, current) {
  if (!candidate) return false;
  if (!current) return true;
  if (candidate.runtimeId === current.runtimeId) return false;
  const next = versionParts(candidate.coreVersion);
  const installed = versionParts(current.coreVersion);
  if (!next || !installed) return false;
  for (let index = 0; index < next.length; index += 1) {
    if (next[index] !== installed[index]) return next[index] > installed[index];
  }
  return false;
}

/**
 * Decide what boot() starts from the saved runtime, the bundled seed and the last
 * upgrade transaction. Without a saved runtime the seed is installed as before.
 * An unusable seed never blocks the saved runtime, and a seed whose first start
 * already failed is not tried again.
 */
export function startupRuntime({ saved, seed, transaction, publicKey }) {
  if (!saved) return {};
  let current;
  try { current = verifyManifest(saved, publicKey); }
  catch (error) {
    // A shell with a rotated key can recover only from its own trusted seed.
    if (!(error instanceof InvalidRuntimeSignature) || !seed) throw error;
    verifyManifest(seed, publicKey);
    return { replaceUntrusted: true };
  }
  let bundled = null;
  let seedError;
  if (seed) {
    try { bundled = verifyManifest(seed, publicKey); }
    catch (error) { seedError = error; }
  }
  const failed = Boolean(transaction?.failed) && transaction.candidate?.runtimeId === bundled?.runtimeId;
  return { current, upgrade: newerRuntime(bundled, current) && !failed, seedError };
}

export async function sha256(filename) {
  const hash = createHash('sha256');
  for await (const chunk of createReadStream(filename)) hash.update(chunk);
  return hash.digest('hex');
}

export async function installBundle(manifestFile, root, publicKey, progress = () => {}) {
  const manifest = verifyManifest(JSON.parse(await readFile(manifestFile, 'utf8')), publicKey);
  const destination = path.join(root, 'runtimes', manifest.runtimeId);
  const existing = await verifiedInstalledManifest(path.join(destination, 'installed.json'), publicKey);
  if (existing) {
    if (existing.sha256 !== manifest.sha256 || existing.signature !== manifest.signature) {
      throw new Error('A different core is already installed under this runtime ID; use a new runtime ID');
    }
    try {
      await checkLayout(destination);
      return { manifest, destination };
    } catch (error) { if (error.code !== 'ENOENT') throw error; }
  }
  progress('verifying');
  const archive = path.join(path.dirname(manifestFile), manifest.archive);
  if (await sha256(archive) !== manifest.sha256) throw new Error('The core bundle checksum does not match; download it again');
  await mkdir(path.dirname(destination), { recursive: true, mode: 0o700 });
  const staging = `${destination}.installing`;
  await rm(staging, { recursive: true, force: true });
  await mkdir(staging, { mode: 0o700 });
  try {
    progress('firstLaunch');
    await extractArchive(archive, staging);
    await checkLayout(staging);
    await writeFile(path.join(staging, 'installed.json'), JSON.stringify(manifest, null, 2));
    // Keep the old directory intact until the verified replacement is in place.
    const backup = await mkdtemp(path.join(root, 'runtimes', '.repair-'));
    const previous = path.join(backup, 'previous');
    let moved = false;
    try {
      try {
        await renameWithRetry(destination, previous);
        moved = true;
      } catch (error) { if (error.code !== 'ENOENT') throw error; }
      await renameWithRetry(staging, destination);
    } catch (error) {
      // Leave the backup available if rollback itself fails.
      if (moved) await renameWithRetry(previous, destination);
      await rm(backup, { recursive: true, force: true });
      throw error;
    }
    await rm(backup, { recursive: true, force: true });
    return { manifest, destination };
  } catch (error) {
    await rm(staging, { recursive: true, force: true });
    throw error;
  }
}

async function extractArchive(archive, staging) {
  // bsdtar refuses to extract through a Windows directory symlink. Keep
  // Unicode paths out of its arguments and give it the physical working dir.
  const child = spawn(systemTar(), ['-xzf', '-'], {
    cwd: await realpath(staging), stdio: ['pipe', 'ignore', 'pipe'], timeout: 600000, windowsHide: true,
  });
  // Drain every diagnostic, keeping the first error even if tar repeats it for every entry.
  let diagnostic = '';
  child.stderr.setEncoding('utf8').on('data', chunk => {
    diagnostic += chunk.slice(0, TAR_DIAGNOSTIC_CHARS - diagnostic.length);
  });
  const [result, input] = await Promise.allSettled([
    once(child, 'close'), pipeline(createReadStream(archive), child.stdin),
  ]);
  if (result.status === 'rejected') throw result.reason;
  const [code, signal] = result.value;
  if (code !== 0) {
    const status = signal ?? `exit ${code}`;
    const detail = diagnostic.trim();
    throw new Error(`Core extraction failed (tar ${status})${detail ? `: ${detail}` : ''}`);
  }
  if (input.status === 'rejected') throw input.reason;
}

async function checkLayout(root) {
  const { python, node } = runtimeLayout();
  for (const relative of [python, node, 'core/deeptutor_cli/main.py', 'web/server.js']) {
    await access(path.join(root, relative));
  }
}

export function bundleConfig(destination, runtimeHome, runtimeId) {
  const { python, node } = runtimeLayout();
  return {
    schemaVersion: 1, mode: 'bundled', runtimeId,
    sourcePath: path.join(destination, 'core'),
    pythonPath: path.join(destination, python),
    nodePath: path.join(destination, node),
    webPath: path.join(destination, 'web'), runtimeHome,
  };
}
