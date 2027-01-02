import test from 'node:test';
import assert from 'node:assert/strict';
import { generateKeyPairSync, sign } from 'node:crypto';
import http from 'node:http';
import { mkdtemp, mkdir, writeFile, readFile, rm, symlink } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { execFileSync } from 'node:child_process';
import { localURL, externalURL, validateConfig } from '../src/config.mjs';
import { canonicalManifest, verifyManifest, installBundle, renameWithRetry, sha256, newerRuntime, startupRuntime } from '../src/bundles.mjs';
import { runtimeLayout, systemTar } from '../src/platform.mjs';
import { ProcessGroup, availablePort, probe, waitReady, withinTime } from '../src/processes.mjs';
import { SourceRuntime, stageBundledWeb } from '../src/runtime.mjs';

test('only explicit loopback origins are accepted for attachment', () => {
  assert.equal(localURL('http://127.0.0.1:3782/'), 'http://127.0.0.1:3782');
  for (const url of ['https://example.com', 'http://localhost.attacker.com', 'http://user@localhost:80', 'file:///tmp/test', 'http://localhost/?token=foo']) {
    assert.throws(() => localURL(url));
  }
  assert.equal(externalURL('file:///etc/passwd'), false);
  assert.equal(externalURL('https://deeptutor.info/'), true);
});

test('source data cannot share the checkout', () => {
  const config = { schemaVersion: 1, mode: 'source', sourcePath: '/tmp/core', pythonPath: '/python', nodePath: '/node', runtimeHome: '/tmp/core/data' };
  assert.throws(() => validateConfig(config));
  assert.equal(validateConfig({ ...config, runtimeHome: '/tmp/data' }).runtimeHome, path.resolve('/tmp/data'));
});

test('update signatures bind version, checksum and architecture', () => {
  const { privateKey, publicKey } = generateKeyPairSync('ed25519');
  const manifest = { formatVersion: 1, protocolVersion: 1, platform: process.platform, arch: 'arm64', runtimeId: '1.7.0-test-arm64', archive: 'core.tar.gz', sha256: 'a'.repeat(64) };
  manifest.signature = sign(null, Buffer.from(canonicalManifest(manifest)), privateKey).toString('base64');
  assert.equal(verifyManifest(manifest, publicKey, 'arm64'), manifest);
  assert.throws(() => verifyManifest({ ...manifest, sha256: 'b'.repeat(64) }, publicKey, 'arm64'));
  assert.throws(() => verifyManifest(manifest, publicKey, 'x64'));
  assert.throws(() => verifyManifest({ ...manifest, runtimeId: '../outside' }, publicKey, 'arm64'));
  assert.throws(() => verifyManifest({ ...manifest, archive: '../core.tar.gz' }, publicKey, 'arm64'));
});

test('a newer bundled core replaces the saved one, never an equal or newer one', () => {
  const runtime = (coreVersion, runtimeId = `${coreVersion}-abc-x64`) => ({ coreVersion, runtimeId });
  assert.equal(newerRuntime(runtime('1.7.2'), runtime('1.7.1')), true);
  assert.equal(newerRuntime(runtime('1.10.0'), runtime('1.9.9')), true);
  assert.equal(newerRuntime(runtime('2.0.0'), runtime('1.99.0')), true);
  assert.equal(newerRuntime(runtime('1.7.2'), null), true);
  assert.equal(newerRuntime(runtime('1.7.1'), runtime('1.7.2')), false);
  assert.equal(newerRuntime(runtime('1.7.2', '1.7.2-def-x64'), runtime('1.7.2')), false);
  assert.equal(newerRuntime(runtime('1.7.2'), runtime('1.7.2')), false);
  assert.equal(newerRuntime(runtime('dev'), runtime('1.7.1')), false);
  assert.equal(newerRuntime(null, runtime('1.7.1')), false);
});

