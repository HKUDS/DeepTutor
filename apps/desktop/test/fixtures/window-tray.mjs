import assert from 'node:assert/strict';
import { execFile } from 'node:child_process';
import { once } from 'node:events';
import { writeFileSync } from 'node:fs';
import { registerHooks } from 'node:module';
import path from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';
import { app, Menu, Tray } from 'electron';

const home = process.env.OPEN_DEEPTUTOR_TEST_HOME;
const scenario = process.env.TRAY_TEST;
assert.ok(home && scenario, 'Run through window-tray-native.test.mjs');
app.setPath('userData', home);
const main = new URL('../../src/main.mjs', import.meta.url).href;
registerHooks({
  resolve(specifier, context, nextResolve) {
    if (context.parentURL === main && specifier === './bundles.mjs') {
      return { url: new URL('./window-runtime.mjs', import.meta.url).href, shortCircuit: true };
    }
    return nextResolve(specifier, context);
  },
});

async function until(check, label) {
  const end = Date.now() + 5000;
  while (!check()) {
    assert.ok(Date.now() < end, `Timed out: ${label}`);
    await delay(20);
  }
}

async function run() {
  let icon;
  let menu;
  const setMenu = Tray.prototype.setContextMenu;
  Tray.prototype.setContextMenu = function (next) {
    icon = this;
    if (scenario === 'unavailable') throw new Error('simulated menu failure');
    menu = next;
    return setMenu.call(this, next);
  };
  const created = once(app, 'browser-window-created');
  await import(main);
  const [, window] = await created;
  await once(window.webContents, 'did-finish-load');
  const setting = () => Menu.getApplicationMenu().items.find(item => item.label === 'Preferences')
    .submenu.items.find(item => item.label === 'Minimize to System Tray on Close');
  assert.ok(setting(), 'Windows Preferences contains the close-to-tray checkbox');
  function expectQuit() {
    app.once('will-quit', () => {
      if (icon) assert.ok(icon.isDestroyed());
      writeFileSync(path.join(home, 'completed'), scenario);
    });
  }
  async function clickTrayButton() {
    const button = await window.webContents.executeJavaScript(`(() => {
      const button = document.querySelector('.titlebar button[aria-label="Minimize to System Tray"]');
      const rect = button.getBoundingClientRect();
      const overlay = navigator.windowControlsOverlay;
      button.click();
      return {
        title: button.title, region: getComputedStyle(button).webkitAppRegion,
        visible: rect.width > 0 && rect.height > 0,
        clear: !overlay?.visible || rect.right <= overlay.getTitlebarAreaRect().right,
      };
    })()`);
    assert.deepEqual(button, { title: 'Minimize to System Tray', region: 'no-drag', visible: true, clear: true });
  }
  const relaunch = () => promisify(execFile)(process.execPath, [fileURLToPath(main)], { timeout: 6000 });
  if (scenario === 'button') {
    assert.equal(setting().checked, false);
    assert.equal(icon, undefined);
    await clickTrayButton();
    await until(() => !window.isVisible(), 'title bar hides without opting in');
    assert.ok(icon instanceof Tray);
    const language = label => Menu.getApplicationMenu().items[1].submenu.items.find(item => item.label === label);
    language('简体中文').click({}, window);
    assert.equal(menu.items[0].label, '显示窗口');
    assert.equal(window.isVisible(), false, 'refreshing the menus keeps the temporary tray alive');
    icon.emit('click');
    await until(() => window.isVisible(), 'restore from temporary tray');
    assert.ok(icon.isDestroyed());
    assert.equal(await window.webContents.executeJavaScript(
      "document.querySelector('.titlebar button[aria-label=\"最小化到系统托盘\"]').title"
    ), '最小化到系统托盘');
    language('English').click({}, window);
    await clickTrayButton();
    await until(() => !window.isVisible(), 'hide a second time');
    await relaunch();
    await until(() => window.isVisible(), 'second instance restores the temporary tray');
    assert.ok(icon.isDestroyed());
    assert.equal(setting().checked, false);
    expectQuit();
    return window.close();
  }
  if (['off', 'invalid', 'corrupt', 'unavailable'].includes(scenario)) {
    assert.equal(setting().checked, false);
    if (scenario === 'unavailable') {
      assert.ok(icon.isDestroyed());
      await clickTrayButton();
      await until(() => window.isMinimized(), 'an unavailable tray falls back to the taskbar');
      assert.ok(icon.isDestroyed());
    } else assert.equal(icon, undefined);
    expectQuit();
    return window.close();
  }
  if (scenario === 'enable') {
    assert.equal(setting().checked, false);
    assert.equal(icon, undefined);
    setting().click({}, window);
  }
  assert.equal(setting().checked, true);
  assert.ok(icon instanceof Tray);
  assert.equal(menu.items[0].label, 'Show Window');
  if (scenario === 'disable') {
    for (const checked of [false, true, false]) {
      setting().click({}, window);
      assert.equal(setting().checked, checked);
      assert.equal(icon.isDestroyed(), !checked);
    }
    expectQuit();
    return window.close();
  }
  if (scenario === 'session-end') {
    const event = { preventDefault: () => assert.fail('must not block Windows sign-out') };
    window.emit('query-session-end', event);
    assert.equal(icon.isDestroyed(), false, 'sign-out may still be cancelled');
    window.emit('session-end', event);
    assert.ok(icon.isDestroyed(), 'confirmed session end releases the tray');
    window.emit('close', event);
    expectQuit();
    return app.quit();
  }
  const persistentIcon = icon;
  await clickTrayButton();
  await until(() => !window.isVisible(), 'the button also works when close-to-tray is enabled');
  menu.items[0].click({}, window);
  await until(() => window.isVisible(), 'restore the opted-in window');
  assert.equal(icon, persistentIcon);
  assert.ok(!icon.isDestroyed() && setting().checked);
  window.close();
  await until(() => !window.isVisible(), 'hide on close');
  assert.equal(window.isDestroyed(), false);
  if (scenario === 'reopen') {
    await relaunch();
    await until(() => window.isVisible(), 'second instance restores the hidden window');
    window.minimize();
    await until(() => window.isMinimized(), 'normal minimize still uses the taskbar');
    await relaunch();
    await until(() => window.isVisible() && !window.isMinimized(), 'second instance restores a minimized window');
    window.close();
    await until(() => !window.isVisible(), 'hide after relaunch');
  }
  icon.emit('click');
  await until(() => window.isVisible(), 'restore by clicking the icon');
  window.close();
  await until(() => !window.isVisible(), 'hide again');
  menu.items[0].click({}, window);
  await until(() => window.isVisible(), 'restore from tray menu');
  window.close();
  await until(() => !window.isVisible(), 'hide before quitting');
  expectQuit();
  app.once('before-quit', () => {
    app.emit('second-instance');
    assert.equal(window.isVisible(), false, 'a relaunch cannot reopen the window while quitting');
  });
  menu.items.at(-1).click({}, window);
}

run().catch(error => { console.error(error); app.exit(1); });
