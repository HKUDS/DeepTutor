import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { generateKeyPairSync, sign } from 'node:crypto';
import { cp, mkdtemp, mkdir, readFile, writeFile } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import { runInNewContext } from 'node:vm';
import { canonicalManifest, installBundle, sha256, startupRuntime, verifiedInstalledManifest } from '../src/bundles.mjs';
import { runtimeLayout, systemTar } from '../src/platform.mjs';

function manifest(overrides = {}) {
  return {
    formatVersion: 1,
    protocolVersion: 1,
    platform: process.platform,
    arch: process.arch,
    runtimeId: 'test-runtime',
    archive: 'test-runtime.tar.gz',
    sha256: 'a'.repeat(64),
    coreVersion: '9.9.9',
    ...overrides,
  };
}

async function fixture({ installed } = {}) {
  const root = await mkdtemp(path.join(os.tmpdir(), 'dt-installed-'));
  const { privateKey, publicKey } = generateKeyPairSync('ed25519');
  const body = manifest();
  const signed = {
    ...body,
    signature: sign(null, Buffer.from(canonicalManifest(body)), privateKey).toString('base64'),
  };
  const manifestFile = path.join(root, 'runtime.json');
  await writeFile(manifestFile, JSON.stringify(signed, null, 2));
  // A stand-in archive: the checksum check fails before extraction is attempted.
  await writeFile(path.join(root, body.archive), 'not a real archive');
  if (installed !== undefined) {
    const destination = path.join(root, 'runtimes', body.runtimeId);
    await mkdir(destination, { recursive: true });
    await writeFile(path.join(destination, 'installed.json'), installed);
  }
  return { root, publicKey, privateKey, manifestFile };
}

async function realBundle({ installed } = {}) {
  const root = await mkdtemp(path.join(os.tmpdir(), 'dt-installed-'));
  const { privateKey, publicKey } = generateKeyPairSync('ed25519');
  const payload = path.join(root, 'payload');
  for (const relative of [runtimeLayout().python, runtimeLayout().node, 'core/deeptutor_cli/main.py', 'web/server.js']) {
    const file = path.join(payload, relative);
    await mkdir(path.dirname(file), { recursive: true });
    await writeFile(file, 'x');
  }
  const archive = path.join(root, 'test-runtime.tar.gz');
  execFileSync(systemTar(), ['-czf', archive, '-C', payload, '.']);
  const body = manifest({ sha256: await sha256(archive) });
  const signed = {
    ...body,
    signature: sign(null, Buffer.from(canonicalManifest(body)), privateKey).toString('base64'),
  };
  const manifestFile = path.join(root, 'runtime.json');
  await writeFile(manifestFile, JSON.stringify(signed, null, 2));
  if (installed !== undefined) {
    const destination = path.join(root, 'runtimes', body.runtimeId);
    await mkdir(destination, { recursive: true });
    await writeFile(path.join(destination, 'installed.json'), installed);
    await writeFile(path.join(destination, 'stale.txt'), 'stale');
  }
  return { root, publicKey, manifestFile, signed, payload };
}

test('a corrupted installed manifest is reinstalled instead of blocking startup', async () => {
  const { root, publicKey, manifestFile } = await fixture({ installed: '{' });
  await assert.rejects(installBundle(manifestFile, root, publicKey), /checksum does not match/);
});

test('a missing installed manifest still reinstalls', async () => {
  const { root, publicKey, manifestFile } = await fixture();
  await assert.rejects(installBundle(manifestFile, root, publicKey), /checksum does not match/);
});

for (const installed of ['null', '{}', JSON.stringify({ ...manifest(), signature: 'A'.repeat(88) })]) {
  test(`invalid installed metadata can be repaired: ${installed.slice(0, 12)}`, async () => {
    const { root, publicKey, manifestFile, signed } = await realBundle({ installed });
    const { destination } = await installBundle(manifestFile, root, publicKey);
    assert.deepEqual(await verifiedInstalledManifest(path.join(destination, 'installed.json'), publicKey), signed);
  });
}

test('a different verified core under the same runtime id is still rejected', async () => {
  const { root, publicKey, privateKey, manifestFile } = await fixture({ installed: '{}' });
  const body = manifest({ sha256: 'b'.repeat(64) });
  const signature = sign(null, Buffer.from(canonicalManifest(body)), privateKey).toString('base64');
  await writeFile(path.join(root, 'runtimes', body.runtimeId, 'installed.json'), JSON.stringify({ ...body, signature }));
  await assert.rejects(installBundle(manifestFile, root, publicKey), /different core is already installed/);
});