test('boot keeps the saved core unless the app ships a newer signed one that has not failed', () => {
  const { privateKey, publicKey } = generateKeyPairSync('ed25519');
  const signed = (coreVersion, runtimeId) => {
    const manifest = { formatVersion: 1, protocolVersion: 1, platform: process.platform, arch: process.arch, runtimeId, coreVersion, archive: 'core.tar.gz', sha256: 'a'.repeat(64) };
    manifest.signature = sign(null, Buffer.from(canonicalManifest(manifest)), privateKey).toString('base64');
    return manifest;
  };
  const saved = signed('1.7.1', '1.7.1-aaa-x64');
  const seed = signed('1.7.2', '1.7.2-bbb-x64');
  assert.deepEqual(startupRuntime({ saved: null, seed, publicKey }), {});
  assert.deepEqual(startupRuntime({ saved, seed, publicKey }), { current: saved, upgrade: true, seedError: undefined });
  assert.equal(startupRuntime({ saved: seed, seed: saved, publicKey }).upgrade, false);
  assert.equal(startupRuntime({ saved, seed: null, publicKey }).upgrade, false);
  const retired = generateKeyPairSync('ed25519');
  const old = { ...saved, signature: sign(null, Buffer.from(canonicalManifest(saved)), retired.privateKey).toString('base64') };
  assert.deepEqual(startupRuntime({ saved: old, seed, publicKey }), { replaceUntrusted: true });
  assert.throws(() => startupRuntime({ saved: old, seed: old, publicKey }), /signature/);
  assert.throws(() => startupRuntime({ saved: old, seed: null, publicKey }), /signature/);
  const tampered = startupRuntime({ saved, seed: { ...seed, coreVersion: '9.0.0' }, publicKey });
  assert.equal(tampered.upgrade, false);
  assert.match(tampered.seedError.message, /signature/);
  const failed = { phase: 'recovered', failed: true, previous: saved, candidate: seed };
  assert.equal(startupRuntime({ saved, seed, transaction: failed, publicKey }).upgrade, false);
  const interrupted = { phase: 'recovered', previous: saved, candidate: seed };
  assert.equal(startupRuntime({ saved, seed, transaction: interrupted, publicKey }).upgrade, true);
  assert.throws(() => startupRuntime({ saved: { ...saved, runtimeId: '../outside' }, seed, publicKey }));
});

test('an installed core is moved into place once a transient Windows lock is released', async () => {
  const waits = [];
  let calls = 0;
  const move = async () => {
    calls += 1;
    if (calls < 3) {
      const code = calls === 1 ? 'EPERM' : 'EBUSY';
      throw Object.assign(new Error(`${code}: operation not permitted, rename`), { code });
    }
  };
  await renameWithRetry('staging', 'destination', { move, wait: async delay => { waits.push(delay); } });
  assert.equal(calls, 3);
  assert.deepEqual(waits, [100, 250]);
});

test('a rename failure that is not a sharing or access error is not retried', async () => {
  const waits = [];
  let calls = 0;
  const move = async () => {
    calls += 1;
    throw Object.assign(new Error('ENOENT: no such file or directory, rename'), { code: 'ENOENT' });
  };
  await assert.rejects(renameWithRetry('staging', 'destination', { move, wait: async delay => { waits.push(delay); } }), { code: 'ENOENT' });
  assert.equal(calls, 1);
  assert.deepEqual(waits, []);
});

test('a rename that stays locked fails with the last error after the retry budget', async () => {
  const waits = [];
  let calls = 0;
  const move = async () => {
    calls += 1;
    throw Object.assign(new Error(`EPERM ${calls}`), { code: 'EPERM' });
  };
  await assert.rejects(renameWithRetry('staging', 'destination', {
    move, wait: async delay => { waits.push(delay); }, delays: [1, 2],
  }), /EPERM 3/);
  assert.equal(calls, 3);
  assert.deepEqual(waits, [1, 2]);
});

test('occupied ports are left alone and an available port is chosen', async t => {
  const server = http.createServer((_req, res) => res.end('ready'));
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  t.after(() => server.close());
  const occupied = server.address().port;
  assert.notEqual(await availablePort(occupied), occupied);
  assert.equal(await probe(`http://127.0.0.1:${occupied}`), true);
});

