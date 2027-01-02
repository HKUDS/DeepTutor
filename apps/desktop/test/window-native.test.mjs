import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { createRequire } from 'node:module';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import { withWin32GuiLock } from './fixtures/win32-native-helpers.mjs';

const require = createRequire(import.meta.url);
const fixture = fileURLToPath(new URL('./fixtures/window-native.mjs', import.meta.url));

async function runNative(home, scenario) {
  return withWin32GuiLock(() => runNativeLocked(home, scenario));
}

async function runNativeLocked(home, scenario) {
  const env = { ...process.env, OPEN_DEEPTUTOR_TEST_HOME: home, WINDOW_TEST_SCENARIO: scenario };
  delete env.ELECTRON_RUN_AS_NODE;
  const child = spawn(require('electron'), [fixture], { env, stdio: ['ignore', 'pipe', 'pipe'] });
  let output = '';
  child.stdout.on('data', chunk => { output += chunk; });
  child.stderr.on('data', chunk => { output += chunk; });
  const timer = setTimeout(() => child.kill(), 20000);
  try {
    const code = await new Promise((resolve, reject) => {
      child.once('error', reject);
      child.once('close', resolve);
    });
    assert.equal(code, 0, `${scenario}: Electron failed or timed out\n${output}`);
  } finally {
    clearTimeout(timer);
  }
  return JSON.parse(await readFile(path.join(home, 'observed.json'), 'utf8'));
}

const scenarios = [
  'normal-close', 'quick-minimized-close', 'maximized-minimized-close',
  'fullscreen-close', 'maximized-fullscreen-close', 'removed-normal', 'removed-minimized', 'removed-maximized',
  'removed-fullscreen', 'metrics-minimized', 'invalid-maximized-string',
  'invalid-maximized-number', 'valid-maximized', 'corrupt-json', 'offscreen-maximized',
];

for (const scenario of scenarios) {
  test(`native Windows window: ${scenario}`, { skip: process.platform !== 'win32', timeout: 50000 }, async t => {
    const home = await mkdtemp(path.join(os.tmpdir(), 'deeptutor-window-'));
    t.after(() => rm(home, { recursive: true, force: true, maxRetries: 5, retryDelay: 100 }));
    const observed = await runNative(home, scenario);
    const saved = JSON.parse(await readFile(path.join(home, 'window-state.json'), 'utf8'));
    for (const key of ['x', 'y', 'width', 'height']) {
      assert.ok(Math.abs(saved[key] - observed.expected[key]) <= 2,
        `${scenario}: saved ${key}=${saved[key]}, expected ${observed.expected[key]}`);
    }
    assert.equal(saved.maximized, observed.expected.maximized, 'saved maximized state');
    await runNative(home, 'reopen');
  });
}
