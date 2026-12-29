import assert from 'node:assert/strict';
import { once } from 'node:events';
import { mkdir, writeFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { registerHooks } from 'node:module';
import path from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';
import { app, clipboard, Menu } from 'electron';
import { readNativeWindowHandle, startWin32Helper } from './win32-native-helpers.mjs';

const home = process.env.OPEN_DEEPTUTOR_TEST_HOME;
assert.ok(home, 'Run this fixture through editing-shortcuts-native.test.mjs');
app.setPath('userData', home);

const mainURL = new URL('../../src/main.mjs', import.meta.url).href;
const stubURL = new URL('./win32-native-helpers.mjs', import.meta.url).href;
registerHooks({
  resolve(specifier, context, nextResolve) {
    if (context.parentURL === mainURL && ['node:child_process', './bundles.mjs'].includes(specifier)) {
      return { url: stubURL, shortCircuit: true };
    }
    return nextResolve(specifier, context);
  },
});

const VK_CONTROL = 0x11;
const VK_SHIFT = 0x10;
const VK_0 = 0x30;
const VK_A = 0x41;
const VK_C = 0x43;
const VK_V = 0x56;
const VK_X = 0x58;
const VK_Y = 0x59;
const VK_Z = 0x5a;
const VK_OEM_PLUS = 0xbb;

const TEST_PAGE_HTML = `<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>Editing shortcuts native test</title>
  <style>
    body { margin: 24px; font-family: "Segoe UI", sans-serif; background: #f7f7f8; color: #18181b; }
    .editor { display: block; width: 460px; margin: 12px 0; padding: 10px; font-size: 14px; border: 1px solid #d4d4d8; border-radius: 6px; background: #ffffff; }
    #rich { min-height: 56px; white-space: pre-wrap; outline: none; }
  </style>
</head>
<body>
  <input id="single" class="editor" type="text" autocomplete="off" spellcheck="false">
  <textarea id="composer" class="editor" rows="3" spellcheck="false"></textarea>
  <div id="rich" class="editor" contenteditable="true" spellcheck="false"></div>
  <script>
    window.__keyEvents = [];
    for (const type of ['keydown', 'copy', 'cut', 'paste']) {
      window.addEventListener(type, event => {
        window.__keyEvents.push({
          type,
          target: event.target?.id || event.target?.tagName || null,
          key: event.key ?? null,
          code: event.code ?? null,
          ctrl: event.ctrlKey ?? null,
          shift: event.shiftKey ?? null,
        });
        if (window.__keyEvents.length > 80) window.__keyEvents.shift();
      }, true);
    }

    window.__collapseStart = id => {
      const el = document.getElementById(id);
      if (el.isContentEditable) {
        const sel = window.getSelection();
        const range = document.createRange();
        range.selectNodeContents(el);
        range.collapse(true);
        sel.removeAllRanges();
        sel.addRange(range);
      } else if (typeof el.setSelectionRange === 'function') {
        el.setSelectionRange(0, 0);
      }
      return true;
    };

    window.__focusEditor = async (id, collapseStart = false) => {
      const el = document.getElementById(id);
      if (document.activeElement !== el) {
        el.focus();
        await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
      }
      if (collapseStart) window.__collapseStart(id);
      return document.activeElement?.id === id;
    };

    window.__readEditor = id => {
      const el = document.getElementById(id);
      if (!el.isContentEditable) {
        const text = el.value;
        const start = el.selectionStart ?? 0;
        const end = el.selectionEnd ?? 0;
        return {
          activeId: document.activeElement?.id ?? null,
          hasFocus: document.hasFocus(),
          text,
          selectionStart: start,
          selectionEnd: end,
          selectedText: text.slice(start, end),
        };
      }
      const normalize = value => (value ?? '').replace(/\\u00a0/g, ' ').replace(/\\r?\\n$/, '');
      const text = normalize(el.textContent);
      const sel = window.getSelection();
      const selectedText = normalize(sel ? sel.toString() : '');
      return {
        activeId: document.activeElement?.id ?? null,
        hasFocus: document.hasFocus(),
        text,
        selectionStart: 0,
        selectionEnd: selectedText.length,
        selectedText,
      };
    };
  </script>
</body>
</html>`;

async function until(check, label, timeoutMs = 4000, inspect = null) {
  const deadline = Date.now() + timeoutMs;
  let lastError;
  while (Date.now() < deadline) {
    try {
      const value = await check();
      if (value) return value;
    } catch (error) {
      lastError = error;
    }
    await delay(20);
  }
  let extra = '';
  if (inspect) {
    try { extra = ` [state=${JSON.stringify(await inspect())}]`; } catch {}
  }
  const suffix = lastError ? ` (${lastError.message})` : '';
  assert.fail(`Timed out: ${label}${suffix}${extra}`);
}

async function run() {
  const watchdog = setTimeout(() => {
    console.error('Editing shortcuts native fixture timed out');
    app.exit(1);
  }, 55_000);

  let win32;
  let server;
  try {
    await app.whenReady();
    const settingsDir = path.join(home, 'workspace', 'data', 'user', 'settings');
    await mkdir(settingsDir, { recursive: true });
    await writeFile(path.join(settingsDir, 'interface.json'), JSON.stringify({ language: 'en', theme: 'snow' }));

    server = createServer((_req, res) => {
      res.setHeader('Content-Type', 'text/html; charset=utf-8');
      res.end(TEST_PAGE_HTML);
    });
    server.listen(0, '127.0.0.1');
    await once(server, 'listening');
    process.env.OPEN_DEEPTUTOR_NATIVE_TEST_URL = `http://127.0.0.1:${server.address().port}`;

    const created = once(app, 'browser-window-created');
    await import(mainURL);
    const [, window] = await created;

    const contentView = await until(() => {
      const view = window.contentView.children.find(child => child.webContents?.getURL().endsWith('/chat'));
      const zoomIn = Menu.getApplicationMenu()?.items.find(item => item.label === 'View')
        ?.submenu.items.find(item => item.label === 'Zoom In');
      return zoomIn?.enabled && view;
    }, 'chat WebContentsView mounted and Windows menus enabled', 10_000);

    const content = contentView.webContents;
    await until(
      () => window.webContents.executeJavaScript("document.querySelectorAll('.titlebar-menus .titlebar-menu-btn').length === 4"),
      'private shell titlebar menu buttons rendered',
    );

    const menuLabels = Menu.getApplicationMenu().items.map(item => item.label);
    assert.deepEqual(menuLabels, ['Open DeepTutor', 'Preferences', 'View', 'Core']);
    assert.equal(menuLabels.includes('Edit'), false, 'Windows application menu must not contain an Edit menu');
    assert.equal(window.isMenuBarVisible(), false, 'native Win32 menu bar must stay hidden');

    window.setAlwaysOnTop(true);
    if (window.isMinimized()) window.restore();
    window.show();
    window.focus();
    content.focus();

    const hwnd = readNativeWindowHandle(window);
    win32 = await startWin32Helper();

    const readEditor = id => content.executeJavaScript(`window.__readEditor(${JSON.stringify(id)})`);
    const inspectEditor = async id => ({
      editor: await readEditor(id),
      clipboard: await clipboard.readText(),
    });

    async function ensureFocused(id, collapseStart = false) {
      let switchedFocus = false;
      await until(async () => {
        const fg = await win32.focus(hwnd);
        const before = await readEditor(id);
        if (!before.hasFocus) {
          // Focus WebContentsView directly; calling window.focus() shifts focus to the private shell WebContents.
          content.focus();
          switchedFocus = true;
        }
        if (before.activeId !== id || collapseStart) {
          if (before.activeId !== id) switchedFocus = true;
          await content.executeJavaScript(
            `window.__focusEditor(${JSON.stringify(id)}, ${JSON.stringify(collapseStart)})`,
          );
        }
        const after = await readEditor(id);
        return fg.fgMatched && after.hasFocus && after.activeId === id ? after : false;
      }, `Win32 foreground and DOM focus on #${id}`, 4000, () => inspectEditor(id));
      if (switchedFocus) {
        // Allow RenderWidgetHostViewAura TextInputStateChanged IPC to settle before Win32 SendInput characters arrive.
        await delay(60);
      }
    }

    const editors = [
      { id: 'single', kind: 'input', seed: 'alpha beta 1', paste: 'pasted input sentinel 101' },
      { id: 'composer', kind: 'textarea', seed: 'composer draft 2', paste: 'pasted textarea sentinel 202' },
      { id: 'rich', kind: 'contenteditable', seed: 'rich block 3', paste: 'pasted rich sentinel 303' },
    ];

    const editorReports = [];

    for (const spec of editors) {
      try {
        await ensureFocused(spec.id);

        // 1. Type initial seed characters through Win32 SendInput so Blink builds a real typing undo stack.
        await win32.type(hwnd, spec.seed);
        const afterType = await until(async () => {
          const state = await readEditor(spec.id);
          return state.text === spec.seed ? state : false;
        }, `${spec.id}: typed seed via SendInput`, 3000, () => inspectEditor(spec.id));

        // Prove typing undo/redo works on Blink's native typing history before testing clipboard steps.
        await ensureFocused(spec.id);
        await win32.chord(hwnd, [VK_CONTROL], VK_Z);
        const afterTypingUndo = await until(async () => {
          const state = await readEditor(spec.id);
          return state.text !== spec.seed && state.text.length < spec.seed.length ? state : false;
        }, `${spec.id}: Ctrl+Z undoes typed text`, 3000, () => inspectEditor(spec.id));

        await ensureFocused(spec.id);
        await win32.chord(hwnd, [VK_CONTROL], VK_Y);
        const afterTypingRedo = await until(async () => {
          const state = await readEditor(spec.id);
          return state.text === spec.seed ? state : false;
        }, `${spec.id}: Ctrl+Y redoes typed text`, 3000, () => inspectEditor(spec.id));

        // 2. Collapse caret to 0 and send Ctrl+A via Win32 SendInput.
        await ensureFocused(spec.id, true);
        await win32.chord(hwnd, [VK_CONTROL], VK_A);
        const afterSelectAll = await until(async () => {
          const state = await readEditor(spec.id);
          const fullRange = spec.kind === 'contenteditable'
            ? state.selectedText === spec.seed
            : state.selectionStart === 0 && state.selectionEnd === spec.seed.length && state.selectedText === spec.seed;
          return fullRange ? state : false;
        }, `${spec.id}: Ctrl+A selects full editor contents`, 3000, () => inspectEditor(spec.id));

        // 3. Ctrl+C copies selection to the real Win32 OS clipboard.
        await clipboard.writeText('stale-before-copy');
        await ensureFocused(spec.id);
        await win32.chord(hwnd, [VK_CONTROL], VK_C);
        const afterCopy = await until(async () => {
          const clip = await clipboard.readText();
          const state = await readEditor(spec.id);
          return clip === spec.seed && state.text === spec.seed ? { clipboard: clip, text: state.text } : false;
        }, `${spec.id}: Ctrl+C writes selected text to Win32 clipboard`, 3000, () => inspectEditor(spec.id));

        // 4. Ctrl+X cuts selection to the Win32 OS clipboard and empties the editor.
        await clipboard.writeText('stale-before-cut');
        const preCut = await readEditor(spec.id);
        if (preCut.selectedText !== spec.seed) {
          await ensureFocused(spec.id, true);
          await win32.chord(hwnd, [VK_CONTROL], VK_A);
          await until(async () => (await readEditor(spec.id)).selectedText === spec.seed, `${spec.id}: reselect before cut`, 2000);
        }
        await win32.chord(hwnd, [VK_CONTROL], VK_X);
        const afterCut = await until(async () => {
          const clip = await clipboard.readText();
          const state = await readEditor(spec.id);
          return state.text === '' && clip === spec.seed ? { clipboard: clip, text: state.text } : false;
        }, `${spec.id}: Ctrl+X empties editor and copies cut text to Win32 clipboard`, 3000, () => inspectEditor(spec.id));

        // 5. Ctrl+V pastes a fresh sentinel from the Win32 OS clipboard.
        await clipboard.writeText(spec.paste);
        await ensureFocused(spec.id);
        await win32.chord(hwnd, [VK_CONTROL], VK_V);
        const afterPaste = await until(async () => {
          const state = await readEditor(spec.id);
          return state.text === spec.paste ? state : false;
        }, `${spec.id}: Ctrl+V pastes sentinel from Win32 clipboard`, 3000, () => inspectEditor(spec.id));

        // 6. Ctrl+Z reverts the paste back to the pre-paste empty state.
        await ensureFocused(spec.id);
        await win32.chord(hwnd, [VK_CONTROL], VK_Z);
        const afterUndoPaste = await until(async () => {
          const state = await readEditor(spec.id);
          return state.text === '' ? state : false;
        }, `${spec.id}: Ctrl+Z reverts paste to empty pre-paste state`, 3000, () => inspectEditor(spec.id));

        // 7. Ctrl+Y restores the pasted sentinel on Windows.
        await ensureFocused(spec.id);
        await win32.chord(hwnd, [VK_CONTROL], VK_Y);
        const afterRedoCtrlY = await until(async () => {
          const state = await readEditor(spec.id);
          return state.text === spec.paste ? state : false;
        }, `${spec.id}: Ctrl+Y restores pasted sentinel`, 3000, () => inspectEditor(spec.id));

        // 8. Ctrl+Z then Ctrl+Shift+Z also restores the pasted sentinel.
        await ensureFocused(spec.id);
        await win32.chord(hwnd, [VK_CONTROL], VK_Z);
        const afterSecondUndo = await until(async () => {
          const state = await readEditor(spec.id);
          return state.text === '' ? state : false;
        }, `${spec.id}: second Ctrl+Z reverts before Ctrl+Shift+Z`, 3000, () => inspectEditor(spec.id));

        await ensureFocused(spec.id);
        await win32.chord(hwnd, [VK_CONTROL, VK_SHIFT], VK_Z);
        const afterRedoCtrlShiftZ = await until(async () => {
          const state = await readEditor(spec.id);
          return state.text === spec.paste ? state : false;
        }, `${spec.id}: Ctrl+Shift+Z restores pasted sentinel`, 3000, () => inspectEditor(spec.id));

        editorReports.push({
          id: spec.id,
          kind: spec.kind,
          typed: afterType.text,
          typingUndoText: afterTypingUndo.text,
          typingRedoText: afterTypingRedo.text,
          selectAll: {
            selectionStart: afterSelectAll.selectionStart,
            selectionEnd: afterSelectAll.selectionEnd,
            selectedText: afterSelectAll.selectedText,
          },
          copy: afterCopy,
          cut: afterCut,
          pasteText: afterPaste.text,
          undoPasteText: afterUndoPaste.text,
          redoCtrlYText: afterRedoCtrlY.text,
          secondUndoText: afterSecondUndo.text,
          redoCtrlShiftZText: afterRedoCtrlShiftZ.text,
        });
      } catch (error) {
        const keyEvents = await content.executeJavaScript('window.__keyEvents');
        throw new Error(`${error.message}\nRecent DOM events: ${JSON.stringify(keyEvents.slice(-20))}`);
      }
    }

    // Verify titlebar menu button mousedown prevents focus theft from WebContentsView.
    await ensureFocused('composer');
    const titlebarFocusCheck = await window.webContents.executeJavaScript(`(() => {
      const buttons = [...document.querySelectorAll('.titlebar-menus .titlebar-menu-btn')];
      const results = buttons.map(btn => {
        const event = new MouseEvent('mousedown', { bubbles: true, cancelable: true, button: 0 });
        const notCancelled = btn.dispatchEvent(event);
        const rect = btn.getBoundingClientRect();
        return {
          menuId: btn.dataset.menuId,
          label: btn.textContent,
          defaultPrevented: event.defaultPrevented && !notCancelled,
          x: Math.round(rect.left + rect.width / 2),
          y: Math.round(rect.top + rect.height / 2),
        };
      });
      return {
        shellActiveTag: document.activeElement?.tagName ?? null,
        buttons: results,
      };
    })()`);
    assert.equal(titlebarFocusCheck.buttons.length, 4);
    for (const button of titlebarFocusCheck.buttons) {
      assert.equal(button.defaultPrevented, true, `mousedown on ${button.menuId} must call preventDefault()`);
    }
    assert.equal(titlebarFocusCheck.shellActiveTag, 'BODY');

    const firstBtn = titlebarFocusCheck.buttons[0];
    window.webContents.sendInputEvent({ type: 'mouseDown', x: firstBtn.x, y: firstBtn.y, button: 'left', clickCount: 1 });
    window.webContents.sendInputEvent({ type: 'mouseUp', x: firstBtn.x + 320, y: firstBtn.y, button: 'left', clickCount: 1 });
    await delay(40);
    const shellActiveAfterMouseDown = await window.webContents.executeJavaScript('document.activeElement?.tagName ?? null');
    const composerAfterMouseDown = await readEditor('composer');
    assert.equal(shellActiveAfterMouseDown, 'BODY', 'private shell menu button must not take activeElement');
    assert.equal(composerAfterMouseDown.activeId, 'composer', 'WebContentsView activeElement must stay on #composer');

    // Verify Ctrl+= then Ctrl+0 via Win32 SendInput while focused in #composer triggers View zoom (1.0 -> 1.1 -> 1.0).
    await ensureFocused('composer');
    const readZoomMetrics = async () => {
      const [viewMetrics, shellMetrics] = await Promise.all([
        content.executeJavaScript('({ width: innerWidth, dpr: devicePixelRatio })'),
        window.webContents.executeJavaScript('({ width: innerWidth, dpr: devicePixelRatio })'),
      ]);
      return {
        contentZoomFactor: Number(content.getZoomFactor().toFixed(4)),
        contentDpr: Number(viewMetrics.dpr.toFixed(4)),
        contentInnerWidth: viewMetrics.width,
        shellZoomFactor: Number(window.webContents.getZoomFactor().toFixed(4)),
        shellDpr: Number(shellMetrics.dpr.toFixed(4)),
        shellInnerWidth: shellMetrics.width,
      };
    };

    const zoomInitial = await readZoomMetrics();
    assert.equal(zoomInitial.contentZoomFactor, 1);
    assert.equal(zoomInitial.shellZoomFactor, 1);

    await win32.chord(hwnd, [VK_CONTROL], VK_OEM_PLUS);
    const zoomInMetrics = await until(async () => {
      const m = await readZoomMetrics();
      return Math.abs(m.contentZoomFactor - 1.1) < 0.01 && Math.abs(m.contentDpr - zoomInitial.shellDpr * 1.1) < 0.02
        ? m
        : false;
    }, 'Ctrl+= via Win32 SendInput zooms WebContentsView to 1.1x', 3000, readZoomMetrics);
    assert.equal(zoomInMetrics.shellZoomFactor, 1);
    assert.equal(zoomInMetrics.shellDpr, zoomInitial.shellDpr);

    await ensureFocused('composer');
    await win32.chord(hwnd, [VK_CONTROL], VK_0);
    const zoomResetMetrics = await until(async () => {
      const m = await readZoomMetrics();
      return Math.abs(m.contentZoomFactor - 1) < 0.01 && Math.abs(m.contentDpr - zoomInitial.shellDpr) < 0.02
        ? m
        : false;
    }, 'Ctrl+0 via Win32 SendInput resets WebContentsView to 1.0x', 3000, readZoomMetrics);
    assert.equal(zoomResetMetrics.shellZoomFactor, 1);
    assert.equal(zoomResetMetrics.shellDpr, zoomInitial.shellDpr);

    const report = {
      electron: process.versions.electron,
      platform: process.platform,
      arch: process.arch,
      hwnd,
      win32Metrics: win32.metrics,
      applicationMenuLabels: menuLabels,
      hasEditMenu: menuLabels.includes('Edit'),
      isMenuBarVisible: window.isMenuBarVisible(),
      editors: editorReports,
      titlebarFocusPreservation: {
        shellActiveBefore: titlebarFocusCheck.shellActiveTag,
        shellActiveAfterMouseDown,
        contentActiveAfterMouseDown: composerAfterMouseDown.activeId,
        buttons: titlebarFocusCheck.buttons,
      },
      viewZoomAccelerators: {
        initial: zoomInitial,
        afterCtrlEquals: zoomInMetrics,
        afterCtrlZero: zoomResetMetrics,
      },
    };

    await writeFile(path.join(home, 'editing-shortcuts-report.json'), JSON.stringify(report, null, 2));
    await win32.stop();
    win32 = null;
    server.close();
    server = null;
    clearTimeout(watchdog);
    window.close();
  } catch (error) {
    clearTimeout(watchdog);
    if (win32) await win32.stop().catch(() => {});
    if (server) server.close();
    console.error(error);
    app.exit(1);
  }
}

void run();
