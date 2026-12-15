import assert from 'node:assert/strict';
import { generateKeyPairSync, sign } from 'node:crypto';
import { mkdtemp, mkdir, writeFile } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import { canonicalManifest, installBundle } from '../src/bundles.mjs';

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
  return { root, publicKey, manifestFile };
}

test('a corrupted installed manifest is reinstalled instead of blocking startup', async () => {
  const { root, publicKey, manifestFile } = await fixture({ installed: '{' });
  await assert.rejects(installBundle(manifestFile, root, publicKey), /checksum does not match/);
});

test('a missing installed manifest still reinstalls', async () => {
  const { root, publicKey, manifestFile } = await fixture();
  await assert.rejects(installBundle(manifestFile, root, publicKey), /checksum does not match/);
});

test('a different core under the same runtime id is still rejected', async () => {
  const { root, publicKey, manifestFile } = await fixture({
    installed: JSON.stringify({ ...manifest(), signature: 'b'.repeat(88) }),
  });
  await assert.rejects(installBundle(manifestFile, root, publicKey), /different core is already installed/);
});