test('a corrupted installed manifest is replaced by the verified bundle', async () => {
  const { root, publicKey, manifestFile, signed } = await realBundle({ installed: '{' });
  const destination = path.join(root, 'runtimes', signed.runtimeId);
  const result = await installBundle(manifestFile, root, publicKey);
  assert.equal(result.destination, destination);
  assert.deepEqual(JSON.parse(await readFile(path.join(destination, 'installed.json'), 'utf8')), signed);
  await assert.rejects(readFile(path.join(destination, 'stale.txt')), { code: 'ENOENT' });
  assert.equal(await readFile(path.join(destination, runtimeLayout().python), 'utf8'), 'x');
});

test('a missing installed manifest in an existing runtime directory is reinstalled', async () => {
  const { root, publicKey, manifestFile, signed } = await realBundle();
  const destination = path.join(root, 'runtimes', signed.runtimeId);
  await mkdir(destination, { recursive: true });
  await writeFile(path.join(destination, 'stale.txt'), 'stale');
  const result = await installBundle(manifestFile, root, publicKey);
  assert.equal(result.destination, destination);
  assert.deepEqual(JSON.parse(await readFile(path.join(destination, 'installed.json'), 'utf8')), signed);
  await assert.rejects(readFile(path.join(destination, 'stale.txt')), { code: 'ENOENT' });
});

test('an intact install is left alone', async () => {
  const { root, publicKey, manifestFile, signed, payload } = await realBundle({ installed: '{}' });
  const destination = path.join(root, 'runtimes', signed.runtimeId);
  await cp(payload, destination, { recursive: true });
  await writeFile(path.join(destination, 'installed.json'), JSON.stringify(signed, null, 2));
  const result = await installBundle(manifestFile, root, publicKey);
  assert.equal(result.destination, destination);
  assert.equal(await readFile(path.join(destination, 'stale.txt'), 'utf8'), 'stale');
});

test('verifiedInstalledManifest treats damaged, missing or unsigned files as not installed', async () => {
  const { root, publicKey, signed } = await realBundle();
  const file = path.join(root, 'installed.json');
  assert.equal(await verifiedInstalledManifest(file, publicKey), null);
  await writeFile(file, '{');
  assert.equal(await verifiedInstalledManifest(file, publicKey), null);
  await writeFile(file, JSON.stringify(signed));
  assert.deepEqual(await verifiedInstalledManifest(file, publicKey), signed);
  await writeFile(file, JSON.stringify({ ...signed, signature: 'A'.repeat(88) }));
  assert.equal(await verifiedInstalledManifest(file, publicKey), null);
});

test('a damaged newer manual core takes the backup path before starting the older seed', async t => {
  const { root, publicKey, privateKey, manifestFile } = await fixture();
  const saved = JSON.parse(await readFile(manifestFile, 'utf8'));
  const body = manifest({ coreVersion: '1.0.0', runtimeId: 'seed' });
  const bundled = { ...body, signature: sign(null, Buffer.from(canonicalManifest(body)), privateKey).toString('base64') };
  const main = await readFile(new URL('../src/main.mjs', import.meta.url), 'utf8');
  const functions = [...main.matchAll(/^async function (startupManifest|boot)\([^]*?^\}/gm)]
    .map(match => match[0]).join('\n');
  const installed = path.join(root, 'runtimes', saved.runtimeId, 'installed.json');
  await mkdir(path.dirname(installed), { recursive: true });
  for (const damaged of [undefined, 'null', '{', JSON.stringify({ ...saved, signature: 'AA==' })]) {
    if (damaged !== undefined) await writeFile(installed, damaged);
    const events = [];
    await runInNewContext(`${functions}\nboot()`, {
      userRoot: root, runtimeHome: path.join(root, 'workspace'), path, mkdir,
      activeFile: 'active', seed: 'seed', transactionFile: 'transaction', publicKey,
      async readJSON(file) { return { active: saved, seed: bundled }[file]; },
      startupRuntime, verifiedInstalledManifest,
      busy: false, quitting: false, active: null, status() {}, stopWorker() {}, recoverInterruptedUpgrade() {},
      installBundle: async file => { assert.equal(file, 'seed'); return { manifest: bundled }; },
      cp: async () => events.push('backup'),
      writeJSON: async (file, value) => { assert.equal(file, 'transaction'); assert.ok(value.backup); events.push(value.phase); },
      launchRuntime: async () => events.push('launch'),
      watchInterface() {}, refreshInterface() {}, openAndActivate() {},
      logStartupFailure(error) { throw error; },
    });
    assert.deepEqual(events, ['backup', 'testing', 'launch']);
  }
});
