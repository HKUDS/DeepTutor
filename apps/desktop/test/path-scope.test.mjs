import assert from 'node:assert/strict';
import { mkdir, mkdtemp, realpath, rm, symlink, writeFile } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import { localOriginal, withinWorkspace } from '../src/path-scope.mjs';

const root = path.resolve('/workspace');

test('accepts a file inside the workspace', () => {
  assert.equal(withinWorkspace(path.join(root, 'data', 'outputs', 'report.pdf'), root), true);
  assert.equal(withinWorkspace(path.join(root, 'data', 'workspace-items', 'ws_x', 'wsi_y'), root), true);
});

test('rejects a path that escapes the workspace', () => {
  assert.equal(withinWorkspace(path.join(root, '..', 'secret.txt'), root), false);
  assert.equal(withinWorkspace(path.join(root, '..', '..', 'Windows', 'System32', 'calc.exe'), root), false);
});

test('rejects the workspace root itself, relative paths and non-strings', () => {
  assert.equal(withinWorkspace(root, root), false);
  assert.equal(withinWorkspace('data/report.pdf', root), false);
  assert.equal(withinWorkspace('', root), false);
  assert.equal(withinWorkspace(undefined, root), false);
  assert.equal(withinWorkspace(path.join(root, 'data', 'a.pdf'), ''), false);
});

test('rejects a sibling directory sharing the workspace prefix', () => {
  assert.equal(withinWorkspace(`${root}-other${path.sep}a.pdf`, root), false);
});

test('compares Windows paths case-insensitively', () => {
  if (process.platform !== 'win32') return;
  assert.equal(withinWorkspace(path.join(root.toUpperCase(), 'data', 'a.pdf'), root), true);
});

test('only a file in the named physical workspace can be opened', async t => {
  const base = await realpath(await mkdtemp(path.join(os.tmpdir(), 'dt-scope-')));
  t.after(() => rm(base, { recursive: true, force: true }));
  const home = path.join(base, 'runtime');
  const user = path.join(home, 'data', 'user');
  const custom = path.join(base, 'custom');
  const local = path.join(user, 'workspace');
  const settings = path.join(user, 'settings');
  for (const dir of [local, settings, custom]) await mkdir(dir, { recursive: true });
  const id = 'ws_' + 'a'.repeat(32);
  const route = '/files/workspace-items/' + id + '/wsi_' + 'b'.repeat(32);
  await writeFile(path.join(settings, 'content_workspace.json'), JSON.stringify({
    bindings: [{ id, path: custom }],
  }));
  const note = path.join(custom, 'note.txt');
  const privateFile = path.join(settings, 'model_catalog.json');
  const sample = path.join(local, 'sample.txt');
  for (const file of [privateFile, note, sample]) await writeFile(file, 'test');
  assert.equal(await localOriginal(note, home, route), note);
  assert.equal(await localOriginal(note, home, '/files/outputs/a'), '');
  assert.equal(await localOriginal(privateFile, home, route), '');
  assert.equal(await localOriginal(privateFile, home, '/files/outputs/a'), '');
  assert.equal(await localOriginal(sample, home, '/files/outputs/a'), sample);
  const alias = path.join(base, 'home-alias');
  await symlink(home, alias, process.platform === 'win32' ? 'junction' : 'dir');
  const aliasedFile = path.join(alias, path.relative(home, sample));
  assert.equal(await localOriginal(aliasedFile, alias, '/files/outputs/a'), sample);
  await symlink(settings, path.join(custom, 'redirect'), process.platform === 'win32' ? 'junction' : 'dir');
  assert.equal(await localOriginal(path.join(custom, 'redirect', 'model_catalog.json'), home, route), '');
});
