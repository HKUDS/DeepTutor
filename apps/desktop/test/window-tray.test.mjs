import assert from 'node:assert/strict';
import { EventEmitter } from 'node:events';
import { test } from 'node:test';
import { translate } from '../src/i18n.mjs';
import { createWindowTray } from '../src/window-tray.mjs';

const en = key => translate('en', key);

function setup(overrides = {}) {
  const icons = [];
  const window = {
    visible: true,
    minimized: false,
    minimize() { this.minimized = true; },
    hide() { this.visible = false; },
    isVisible() { return this.visible; },
  };
  const app = { quitting: false };
  const tray = createWindowTray({
    window,
    createTray() {
      const icon = Object.assign(new EventEmitter(), {
        setToolTip(text) { this.tooltip = text; },
        setContextMenu(menu) { this.menu = menu; },
        isDestroyed() { return Boolean(this.destroyed); },
        destroy() { this.destroyed = true; },
      });
      icons.push(icon);
      return icon;
    },
    buildMenu: items => items,
    showWindow() { window.visible = true; },
    quit() { app.quitting = true; },
    ...overrides,
  });
  return { tray, icons, window, app };
}

test('the title bar creates a tray on demand and falls back to a normal minimize on failure', t => {
  t.mock.method(console, 'error', () => {});
  const { tray, icons, window } = setup();
  tray.minimize(en);
  assert.equal(window.visible, false);
  assert.equal(window.minimized, false);
  icons[0].menu[0].click();
  assert.equal(window.visible, true);

  const failed = setup({ createTray() { throw new Error('tray unavailable'); } });
  failed.tray.minimize(en);
  assert.equal(failed.window.minimized, true);
  assert.equal(failed.window.visible, true);
  assert.equal(failed.app.quitting, false);
});

test('close only hides with an enabled tray and each show action restores the same window', () => {
  const { tray, icons, window, app } = setup();
  assert.equal(tray.hide(), false);
  assert.equal(icons.length, 0);
  tray.update(true, en);
  const [icon] = icons;
  for (const show of [() => icon.emit('click'), () => icon.emit('double-click'), () => icon.menu[0].click()]) {
    assert.equal(tray.hide(), true);
    assert.equal(window.visible, false);
    assert.equal(app.quitting, false);
    show();
    assert.equal(window.visible, true);
  }
  tray.hide();
  icon.menu.at(-1).click();
  assert.equal(app.quitting, true);
  tray.destroy();
  assert.equal(icon.isDestroyed(), true);
});

test('switching languages updates the tray in place, including the existing Quit command', () => {
  const { tray, icons } = setup();
  tray.update(true, en);
  assert.equal(en('closeToTray'), 'Minimize to System Tray on Close');
  assert.equal(icons[0].menu[0].label, 'Show Window');
  const zh = key => translate('zh', key);
  tray.update(true, zh);
  assert.equal(icons.length, 1);
  assert.equal(zh('closeToTray'), '关闭时最小化到系统托盘');
  assert.equal(icons[0].menu[0].label, '显示窗口');
  assert.equal(icons[0].menu.at(-1).label, '退出 Open DeepTutor');
});

test('a failed tray or menu never strands the window and a later attempt can succeed', t => {
  t.mock.method(console, 'error', () => {});
  const unavailable = () => { throw new Error('tray unavailable'); };
  const failed = setup({ createTray: unavailable });
  failed.tray.update(true, en);
  assert.equal(failed.tray.hide(), false);
  assert.equal(failed.tray.available(), false);
  const { tray, icons, window } = setup();
  tray.update(true, en);
  tray.hide();
  icons[0].setContextMenu = unavailable;
  tray.update(true, en);
  assert.equal(window.visible, true);
  assert.equal(icons[0].isDestroyed(), true);
  assert.equal(tray.hide(), false);
  tray.update(true, en);
  assert.equal(tray.hide(), true);
  tray.update(false, en);
  assert.equal(window.visible, true);
  assert.equal(icons[1].isDestroyed(), true);
  assert.equal(tray.hide(), false);
});

test('a destroyed tray or a failed native hide leaves the window accessible', t => {
  t.mock.method(console, 'error', () => {});
  for (const fail of [
    icon => icon.destroy(),
    (_icon, window) => { window.hide = () => { throw new Error('native hide failed'); }; },
  ]) {
    const { tray, icons, window } = setup();
    tray.update(true, en);
    fail(icons[0], window);
    assert.equal(tray.hide(), false);
    assert.equal(window.visible, true);
    assert.equal(tray.available(), false);
    tray.update(true, en);
    assert.equal(icons.length, 2, 'the next attempt creates a usable icon');
  }
});
