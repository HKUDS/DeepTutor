import assert from 'node:assert/strict';
import { app, BrowserWindow, screen } from 'electron';
import { readFile, writeFile } from 'node:fs/promises';
import { once } from 'node:events';
import { registerHooks } from 'node:module';
import path from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';

const home = process.env.OPEN_DEEPTUTOR_TEST_HOME;
const scenario = process.env.WINDOW_TEST_SCENARIO;
assert.ok(home && scenario, 'Run this fixture through window-native.test.mjs');
app.setPath('userData', home);
const mainURL = new URL('../../src/main.mjs', import.meta.url).href;
registerHooks({
  resolve(specifier, context, nextResolve) {
    if (context.parentURL === mainURL && specifier === './bundles.mjs') {
      return { url: new URL('./window-runtime.mjs', import.meta.url).href, shortCircuit: true };
    }
    return nextResolve(specifier, context);
  },
});

const transitions = [];
app.on('browser-window-created', (_event, window) => {
  window.webContents.setBackgroundThrottling(false);
  for (const event of ['minimize', 'restore', 'maximize', 'unmaximize', 'enter-full-screen', 'leave-full-screen', 'move', 'resize']) {
    window.on(event, () => {
      transitions.push({ event, bounds: window.getBounds(), normal: window.getNormalBounds(),
        minimized: window.isMinimized(), maximized: window.isMaximized(), fullscreen: window.isFullScreen() });
    });
  }
});

async function until(predicate, description) {
  const deadline = Date.now() + 4000;
  while (!predicate()) {
    assert.ok(Date.now() < deadline, `Timed out: ${description}`);
    await delay(10);
  }
}

function assertBounds(actual, expected) {
  for (const key of ['x', 'y', 'width', 'height']) {
    assert.ok(Math.abs(actual[key] - expected[key]) <= 2,
      `${key}: actual ${actual[key]}, expected ${expected[key]}`);
  }
}

