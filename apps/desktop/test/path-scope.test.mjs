import assert from 'node:assert/strict';
import path from 'node:path';
import test from 'node:test';
import { withinWorkspace } from '../src/path-scope.mjs';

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
