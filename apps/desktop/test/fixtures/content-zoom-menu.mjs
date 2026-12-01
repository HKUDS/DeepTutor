import assert from 'node:assert/strict';
import { once } from 'node:events';
import { mkdir, writeFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { registerHooks } from 'node:module';
import path from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';
import { app, Menu } from 'electron';

const home = process.env.OPEN_DEEPTUTOR_TEST_HOME;
assert.ok(home, 'Run this fixture through content-zoom-native.test.mjs');
app.setPath('userData', home);
const main = new URL('../../src/main.mjs', import.meta.url).href;
const stub = new URL('./content-zoom-menu-runtime.mjs', import.meta.url).href;
registerHooks({
  resolve(specifier, context, nextResolve) {
    if (context.parentURL === main && ['node:child_process', './bundles.mjs'].includes(specifier)) {
      return { url: stub, shortCircuit: true };
    }
    return nextResolve(specifier, context);
  },
});

async function until(check, label) {
  const end = Date.now() + 6000;
  do {
    const value = await check();
    if (value) return value;
    await delay(25);
  } while (Date.now() < end);
  assert.fail(`Timed out: ${label}`);
}

async function run() {
  await app.whenReady();
  const settings = path.join(home, 'workspace', 'data', 'user', 'settings');
  await mkdir(settings, { recursive: true });
  await writeFile(path.join(settings, 'interface.json'), JSON.stringify({ language: 'en', theme: 'snow' }));
  const server = createServer((_req, res) => {
    res.setHeader('Content-Type', 'text/html');
    res.end('<!doctype html><body style="background: #223344"><h1>Zoom test</h1>');
  });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  process.env.OPEN_DEEPTUTOR_ZOOM_TEST_URL = `http://127.0.0.1:${server.address().port}`;
  const created = once(app, 'browser-window-created');
  await import(main);
  const [, window] = await created;
  const contentView = await until(() => {
    const view = window.contentView.children.find(child => child.webContents?.getURL().endsWith('/chat'));
    const zoomIn = Menu.getApplicationMenu()?.items.find(item => item.label === 'View')
      ?.submenu.items.find(item => item.label === 'Zoom In');
    return zoomIn?.enabled && view;
  }, 'production View menu is enabled and the chat view is mounted');
  const content = contentView.webContents;
  const bounds = window.getBounds();
  const viewport = () => content.executeJavaScript('({ width: innerWidth, dpr: devicePixelRatio })');
  const normal = await viewport();
  async function zoom(label, factor) {
    const item = Menu.getApplicationMenu().items.find(item => item.label === 'View')
      .submenu.items.find(item => item.label === label);
    assert.ok(item?.enabled, `${label} should be available`);
    item.click({}, window, content);
    await until(async () => {
      const { width, dpr } = await viewport();
      return Math.abs(width - normal.width / factor) <= 1 && Math.abs(dpr - normal.dpr * factor) < 0.01;
    }, `${label} renders at ${factor}x (observed zoom: ${content.getZoomFactor()})`);
    assert.equal(window.webContents.getZoomFactor(), 1);
    assert.deepEqual(window.getBounds(), bounds);
  }

  await zoom('Zoom In', 1.1);
  await zoom('Zoom In', 1.25);
  await zoom('Zoom Out', 1.1);
  await zoom('Actual Size', 1);
  await zoom('Zoom In', 1.1);
  window.close();
}

run().catch(error => { console.error(error); app.exit(1); });
