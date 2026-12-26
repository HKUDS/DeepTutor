import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { runInNewContext } from 'node:vm';
import { withinTime } from '../src/processes.mjs';

const mainSource = readFileSync(new URL('../src/main.mjs', import.meta.url), 'utf8').replace(/\r\n/g, '\n');

function extractFunction(source, name) {
  const startMatch = source.match(new RegExp(`^(?:async\\s+)?function\\s+${name}\\s*\\(`, 'm'));
  if (!startMatch) throw new Error(`Could not find function ${name} in src/main.mjs`);
  const start = startMatch.index;
  const end = source.indexOf('\n}\n', start);
  if (end === -1) throw new Error(`Unterminated function ${name}`);
  return source.slice(start, end + 2);
}

function createHarness({ executeJavaScript, timeoutMs = 40 } = {}) {
  const createdViews = [];
  const statusCalls = [];
  const chromeSyncCalls = [];
  let buildMenuCalls = 0;
  let layoutCalls = 0;

  class MockWebContentsView {
    constructor() {
      this.visible = false;
      this.focused = false;
      this.destroyed = false;
      this.webContents = {
        isDestroyed: () => this.destroyed,
        on() {},
        setWindowOpenHandler() {},
        loadURL: async () => {},
        setVisualZoomLevelLimits: async () => {},
        executeJavaScript: (...args) => executeJavaScript(...args),
        focus: () => {
          if (this.destroyed) throw new Error('focus called on destroyed WebContents');
          this.focused = true;
        },
      };
      createdViews.push(this);
    }
    setBackgroundColor() {}
    setVisible(v) { this.visible = Boolean(v); }
  }

  const snippet = [
    extractFunction(mainSource, 'webViewReady'),
    extractFunction(mainSource, 'hideContent'),
    extractFunction(mainSource, 'syncViewInterfaceStorage'),
    extractFunction(mainSource, 'updateInterface'),
    extractFunction(mainSource, 'openContent'),
    'globalThis.__api = { openContent, hideContent, updateInterface, syncViewInterfaceStorage, getState: () => ({ view, contentVisible, quitting, ui, chromeSyncGeneration }), setQuitting: v => { quitting = v; } };',
  ].join('\n\n');

  const ctx = {
    URL,
    Promise,
    Error,
    Boolean,
    JSON,
    setTimeout,
    clearTimeout,
    console,
    WINDOWS: true,
    CONTENT_LOAD_TIMEOUT_MS: 200,
    INTERFACE_SYNC_TIMEOUT_MS: timeoutMs,
    WebContentsView: MockWebContentsView,
    withinTime,
    window: {
      isDestroyed: () => false,
      contentView: { addChildView() {}, removeChildView() {} },
      webContents: { send() {}, isDestroyed: () => false },
    },
    view: undefined,
    planFrontendURL: undefined,
    planRuntimeAuthenticated: false,
    planRuntimeURL: undefined,
    contentVisible: false,
    quitting: false,
    chromeSyncTimer: undefined,
    chromeSyncGeneration: 0,
    ui: {
      language: 'zh',
      theme: 'dark',
      themePreference: 'dark',
      palette: 'dark',
      chromeBg: null,
      uiLayout: 'modern',
      hasSavedLanguage: true,
      hasSavedTheme: true,
    },
    currentChromeBackground: () => '#111111',
    contentZoom: { attach() {} },
    bundleConfig: () => ({ pythonPath: '/fake/python' }),
    runtimeHome: '/fake/home',
    desktopFileKey: 'key',
    mountFileMenu() {},
    externalURL: () => false,
    shell: { openExternal: async () => {} },
    t: key => key,
    layout: () => { layoutCalls += 1; },
    status: payload => { statusCalls.push(payload); },
    buildMenu: () => { buildMenuCalls += 1; },
    scheduleChromeColorSync: delay => { chromeSyncCalls.push(delay); },
    sendInterface() {},
    applyWindowSurface() {},
    applyThemeChrome() {},
    publish() {},
    state: { phase: "ready" },
  };

  runInNewContext(snippet, ctx);
  return {
    api: ctx.__api,
    createdViews,
    statusCalls,
    chromeSyncCalls,
    getBuildMenuCalls: () => buildMenuCalls,
    getLayoutCalls: () => layoutCalls,
  };
}

const READY = { phase: 'ready', url: 'http://127.0.0.1:3789' };
const INSTALLED = { destination: '/fake/dest', manifest: { runtimeId: 'win' } };

test('openContent reveals the Windows view when executeJavaScript never settles', async () => {
  let execCalls = 0;
  const h = createHarness({
    timeoutMs: 35,
    executeJavaScript: () => {
      execCalls += 1;
      return new Promise(() => {});
    },
  });

  const revealed = await withinTime(
    h.api.openContent(READY, INSTALLED),
    250,
    'openContent hung on unresponsive renderer',
  );

  assert.equal(execCalls, 1);
  assert.equal(revealed, true);
  assert.equal(h.createdViews[0].visible, true);
  assert.equal(h.createdViews[0].focused, true);
  assert.equal(h.api.getState().contentVisible, true);
  assert.equal(h.statusCalls.length, 1);
  assert.equal(h.getBuildMenuCalls(), 1);
  assert.deepEqual(h.chromeSyncCalls, [120]);
});

test('openContent reveals cleanly when executeJavaScript throws synchronously or rejects', async () => {
  for (const mode of ['sync-throw', 'async-reject']) {
    const h = createHarness({
      timeoutMs: 35,
      executeJavaScript: () => {
        if (mode === 'sync-throw') throw new Error('renderer gone');
        return Promise.reject(new Error('ipc failed'));
      },
    });
    const revealed = await h.api.openContent(READY, INSTALLED);
    assert.equal(revealed, true, `mode=${mode}`);
    assert.equal(h.createdViews[0].visible, true, `mode=${mode}`);
    assert.equal(h.createdViews[0].focused, true, `mode=${mode}`);
  }
});

test('updateInterface still schedules chrome color sync when executeJavaScript hangs', async () => {
  const h = createHarness({
    timeoutMs: 35,
    executeJavaScript: () => new Promise(() => {}),
  });
  await withinTime(h.api.openContent(READY, INSTALLED), 250, 'openContent hung before updateInterface');
  h.chromeSyncCalls.length = 0;

  h.api.updateInterface({
    ...h.api.getState().ui,
    themePreference: 'snow',
    palette: 'snow',
    theme: 'light',
    hasSavedTheme: true,
  });

  await new Promise(resolve => setTimeout(resolve, 100));
  assert.deepEqual(h.chromeSyncCalls, [120]);
});

test('openContent does not reveal or focus if view is destroyed while preference sync waits', async () => {
  let viewRef;
  const h = createHarness({
    timeoutMs: 35,
    executeJavaScript: () => {
      viewRef.destroyed = true;
      return new Promise(() => {});
    },
  });
  const pending = h.api.openContent(READY, INSTALLED);
  viewRef = h.createdViews[0];
  const revealed = await withinTime(pending, 250, 'openContent hung after destroy');
  assert.equal(revealed, false);
  assert.equal(viewRef.visible, false);
  assert.equal(viewRef.focused, false);
});