async function run() {
  console.log(`${scenario}: waiting for Electron ready`);
  await app.whenReady();
  const display = screen.getPrimaryDisplay();
  const area = display.workArea;
  const width = Math.min(1000, Math.max(820, area.width - 40), area.width);
  const height = Math.min(700, Math.max(560, area.height - 40), area.height);
  const initial = {
    x: area.x + Math.min(20, area.width - width), y: area.y + Math.min(20, area.height - height),
    width, height, maximized: false,
  };
  if (scenario.startsWith('removed-') || scenario === 'metrics-minimized' || scenario === 'offscreen-maximized') {
    screen.getAllDisplays = () => [display];
    screen.getDisplayMatching = () => display;
  }
  const stateFile = path.join(home, 'window-state.json');
  if (scenario !== 'reopen') {
    const saved = { ...initial };
    if (scenario === 'invalid-maximized-string') saved.maximized = 'false';
    if (scenario === 'invalid-maximized-number') saved.maximized = 1;
    if (scenario === 'valid-maximized') saved.maximized = true;
    if (scenario === 'offscreen-maximized') { saved.x = area.x + area.width + 200; saved.maximized = true; }
    await writeFile(stateFile, scenario === 'corrupt-json' ? '{broken' : JSON.stringify(saved));
  }
  const readyWindow = new Promise(resolve => app.once('browser-window-created', (_event, window) => {
    console.log(`${scenario}: native window created`);
    resolve(Promise.all([
      once(window, 'ready-to-show').then(() => console.log(`${scenario}: ready-to-show`)),
      once(window.webContents, 'did-finish-load').then(() => console.log(`${scenario}: shell loaded`)),
    ]).then(() => window));
  }));
  await import(mainURL);
  console.log(`${scenario}: main module loaded`);
  const window = await readyWindow;
  assert.ok(window instanceof BrowserWindow);
  let expected;

  if (scenario === 'reopen') {
    ({ expected } = JSON.parse(await readFile(path.join(home, 'observed.json'), 'utf8')));
    assertBounds(window.getNormalBounds(), expected);
    assert.equal(window.isMaximized(), expected.maximized, 'cold-start maximized state');
  } else if (scenario.startsWith('invalid-maximized') || scenario === 'valid-maximized') {
    assert.equal(window.isMaximized(), scenario === 'valid-maximized', 'only boolean true may maximize');
    expected = { ...initial, maximized: scenario === 'valid-maximized' };
  } else if (scenario === 'corrupt-json' || scenario === 'offscreen-maximized') {
    const bounds = window.getNormalBounds();
    assert.ok(bounds.x >= area.x - 2 && bounds.y >= area.y - 2);
    assert.ok(bounds.x + bounds.width <= area.x + area.width + 2);
    assert.ok(bounds.y + bounds.height <= area.y + area.height + 2);
    assert.equal(window.isMaximized(), scenario === 'offscreen-maximized');
    expected = { ...bounds, maximized: scenario === 'offscreen-maximized' };
  } else if (scenario.startsWith('removed-') || scenario === 'metrics-minimized') {
    // Keep a real BrowserWindow and native transitions; only display topology is synthetic.
    const removedBounds = { x: area.x + area.width + 200, y: area.y + 30, width: 900, height: 600 };
    window.setBounds(removedBounds);
    if (scenario.endsWith('minimized')) {
      window.minimize();
      await until(() => window.isMinimized(), 'minimize');
    } else if (scenario.endsWith('maximized')) {
      window.maximize();
      await until(() => window.isMaximized(), 'maximize');
    } else if (scenario.endsWith('fullscreen')) {
      window.setFullScreen(true);
      await until(() => window.isFullScreen(), 'enter fullscreen');
    }
    screen.emit(scenario === 'metrics-minimized' ? 'display-metrics-changed' : 'display-removed', {}, display, ['workArea']);
    // Leave time for the display handler to run while normal bounds cannot be changed.
    await delay(150);
    if (scenario.endsWith('minimized')) assert.equal(window.isMinimized(), true);
    if (scenario.endsWith('maximized')) assert.equal(window.isMaximized(), true);
    if (scenario.endsWith('fullscreen')) assert.equal(window.isFullScreen(), true);
    if (window.isMinimized()) window.restore();
    if (window.isMaximized()) window.unmaximize();
    if (window.isFullScreen()) window.setFullScreen(false);
    await until(() => !window.isMinimized() && !window.isMaximized() && !window.isFullScreen(), 'return to normal');
    await until(() => {
      const bounds = window.getBounds();
      return bounds.x >= area.x - 2 && bounds.y >= area.y - 2
        && bounds.x + bounds.width <= area.x + area.width + 2
        && bounds.y + bounds.height <= area.y + area.height + 2;
    }, 'window fits the remaining display');
    expected = { ...window.getNormalBounds(), maximized: false };
  } else {
    const target = {
      x: area.x + 40, y: area.y + 40,
      width: Math.min(1100, area.width - 80), height: Math.min(760, area.height - 80),
    };
    window.setBounds(target);
    expected = { ...window.getNormalBounds(), maximized: scenario.startsWith('maximized-') };
    if (scenario.startsWith('maximized-')) {
      window.maximize();
      await until(() => window.isMaximized(), 'maximize');
    }
    if (scenario.endsWith('minimized-close')) {
      window.minimize();
      await until(() => window.isMinimized(), 'minimize');
    } else if (scenario.endsWith('fullscreen-close')) {
      window.setFullScreen(true);
      await until(() => window.isFullScreen(), 'enter fullscreen');
    }
  }
  // Capture the oracle before close; the parent verifies disk after the process exits.
  await writeFile(path.join(home, 'observed.json'), JSON.stringify({ expected, display: area, electron: process.versions.electron }));
  console.log(`${scenario}: closing native window`);
  window.close();
}

run().catch(error => {
  console.error(error, JSON.stringify(transitions.slice(-8)));
  app.exit(1);
});
