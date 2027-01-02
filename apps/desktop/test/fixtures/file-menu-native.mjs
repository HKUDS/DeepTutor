import assert from 'node:assert/strict';
import { once } from 'node:events';
import { createServer } from 'node:http';
import { mkdir, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';
import { app, BrowserWindow, Menu, WebContentsView } from 'electron';
import { mountFileMenu } from '../../src/file-menu.mjs';

const root = process.env.OPEN_DEEPTUTOR_FILEMENU_TEST_ROOT;
const scenario = process.env.OPEN_DEEPTUTOR_FILEMENU_TEST_SCENARIO;
assert.ok(root && scenario, 'Run this fixture through file-menu-native.test.mjs');
app.setPath('userData', path.join(root, 'chromium'));
const deadline = setTimeout(() => { console.error('Native file menu test timed out'); app.exit(1); }, 30_000);

app.whenReady().then(async () => {
  const workspace = path.join(root, 'workspace');
  const original = path.join(workspace, 'data', 'user', 'workspace', 'sample.txt');
  const outside = path.join(root, 'outside.txt');
  await mkdir(path.dirname(original), { recursive: true });
  await writeFile(original, 'hello');
  await writeFile(outside, 'secret');
  const headerPath = scenario === 'outside' ? outside : original;
  let origin = '';
  const server = createServer((req, res) => {
    if (req.url === '/chat') {
      res.setHeader('Content-Type', 'text/html');
      res.end(scenario === 'detached'
        ? '<!doctype html><title>chat</title><p>no links</p>'
        : `<!doctype html><title>chat</title><a data-chat-file-link href="${origin}/files/attachments/sample.txt">file</a>`);
      return;
    }
    if (req.url === '/files/attachments/sample.txt') {
      res.setHeader('Content-Type', 'text/plain');
      res.setHeader('Content-Length', '5');
      res.setHeader('Content-Disposition', 'attachment; filename="sample.txt"');
      res.setHeader('x-deeptutor-local-file', encodeURIComponent(headerPath));
      res.statusCode = 200;
      res.end(req.method === 'HEAD' ? undefined : 'hello');
      return;
    }
    res.statusCode = 404;
    res.end();
  });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  origin = `http://127.0.0.1:${server.address().port}`;

  const window = new BrowserWindow({ width: 800, height: 600, show: false });
  const view = new WebContentsView();
  window.contentView.addChildView(view);
  view.setBounds({ x: 0, y: 0, width: 800, height: 600 });
  await view.webContents.loadURL(`${origin}/chat`);

  let captured = null;
  const originalPopup = Menu.prototype.popup;
  Menu.prototype.popup = function () { captured = this; };
  mountFileMenu(window, view.webContents, origin, 'test-key', key => key, null, workspace);

  view.webContents.emit('context-menu', {}, {
    frame: view.webContents.mainFrame,
    isEditable: false,
    linkURL: `${origin}/files/attachments/sample.txt`,
    x: 10,
    y: 10,
  });

  const until = Date.now() + 5000;
  while (!captured && Date.now() < until) await delay(20);
  assert.ok(captured, `context menu did not open for scenario ${scenario}`);

  const items = captured.items.map(item => ({
    label: item.label,
    type: item.type,
    enabled: item.enabled,
    submenu: item.submenu ? item.submenu.items.map(sub => ({ label: sub.label, enabled: sub.enabled })) : null,
  }));
  await writeFile(path.join(root, 'observed.json'), JSON.stringify({ scenario, items }));
  Menu.prototype.popup = originalPopup;
  view.webContents.close();
  window.destroy();
  server.close();
  clearTimeout(deadline);
  app.exit(0);
}).catch(error => {
  console.error(error.stack);
  clearTimeout(deadline);
  app.exit(1);
});
