import assert from 'node:assert/strict';
import { execFile } from 'node:child_process';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';

const exec = promisify(execFile);
const fixture = fileURLToPath(new URL('./fixtures/file-menu-native.mjs', import.meta.url));

async function runNative(scenario, root) {
  const { default: electron } = await import('electron');
  const env = { ...process.env, OPEN_DEEPTUTOR_FILEMENU_TEST_ROOT: root, OPEN_DEEPTUTOR_FILEMENU_TEST_SCENARIO: scenario };
  delete env.ELECTRON_RUN_AS_NODE;
  try {
    await exec(electron, [fixture], { env, timeout: 25_000, maxBuffer: 1024 * 1024 });
  } catch (error) {
    assert.fail(`Native Electron ${scenario} failed:\n${error.stdout ?? ''}\n${error.stderr ?? ''}`);
  }
  return JSON.parse(await readFile(path.join(root, 'observed.json'), 'utf8'));
}

const entry = (items, label) => items.find(item => item.label === label);
const labelsOf = items => items.filter(item => item.type !== 'separator').map(item => item.label);

test('file menu opens from the link URL when the anchor is mounted', {
  skip: process.platform !== 'win32' && 'requires a Windows desktop',
  timeout: 40_000,
}, async t => {
  const root = await mkdtemp(path.join(os.tmpdir(), 'deeptutor-filemenu-'));
  t.after(() => rm(root, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 }));
  const { items } = await runNative('anchor', root);
  assert.deepEqual(labelsOf(items), [
    'fileOpen', 'fileOpenDefaultApp', 'fileOpenWith', 'fileSaveAs',
    'fileCopyPath', 'fileCopyContent', 'fileReveal',
  ]);
  assert.equal(entry(items, 'fileOpen').enabled, true);
  assert.equal(entry(items, 'fileOpenDefaultApp').enabled, true);
  assert.equal(entry(items, 'fileCopyPath').enabled, true);
  assert.equal(entry(items, 'fileReveal').enabled, true);
  assert.deepEqual(entry(items, 'fileOpenWith').submenu.map(sub => sub.label), ['fileOpenBrowser']);
});

test('file menu ignores the unmounted anchor instead of returning early', {
  skip: process.platform !== 'win32' && 'requires a Windows desktop',
  timeout: 40_000,
}, async t => {
  const root = await mkdtemp(path.join(os.tmpdir(), 'deeptutor-filemenu-'));
  t.after(() => rm(root, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 }));
  const { items } = await runNative('detached', root);
  assert.equal(entry(items, 'fileOpen').enabled, false, 'preview needs the anchor');
  assert.equal(entry(items, 'fileOpenDefaultApp').enabled, true);
  assert.equal(entry(items, 'fileSaveAs').enabled, true);
  assert.equal(entry(items, 'fileCopyPath').enabled, true);
  assert.equal(entry(items, 'fileReveal').enabled, true);
});

test('file menu refuses a local path outside the workspace', {
  skip: process.platform !== 'win32' && 'requires a Windows desktop',
  timeout: 40_000,
}, async t => {
  const root = await mkdtemp(path.join(os.tmpdir(), 'deeptutor-filemenu-'));
  t.after(() => rm(root, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 }));
  const { items } = await runNative('outside', root);
  assert.equal(entry(items, 'fileOpen').enabled, true);
  assert.equal(entry(items, 'fileOpenDefaultApp').enabled, false);
  assert.equal(entry(items, 'fileSaveAs').enabled, true);
  assert.equal(entry(items, 'fileCopyPath').enabled, false);
  assert.equal(entry(items, 'fileReveal').enabled, false);
  const last = items[items.length - 1];
  assert.equal(last.label, 'fileNoLocalPath');
  assert.equal(last.enabled, false);
});