test('a signed bundle installs into Unicode and relocated data directories', async t => {
  const root = await mkdtemp(path.join(os.tmpdir(), 'DeepTutor 安装 test '));
  t.after(() => rm(root, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 }));
  const source = path.join(root, 'source');
  const seed = path.join(root, 'seed');
  await mkdir(seed, { recursive: true });
  const layout = runtimeLayout();
  for (const relative of [layout.python, layout.node, 'core/deeptutor_cli/main.py', 'web/server.js']) {
    const file = path.join(source, relative);
    await mkdir(path.dirname(file), { recursive: true });
    await writeFile(file, 'test runtime file');
  }
  // Keep tar's arguments ASCII; the regression is in the installer's paths.
  execFileSync(systemTar(), ['-czf', '../seed/core.tar.gz', '.'], { cwd: source });
  const { privateKey, publicKey } = generateKeyPairSync('ed25519');
  const manifest = {
    formatVersion: 1, protocolVersion: 1, platform: process.platform, arch: process.arch,
    runtimeId: 'test-unicode', archive: 'core.tar.gz', sha256: await sha256(path.join(seed, 'core.tar.gz')),
  };
  manifest.signature = sign(null, Buffer.from(canonicalManifest(manifest)), privateKey).toString('base64');
  const manifestFile = path.join(seed, 'runtime.json');
  await writeFile(manifestFile, JSON.stringify(manifest));
  const installed = await installBundle(manifestFile, path.join(root, '用户 data'), publicKey);
  assert.equal(await readFile(path.join(installed.destination, layout.python), 'utf8'), 'test runtime file');
  assert.deepEqual((await installBundle(manifestFile, path.join(root, '用户 data'), publicKey)).manifest, manifest);

  const physicalRoot = path.join(root, 'relocated data');
  const linkedRoot = path.join(root, 'linked data');
  await mkdir(physicalRoot);
  try {
    await symlink(physicalRoot, linkedRoot, 'dir');
  } catch (error) {
    // Creating directory symlinks requires a privilege on some Windows hosts.
    if (process.platform !== 'win32' || error.code !== 'EPERM') throw error;
    // A junction also passes on the unpatched installer, so this fallback only checks data directory relocation.
    await symlink(physicalRoot, linkedRoot, 'junction');
  }
  const relocated = await installBundle(manifestFile, linkedRoot, publicKey);
  assert.equal(await readFile(path.join(relocated.destination, layout.python), 'utf8'), 'test runtime file');
  const installedManifest = path.join(physicalRoot, 'runtimes', manifest.runtimeId, 'installed.json');
  assert.deepEqual(JSON.parse(await readFile(installedManifest, 'utf8')), manifest);
});

test('a failed extraction reports the tar diagnostic and cleans up staging', async t => {
  const root = await mkdtemp(path.join(os.tmpdir(), 'DeepTutor tar test '));
  t.after(() => rm(root, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 }));
  const archive = path.join(root, 'core.tar.gz');
  await writeFile(archive, 'incomplete archive');
  const { privateKey, publicKey } = generateKeyPairSync('ed25519');
  const manifest = {
    formatVersion: 1, protocolVersion: 1, platform: process.platform, arch: process.arch,
    runtimeId: 'incomplete-core', archive: 'core.tar.gz', sha256: await sha256(archive),
  };
  manifest.signature = sign(null, Buffer.from(canonicalManifest(manifest)), privateKey).toString('base64');
  const manifestFile = path.join(root, 'runtime.json');
  await writeFile(manifestFile, JSON.stringify(manifest));
  await assert.rejects(installBundle(manifestFile, root, publicKey), /Core extraction failed \(tar exit \d+\): \S/);
  await assert.rejects(readFile(path.join(root, 'runtimes', 'incomplete-core.installing')), { code: 'ENOENT' });
});

test('stopping attach mode never stops the attached server', async t => {
  const server = http.createServer((_req, res) => res.end('ready'));
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  t.after(() => server.close());
  const url = `http://127.0.0.1:${server.address().port}`;
  const runtime = new SourceRuntime();
  await runtime.start({ schemaVersion: 1, mode: 'attach', url }, '/unused');
  assert.equal(runtime.state.phase, 'ready');
  await runtime.stop();
  assert.equal(await probe(url), true);
});

test('process owner terminates a real child and rejects nonzero commands', async () => {
  const group = new ProcessGroup();
  await assert.rejects(group.run(process.execPath, ['-e', 'process.exit(7)']), /7/);
  const port = await availablePort();
  const child = group.spawn(process.execPath, ['-e', `require('http').createServer((q,s)=>s.end('ok')).listen(${port},'127.0.0.1')`]);
  await waitReady(`http://127.0.0.1:${port}`, { timeout: 5000 });
  await group.stop();
  assert.equal(group.alive(child), false);
  assert.equal(await probe(`http://127.0.0.1:${port}`), false);
});

test('readiness polling can be cancelled', async () => {
  const controller = new AbortController();
  controller.abort();
  await assert.rejects(waitReady('http://127.0.0.1:1', { signal: controller.signal }), /abort/i);
});

test('Windows lets an owned backend finish shutdown when its control pipe closes', { skip: process.platform !== 'win32' }, async t => {
  const group = new ProcessGroup();
  t.after(() => group.stop());
  const port = await availablePort();
  const child = group.spawn(process.execPath, ['-e', `
    const server = require('http').createServer((_req, res) => res.end('ok'));
    server.listen(${port}, '127.0.0.1');
    process.stdin.resume();
    process.stdin.once('end', () => server.close(() => process.exit(0)));
  `], { stopOnStdinClose: true });
  await waitReady(`http://127.0.0.1:${port}`, { timeout: 5000, alive: () => group.alive(child) });
  await group.stop();
  assert.equal((await child.done).code, 0);
  assert.equal(await probe(`http://127.0.0.1:${port}`), false);
});

