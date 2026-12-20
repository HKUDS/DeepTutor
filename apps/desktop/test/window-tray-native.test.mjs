import assert from 'node:assert/strict';
import { execFile } from 'node:child_process';
import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';

const exec = promisify(execFile);
const fixture = fileURLToPath(new URL('./fixtures/window-tray.mjs', import.meta.url));

test('Windows Preferences, tray and single-instance lifecycle in the desktop shell', {
  skip: process.platform !== 'win32', timeout: 120_000,
}, async t => {
  const home = await mkdtemp(path.join(os.tmpdir(), 'deeptutor-tray-'));
  t.after(() => rm(home, { recursive: true, force: true, maxRetries: 5, retryDelay: 100 }));
  const { default: electron } = await import('electron');
  const file = path.join(home, 'window-tray.json');
  for (const scenario of ['enable', 'reopen', 'session-end', 'unavailable', 'disable', 'off', 'invalid', 'corrupt']) {
    if (scenario === 'invalid') await writeFile(file, '{"closeToTray":"true"}');
    if (scenario === 'corrupt') await writeFile(file, '{');
    const env = { ...process.env, OPEN_DEEPTUTOR_TEST_HOME: home, TRAY_TEST: scenario };
    delete env.ELECTRON_RUN_AS_NODE;
    try {
      await exec(electron, [fixture], { env, timeout: 20_000 });
    } catch (error) {
      assert.fail(`${scenario}: ${error.message}\n${error.stdout}`);
    }
    assert.equal(await readFile(path.join(home, 'completed'), 'utf8'), scenario);
  }
});
