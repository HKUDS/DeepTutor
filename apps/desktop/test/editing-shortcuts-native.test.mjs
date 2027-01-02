import assert from 'node:assert/strict';
import { execFile } from 'node:child_process';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';
import { withWin32GuiLock } from './fixtures/win32-native-helpers.mjs';

const exec = promisify(execFile);
const fixture = fileURLToPath(new URL('./fixtures/editing-shortcuts-native.mjs', import.meta.url));

test('Windows focused editors handle Win32 SendInput shortcuts without an Edit menu', {
  skip: process.platform !== 'win32' && 'requires a Windows desktop',
  timeout: 90_000,
}, async t => {
  const home = await mkdtemp(path.join(os.tmpdir(), 'deeptutor-shortcuts-'));
  t.after(() => rm(home, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 }));

  const { default: electron } = await import('electron');
  const env = { ...process.env, OPEN_DEEPTUTOR_TEST_HOME: home };
  delete env.ELECTRON_RUN_AS_NODE;

  await withWin32GuiLock(async () => {
    try {
      await exec(electron, [fixture], {
        env,
        timeout: 60_000,
        maxBuffer: 1024 * 1024,
      });
    } catch (error) {
      assert.fail(`Native Windows editing shortcuts check failed:\n${error.stdout ?? ''}\n${error.stderr ?? ''}`);
    }
  });

  const report = JSON.parse(await readFile(path.join(home, 'editing-shortcuts-report.json'), 'utf8'));
  t.diagnostic(JSON.stringify(report));

  assert.deepEqual(report.applicationMenuLabels, ['Open DeepTutor', 'Preferences', 'View', 'Core']);
  assert.equal(report.hasEditMenu, false);
  assert.equal(report.isMenuBarVisible, false);
  assert.equal(report.editors.length, 3);
  for (const editor of report.editors) {
    assert.equal(editor.selectAll.selectedText, editor.typed, `${editor.id}: Ctrl+A selection`);
    assert.equal(editor.copy.clipboard, editor.typed, `${editor.id}: Ctrl+C clipboard`);
    assert.equal(editor.cut.text, '', `${editor.id}: Ctrl+X cut clears text`);
    assert.equal(editor.cut.clipboard, editor.typed, `${editor.id}: Ctrl+X clipboard`);
    assert.equal(editor.undoPasteText, '', `${editor.id}: Ctrl+Z undo paste`);
    assert.equal(editor.redoCtrlYText, editor.pasteText, `${editor.id}: Ctrl+Y redo paste`);
    assert.equal(editor.redoCtrlShiftZText, editor.pasteText, `${editor.id}: Ctrl+Shift+Z redo paste`);
  }
  assert.equal(report.titlebarFocusPreservation.contentActiveAfterMouseDown, 'composer');
  assert.equal(report.viewZoomAccelerators.afterCtrlEquals.contentZoomFactor, 1.1);
  assert.equal(report.viewZoomAccelerators.afterCtrlEquals.shellZoomFactor, 1);
  assert.equal(report.viewZoomAccelerators.afterCtrlZero.contentZoomFactor, 1);
});