test('Windows terminates an owned backend that ignores the closed control pipe', { skip: process.platform !== 'win32' }, async t => {
  let output = '';
  const group = new ProcessGroup(chunk => { output += chunk; });
  t.after(() => group.stop());
  const port = await availablePort();
  const child = group.spawn(process.execPath, ['-e', `
    require('http').createServer((_req, res) => res.end('ok')).listen(${port}, '127.0.0.1');
    process.stdin.resume();
    process.stdin.once('end', () => console.log('shutdown request received'));
  `], { stopOnStdinClose: true });
  await waitReady(`http://127.0.0.1:${port}`, { timeout: 5000 });
  await group.stop();
  assert.match(output, /shutdown request received/);
  assert.equal(group.alive(child), false);
  assert.equal(await probe(`http://127.0.0.1:${port}`), false);
});

test('a page load that never settles fails after its deadline', async () => {
  const stuck = new Promise(() => {});
  await assert.rejects(withinTime(stuck, 20, 'page did not load'), /page did not load/);
  assert.equal(await withinTime(Promise.resolve('loaded'), 1000, 'unused'), 'loaded');
  // A load that fails after the deadline has already been reported must not surface as unhandled.
  let late;
  const failing = new Promise((_, reject) => { late = reject; });
  await assert.rejects(withinTime(failing, 20, 'page did not load'), /page did not load/);
  late(new Error('ERR_FAILED'));
  await new Promise(resolve => setImmediate(resolve));
});

test('bundled initialization and backend ignore user-site Python packages', async t => {
  const root = await mkdtemp(path.join(os.tmpdir(), 'Open DeepTutor test '));
  t.after(() => rm(root, { recursive: true, force: true }));
  const sourcePath = path.join(root, 'core');
  const webPath = path.join(root, 'web');
  await mkdir(path.join(sourcePath, 'deeptutor_cli'), { recursive: true });
  await writeFile(path.join(sourcePath, 'deeptutor_cli/main.py'), '');
  await mkdir(path.join(webPath, '.next'), { recursive: true });
  await writeFile(path.join(webPath, 'server.js'), '');

  const runtime = new SourceRuntime();
  const calls = [];
  runtime.group.run = async (_command, args) => { calls.push(args); };
  runtime.group.spawn = (_command, args) => {
    calls.push(args);
    throw new Error('stop before launching the backend');
  };
  await runtime.start({
    schemaVersion: 1, mode: 'bundled', sourcePath, webPath,
    pythonPath: process.execPath, nodePath: process.execPath, runtimeHome: path.join(root, 'data'),
  }, path.join(root, 'cache'));

  assert.deepEqual(calls.map(args => args.slice(0, 4)), [
    ['-s', '-m', 'deeptutor_cli.main', 'init'],
    ['-s', '-m', 'deeptutor_cli.main', 'serve'],
  ]);
});

test('public placeholders are patched in a cache, preserving immutable bundle', async t => {
  const root = await mkdtemp(path.join(os.tmpdir(), 'Open DeepTutor test '));
  t.after(() => rm(root, { recursive: true, force: true }));
  const source = path.join(root, 'source');
  await mkdir(path.join(source, '.next/static'), { recursive: true });
  const contents = '__NEXT_PUBLIC_API_BASE_PLACEHOLDER__ __NEXT_PUBLIC_AUTH_ENABLED_PLACEHOLDER__';
  await writeFile(path.join(source, 'server.js'), contents);
  await writeFile(path.join(source, '.next/static/client.js'), contents);
  const cache = await stageBundledWeb(source, path.join(root, 'cache'), 'http://127.0.0.1:1001', 'false');
  assert.equal(await readFile(path.join(cache, 'server.js'), 'utf8'), 'http://127.0.0.1:1001 false');
  assert.equal(await readFile(path.join(source, 'server.js'), 'utf8'), contents);
  await stageBundledWeb(source, path.join(root, 'cache'), 'http://127.0.0.1:1002', 'true');
  assert.equal(await readFile(path.join(cache, '.next/static/client.js'), 'utf8'), 'http://127.0.0.1:1002 true');
});

test('stopping attach mode during an in-flight probe keeps the runtime stopped', async t => {
  let requestReceived;
  const receiving = new Promise(resolve => { requestReceived = resolve; });
  let finish;
  const server = http.createServer((_req, response) => {
    finish = () => response.end('ready');
    requestReceived();
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  t.after(() => { server.closeAllConnections(); server.close(); });
  const url = `http://127.0.0.1:${server.address().port}`;
  const runtime = new SourceRuntime();
  const started = runtime.start({ schemaVersion: 1, mode: 'attach', url }, '/unused');
  await receiving;
  await runtime.stop();
  finish();
  await started;
  assert.equal(runtime.state.phase, 'stopped');
});
