import test from 'node:test';
import assert from 'node:assert/strict';
import { generateKeyPairSync, sign } from 'node:crypto';
import { readdir } from 'node:fs/promises';
import { agentMarker, edition, frameFileURL, runtimeLayout, runtimePath, targetId } from '../src/platform.mjs';
import { canonicalManifest, verifyManifest } from '../src/bundles.mjs';

test('each build target is named in full and in short', () => {
  assert.deepEqual(edition('darwin', 'arm64'), { full: 'Open DeepTutor for MacOS with Apple Silicon', short: 'MacOS (Apple Silicon)' });
  assert.deepEqual(edition('darwin', 'x64'), { full: 'Open DeepTutor for MacOS with Intel Silicon', short: 'MacOS (Intel)' });
  assert.deepEqual(edition('win32', 'x64'), { full: 'Open DeepTutor for Windows', short: 'Windows' });
  assert.deepEqual(edition('linux', 'x64'), { full: 'Open DeepTutor for Linux', short: 'Linux (x64)' });
});

test('the user agent marker carries platform and architecture for the web UI', () => {
  assert.equal(agentMarker('1.7.1', 'darwin', 'x64'), 'OpenDeepTutor/1.7.1 (macOS; x64)');
  assert.equal(agentMarker('1.7.1', 'win32', 'x64'), 'OpenDeepTutor/1.7.1 (Windows; x64)');
  assert.equal(agentMarker('1.7.1', 'linux', 'x64'), 'OpenDeepTutor/1.7.1 (Linux; x64)');
});

test('every platform folder is a known target with a runtime layout', async () => {
  const folders = (await readdir(new URL('../platforms', import.meta.url), { withFileTypes: true }))
    .filter(entry => entry.isDirectory()).map(entry => entry.name).sort();
  assert.deepEqual(folders, ['linux-x64', 'macos-arm64', 'macos-x64', 'windows-x64']);
  for (const folder of folders) {
    const { default: target } = await import(`../platforms/${folder}/target.mjs`);
    assert.equal(targetId(target.platform, target.arch), folder);
    assert.match(target.node.sha256, /^[a-f0-9]{64}$/);
  }
  assert.equal(runtimeLayout('win32').python, 'python/python.exe');
  assert.equal(runtimeLayout('darwin').node, 'node/bin/node');
  assert.equal(runtimeLayout('linux').node, 'node/bin/node');
});

test('a core bundle only installs on the platform it was built for', () => {
  const { privateKey, publicKey } = generateKeyPairSync('ed25519');
  const manifest = { formatVersion: 1, protocolVersion: 1, platform: 'win32', arch: 'x64', runtimeId: '1.7.1-test-x64', archive: 'core.tar.gz', sha256: 'a'.repeat(64) };
  manifest.signature = sign(null, Buffer.from(canonicalManifest(manifest)), privateKey).toString('base64');
  assert.equal(verifyManifest(manifest, publicKey, 'x64', 'win32'), manifest);
  assert.throws(() => verifyManifest(manifest, publicKey, 'x64', 'darwin'), /not compatible/);
});


test('Finder launch discovers host CLI paths after the bundled runtimes', () => {
  const delimiter = process.platform === 'win32' ? ';' : ':';
  const paths = runtimePath('/bundle/node/node', '/bundle/python/python').split(delimiter);
  assert.deepEqual(paths.slice(0, 2), ['/bundle/node', '/bundle/python']);
  assert.equal(paths.length, new Set(paths).size);
  if (process.platform === 'darwin') {
    assert.ok(paths.includes('/opt/homebrew/bin'));
    assert.ok(paths.includes('/usr/local/bin'));
    assert.ok(paths.some(p => p.endsWith('/.local/bin')));
  }
});

test('the shell URL matches the frame URL Chromium reports for a lowercase drive', () => {
  // Chromium upper-cases the drive letter of a Windows file URL; Node keeps the launch case.
  assert.equal(frameFileURL('d:\\Apps\\Open DeepTutor\\src\\index.html', 'win32'), 'file:///D:/Apps/Open%20DeepTutor/src/index.html');
  assert.equal(frameFileURL('C:\\Apps\\src\\index.html', 'win32'), 'file:///C:/Apps/src/index.html');
  assert.equal(frameFileURL('\\\\server\\share\\src\\index.html', 'win32'), 'file://server/share/src/index.html');
  assert.equal(frameFileURL('/Applications/d:/src/index.html', 'darwin'), 'file:///Applications/d:/src/index.html');
});
