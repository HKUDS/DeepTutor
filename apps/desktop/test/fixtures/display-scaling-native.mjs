import assert from 'node:assert/strict';
import { once } from 'node:events';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { registerHooks } from 'node:module';
import path from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';
import { app, BrowserWindow, Menu, screen } from 'electron';
import { minWindowSize } from '../../src/window-bounds.mjs';
import { startWin32Helper } from './win32-native-helpers.mjs';

const home = process.env.OPEN_DEEPTUTOR_TEST_HOME;
const mode = process.env.DISPLAY_TEST_MODE;
assert.ok(home && mode, 'Run this fixture through display-scaling-native.test.mjs');

// Must match HEADER_HEIGHT in src/main.mjs and .titlebar height in src/shell.css on Windows.
const WINDOWS_HEADER_HEIGHT = 38;
const CAPTION_CLEARANCE_PX = 140;

if (mode === 'probe') {
  app.setPath('userData', path.join(home, 'probe-profile'));
  app.whenReady().then(async () => {
    const win32 = await startWin32Helper();
    try {
      const primary = screen.getPrimaryDisplay();
      const allDisplays = screen.getAllDisplays();
      const payload = {
        electron: process.versions.electron,
        primaryScaleFactor: primary.scaleFactor,
        primaryBounds: primary.bounds,
        primaryWorkArea: primary.workArea,
        electronDisplayCount: allDisplays.length,
        win32Metrics: win32.metrics,
      };
      await writeFile(path.join(home, 'probe.json'), JSON.stringify(payload, null, 2));
    } finally {
      await win32.stop();
    }
    app.exit(0);
  }).catch(error => {
    console.error(error);
    app.exit(1);
  });
} else {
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

  runAppScenario(mainURL).catch(error => {
    console.error(error);
    app.exit(1);
  });
}

async function until(check, label, timeoutMs = 5000) {
  const deadline = Date.now() + timeoutMs;
  let lastError;
  while (Date.now() < deadline) {
    try {
      const value = await check();
      if (value) return value;
    } catch (error) {
      lastError = error;
    }
    await delay(25);
  }
  const suffix = lastError ? ` (${lastError.message})` : '';
  assert.fail(`Timed out: ${label}${suffix}`);
}

function assertBoundsNear(actual, expected, label, tolerance = 2) {
  for (const key of ['x', 'y', 'width', 'height']) {
    assert.ok(
      Math.abs(actual[key] - expected[key]) <= tolerance,
      `${label}: ${key} actual=${actual[key]} expected=${expected[key]} (tol=${tolerance})`,
    );
  }
}

function matchDisplay(rect, list) {
  let best = list[0];
  let bestArea = -1;
  let bestDist = Infinity;
  const cx = rect.x + rect.width / 2;
  const cy = rect.y + rect.height / 2;
  for (const candidate of list) {
    const b = candidate.bounds;
    const ox = Math.max(0, Math.min(rect.x + rect.width, b.x + b.width) - Math.max(rect.x, b.x));
    const oy = Math.max(0, Math.min(rect.y + rect.height, b.y + b.height) - Math.max(rect.y, b.y));
    const area = ox * oy;
    const dcx = b.x + b.width / 2;
    const dcy = b.y + b.height / 2;
    const dist = (cx - dcx) ** 2 + (cy - dcy) ** 2;
    if (area > bestArea || (area === bestArea && dist < bestDist)) {
      best = candidate;
      bestArea = area;
      bestDist = dist;
    }
  }
  return best;
}

async function measureChromeAndView(window, contentView) {
  const contentBounds = window.getContentBounds();
  const viewBounds = contentView.getBounds();
  const [shellInfo, viewInfo] = await Promise.all([
    window.webContents.executeJavaScript(`(() => {
      const root = document.documentElement;
      const titlebar = document.querySelector('.titlebar');
      const nav = document.getElementById('titlebar-menus');
      const buttons = [...document.querySelectorAll('.titlebar-menus .titlebar-menu-btn')];
      const navRect = nav.getBoundingClientRect();
      const titleRect = titlebar.getBoundingClientRect();
      const btnRects = buttons.map(b => {
        const r = b.getBoundingClientRect();
        return { id: b.dataset.menuId, label: b.textContent, left: r.left, right: r.right, top: r.top, bottom: r.bottom, height: r.height };
      });
      return {
        dpr: devicePixelRatio,
        innerWidth,
        innerHeight,
        theme: root.dataset.theme,
        palette: root.dataset.palette,
        titlebarHeight: titleRect.height,
        titlebarBg: getComputedStyle(titlebar).backgroundColor,
        menusRect: {
          left: navRect.left,
          right: navRect.right,
          top: navRect.top,
          bottom: navRect.bottom,
          width: navRect.width,
          height: navRect.height,
          scrollWidth: nav.scrollWidth,
          clientWidth: nav.clientWidth,
        },
        buttons: btnRects,
      };
    })()`),
    contentView.webContents.executeJavaScript('({ dpr: devicePixelRatio, innerWidth, innerHeight })'),
  ]);
  return {
    windowBounds: window.getBounds(),
    normalBounds: window.getNormalBounds(),
    contentBounds,
    viewBounds,
    shellZoomFactor: window.webContents.getZoomFactor(),
    viewZoomFactor: contentView.webContents.getZoomFactor(),
    shellInfo,
    viewInfo,
  };
}

function assertViewAndTitlebarLayout(snapshot, expectedScale, expectedTheme, stateLabel) {
  const { contentBounds, viewBounds, shellInfo, viewInfo } = snapshot;
  assert.ok(Math.abs(shellInfo.dpr - expectedScale) < 0.02, `${stateLabel}: shell DPR ${shellInfo.dpr} !== ${expectedScale}`);
  assert.ok(Math.abs(viewInfo.dpr - expectedScale) < 0.02, `${stateLabel}: view DPR ${viewInfo.dpr} !== ${expectedScale}`);
  assert.equal(shellInfo.palette, expectedTheme, `${stateLabel}: expected palette ${expectedTheme}`);
  assert.equal(shellInfo.theme, expectedTheme === 'dark' ? 'dark' : 'light', `${stateLabel}: expected shell theme`);

  assert.equal(viewBounds.x, 0, `${stateLabel}: WebContentsView x`);
  assert.equal(viewBounds.y, WINDOWS_HEADER_HEIGHT, `${stateLabel}: WebContentsView y`);
  assert.ok(Math.abs(viewBounds.width - contentBounds.width) <= 1, `${stateLabel}: WebContentsView width ${viewBounds.width} vs ${contentBounds.width}`);
  assert.ok(
    Math.abs(viewBounds.height - (contentBounds.height - WINDOWS_HEADER_HEIGHT)) <= 1,
    `${stateLabel}: WebContentsView height ${viewBounds.height} vs ${contentBounds.height - WINDOWS_HEADER_HEIGHT}`,
  );

  assert.equal(shellInfo.buttons.length, 4, `${stateLabel}: 4 titlebar menu buttons`);
  assert.ok(shellInfo.menusRect.height > 0 && shellInfo.menusRect.height <= 36,
    `${stateLabel}: #titlebar-menus height ${shellInfo.menusRect.height} must be <= 36`);
  assert.ok(Math.abs(shellInfo.titlebarHeight - WINDOWS_HEADER_HEIGHT) <= 1,
    `${stateLabel}: .titlebar height ${shellInfo.titlebarHeight}`);
  assert.ok(
    shellInfo.menusRect.right <= shellInfo.innerWidth - CAPTION_CLEARANCE_PX,
    `${stateLabel}: #titlebar-menus right (${shellInfo.menusRect.right}) must clear caption overlay (${shellInfo.innerWidth - CAPTION_CLEARANCE_PX})`,
  );
  assert.ok(
    shellInfo.menusRect.scrollWidth <= shellInfo.menusRect.clientWidth + 1,
    `${stateLabel}: #titlebar-menus clipped (${shellInfo.menusRect.scrollWidth} > ${shellInfo.menusRect.clientWidth})`,
  );
  const tops = shellInfo.buttons.map(b => b.top);
  const bottoms = shellInfo.buttons.map(b => b.bottom);
  assert.ok(Math.max(...bottoms) - Math.min(...tops) <= 28, `${stateLabel}: titlebar buttons wrapped onto multiple lines`);

  const rgbMatch = /^rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)/.exec(shellInfo.titlebarBg || '');
  assert.ok(rgbMatch, `${stateLabel}: readable titlebar background (${shellInfo.titlebarBg})`);
  const lum = (0.2126 * Number(rgbMatch[1]) + 0.7152 * Number(rgbMatch[2]) + 0.0722 * Number(rgbMatch[3])) / 255;
  if (expectedTheme === 'dark') {
    assert.ok(lum < 0.25, `${stateLabel}: dark titlebar background (${shellInfo.titlebarBg}) must stay dark`);
  } else {
    assert.ok(lum > 0.75, `${stateLabel}: light titlebar background (${shellInfo.titlebarBg}) must stay light`);
  }
}

async function runAppScenario(mainURL) {
  const watchdog = setTimeout(() => {
    console.error(`Display scaling fixture (${mode}) timed out`);
    app.exit(1);
  }, 55_000);

  let server;
  try {
    await app.whenReady();

    let topology = null;
    if (mode === 'mixed-dpi') {
      const scenario = process.env.MIXED_DPI_SCENARIO;
      const realPrimary = screen.getPrimaryDisplay();
      const primary = {
        ...realPrimary,
        id: 101,
        scaleFactor: 1,
        bounds: { x: 0, y: 0, width: 1920, height: 1080 },
        workArea: { x: 0, y: 0, width: 1920, height: 1040 },
      };
      const standardSecondary = {
        ...realPrimary,
        id: 202,
        scaleFactor: 1.5,
        bounds: { x: 1920, y: 0, width: 1280, height: 720 },
        workArea: { x: 1920, y: 0, width: 1280, height: 680 },
      };
      const compactSecondary = {
        ...realPrimary,
        id: 203,
        scaleFactor: 1.5,
        bounds: { x: 1920, y: 0, width: 760, height: 560 },
        workArea: { x: 1920, y: 0, width: 760, height: 520 },
      };
      const secondary = scenario.startsWith('compact-') ? compactSecondary : standardSecondary;
      const startsSingleDisplay = scenario.endsWith('-reopen') || scenario === 'offline-unplug-reopen';
      topology = {
        scenario,
        realOsPrimary: {
          scaleFactor: realPrimary.scaleFactor,
          bounds: realPrimary.bounds,
          workArea: realPrimary.workArea,
        },
        primary,
        secondary,
        activeDisplays: startsSingleDisplay ? [primary] : [primary, secondary],
      };
      screen.getPrimaryDisplay = () => topology.primary;
      screen.getAllDisplays = () => [...topology.activeDisplays];
      screen.getDisplayMatching = rect => matchDisplay(rect, topology.activeDisplays);
    }

    const theme = process.env.DISPLAY_TEST_THEME || 'snow';
    const settingsDir = path.join(home, 'workspace', 'data', 'user', 'settings');
    await mkdir(settingsDir, { recursive: true });
    await writeFile(path.join(settingsDir, 'interface.json'), JSON.stringify({ language: 'en', theme }));

    server = createServer((_req, res) => {
      res.setHeader('Content-Type', 'text/html; charset=utf-8');
      // Mirror web/components/ThemeScript.tsx: theme comes solely from localStorage and deeptutor:theme events.
      res.end(`<!doctype html><html><head><title>Scaling check</title><style>
        html, body { margin: 0; height: 100%; background: #f5f2ea; }
        html.theme-snow, html.theme-snow body { background: #f7f7f8; }
        html.dark, html.dark body { background: #171719; }
        html.theme-glass, html.theme-glass body { background: radial-gradient(circle at top, #1f1b38, #0e0d1a); }
      </style><script>
        function applyStoredTheme() {
          const pref = localStorage.getItem('deeptutor-theme') || 'snow';
          const resolved = pref === 'system'
            ? (window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'snow')
            : pref;
          const html = document.documentElement;
          html.classList.remove('dark', 'theme-glass', 'theme-snow');
          if (resolved === 'dark') html.classList.add('dark');
          else if (resolved === 'glass') html.classList.add('dark', 'theme-glass');
          else if (resolved === 'snow') html.classList.add('theme-snow');
        }
        applyStoredTheme();
        window.addEventListener('deeptutor:theme', applyStoredTheme);
      </script></head><body><main>Scaling check</main></body></html>`);
    });
    server.listen(0, '127.0.0.1');
    await once(server, 'listening');
    process.env.OPEN_DEEPTUTOR_NATIVE_TEST_URL = `http://127.0.0.1:${server.address().port}`;

    const created = once(app, 'browser-window-created');
    await import(mainURL);
    const [, window] = await created;
    assert.ok(window instanceof BrowserWindow);

    const contentView = await until(() => {
      const view = window.contentView.children.find(child => child.webContents?.getURL().endsWith('/chat'));
      const zoomIn = Menu.getApplicationMenu()?.items.find(item => item.label === 'View')
        ?.submenu.items.find(item => item.label === 'Zoom In');
      return zoomIn?.enabled && view;
    }, 'WebContentsView mounted at /chat', 12_000);

    await until(
      () => window.webContents.executeJavaScript("document.querySelectorAll('.titlebar-menus .titlebar-menu-btn').length === 4"),
      '4 titlebar menu buttons rendered',
    );

    if (mode === 'scale') {
      const expectedScale = Number(process.env.DISPLAY_TEST_SCALE);
      const cycle = Number(process.env.DISPLAY_TEST_CYCLE);
      const primary = screen.getPrimaryDisplay();
      assert.ok(
        Math.abs(primary.scaleFactor - expectedScale) < 0.02,
        `Primary display scaleFactor ${primary.scaleFactor} !== ${expectedScale}`,
      );

      const waitLayoutSettled = () => until(async () => {
        const snap = await measureChromeAndView(window, contentView);
        const rgb = /^rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)/.exec(snap.shellInfo.titlebarBg || '');
        const lum = rgb ? (0.2126 * Number(rgb[1]) + 0.7152 * Number(rgb[2]) + 0.0722 * Number(rgb[3])) / 255 : -1;
        const polarityOk = theme === 'dark' ? (lum >= 0 && lum < 0.25) : lum > 0.75;
        const matches = snap.viewBounds.x === 0
          && snap.viewBounds.y === WINDOWS_HEADER_HEIGHT
          && Math.abs(snap.viewBounds.width - snap.contentBounds.width) <= 1
          && Math.abs(snap.viewBounds.height - (snap.contentBounds.height - WINDOWS_HEADER_HEIGHT)) <= 1
          && snap.shellInfo.palette === theme
          && polarityOk;
        return matches ? snap : false;
      }, `scale=${expectedScale} cycle=${cycle} layout settled`);

      const normalSnap = await waitLayoutSettled();
      assertViewAndTitlebarLayout(normalSnap, expectedScale, theme, `scale=${expectedScale} cycle=${cycle} normal`);

      let maximizedSnap = null;
      let unmaximizedSnap = null;
      let zoom125Snap = null;
      let targetBounds;

      if (cycle === 0) {
        window.maximize();
        await until(() => window.isMaximized(), 'maximize window');
        maximizedSnap = await waitLayoutSettled();
        assertViewAndTitlebarLayout(maximizedSnap, expectedScale, theme, `scale=${expectedScale} maximized`);

        window.unmaximize();
        await until(() => !window.isMaximized(), 'unmaximize window');
        unmaximizedSnap = await waitLayoutSettled();
        assertViewAndTitlebarLayout(unmaximizedSnap, expectedScale, theme, `scale=${expectedScale} unmaximized`);

        // Exercise 1.25x content zoom composition (1.0 -> 1.1 -> 1.25 -> 1.0).
        const clickViewItem = label => {
          const item = Menu.getApplicationMenu().items.find(i => i.label === 'View')
            .submenu.items.find(i => i.label === label);
          assert.ok(item?.enabled, `View -> ${label} enabled`);
          item.click({}, window, contentView.webContents);
        };
        clickViewItem('Zoom In');
        clickViewItem('Zoom In');
        zoom125Snap = await until(async () => {
          const snap = await measureChromeAndView(window, contentView);
          return Math.abs(snap.viewInfo.dpr - expectedScale * 1.25) < 0.02 ? snap : false;
        }, `scale=${expectedScale} content zoom 1.25x`);
        assert.ok(Math.abs(zoom125Snap.shellInfo.dpr - expectedScale) < 0.02, 'private shell DPR must stay unzoomed');
        assert.equal(zoom125Snap.shellZoomFactor, 1);

        clickViewItem('Actual Size');
        await until(async () => {
          const snap = await measureChromeAndView(window, contentView);
          return Math.abs(snap.viewInfo.dpr - expectedScale) < 0.02;
        }, `scale=${expectedScale} reset content zoom to 1.0x`);

        // Set deterministic normal bounds inside primary.workArea for the 3-cycle cold-start drift check.
        const area = primary.workArea;
        const { minWidth, minHeight } = minWindowSize(area);
        const marginX = Math.min(24, Math.max(0, Math.floor((area.width - minWidth) / 2)));
        const marginY = Math.min(24, Math.max(0, Math.floor((area.height - minHeight) / 2)));
        const desired = {
          x: area.x + marginX,
          y: area.y + marginY,
          width: Math.min(960, Math.max(minWidth, area.width - marginX * 2)),
          height: Math.min(640, Math.max(minHeight, area.height - marginY * 2)),
        };
        window.setBounds(desired);
        await delay(80);
        targetBounds = window.getNormalBounds();
        await writeFile(path.join(home, 'target-bounds.json'), JSON.stringify(targetBounds, null, 2));
      } else {
        targetBounds = JSON.parse(await readFile(path.join(home, 'target-bounds.json'), 'utf8'));
        const restored = window.getNormalBounds();
        assertBoundsNear(restored, targetBounds, `scale=${expectedScale} reopen#${cycle}`);
        assert.equal(window.isMaximized(), false);
      }

      const cycleReport = {
        scale: expectedScale,
        cycle,
        theme,
        primaryScaleFactor: primary.scaleFactor,
        primaryWorkArea: primary.workArea,
        targetBounds,
        observedNormalBounds: window.getNormalBounds(),
        driftFromTarget: {
          x: window.getNormalBounds().x - targetBounds.x,
          y: window.getNormalBounds().y - targetBounds.y,
          width: window.getNormalBounds().width - targetBounds.width,
          height: window.getNormalBounds().height - targetBounds.height,
        },
        normal: {
          shellDpr: normalSnap.shellInfo.dpr,
          viewDpr: normalSnap.viewInfo.dpr,
          contentBounds: normalSnap.contentBounds,
          viewBounds: normalSnap.viewBounds,
          menusRect: normalSnap.shellInfo.menusRect,
          innerWidth: normalSnap.shellInfo.innerWidth,
          captionClearancePx: normalSnap.shellInfo.innerWidth - normalSnap.shellInfo.menusRect.right,
          titlebarBg: normalSnap.shellInfo.titlebarBg,
        },
        maximizedViewBounds: maximizedSnap?.viewBounds ?? null,
        unmaximizedViewBounds: unmaximizedSnap?.viewBounds ?? null,
        zoom125: zoom125Snap
          ? {
              shellDpr: zoom125Snap.shellInfo.dpr,
              viewDpr: zoom125Snap.viewInfo.dpr,
              viewZoomFactor: zoom125Snap.viewZoomFactor,
            }
          : null,
      };
      await writeFile(path.join(home, `cycle-${cycle}.json`), JSON.stringify(cycleReport, null, 2));
    } else if (mode === 'mixed-dpi') {
      const { scenario, primary, secondary } = topology;
      const area = primary.workArea;

      const assertReachableOnPrimary = (bounds, label) => {
        assert.ok(bounds.x >= area.x - 2, `${label}: x=${bounds.x} >= ${area.x}`);
        assert.ok(bounds.y >= area.y - 2, `${label}: y=${bounds.y} >= ${area.y}`);
        assert.ok(bounds.x + bounds.width <= area.x + area.width + 2,
          `${label}: right=${bounds.x + bounds.width} <= ${area.x + area.width}`);
        assert.ok(bounds.y + bounds.height <= area.y + area.height + 2,
          `${label}: bottom=${bounds.y + bounds.height} <= ${area.y + area.height}`);
        assert.ok(
          bounds.y >= area.y && bounds.y <= area.y + area.height - 60,
          `${label}: titlebar y=${bounds.y} reachable inside primary workArea`,
        );
      };

      if (scenario === 'offline-unplug-reopen') {
        const reopened = window.getNormalBounds();
        assertReachableOnPrimary(reopened, 'offline-unplug-reopen');
        assert.ok(reopened.width >= 820 - 2 && reopened.height >= 560 - 2,
          `offline-unplug-reopen restored normal minSize: ${JSON.stringify(reopened)}`);
        await writeFile(
          path.join(home, 'mixed-observed.json'),
          JSON.stringify({ scenario, recoveredNormalBounds: reopened, realOsPrimary: topology.realOsPrimary }, null, 2),
        );
      } else if (scenario.endsWith('-reopen')) {
        const prev = JSON.parse(await readFile(path.join(home, 'mixed-observed.json'), 'utf8'));
        const reopened = window.getNormalBounds();
        assertBoundsNear(reopened, prev.recoveredNormalBounds, `${scenario}: cold-start bounds`);
        assertReachableOnPrimary(reopened, `${scenario}: reachable titlebar`);
        await writeFile(
          path.join(home, 'mixed-reopen.json'),
          JSON.stringify({ scenario, reopenedNormalBounds: reopened, isMaximized: window.isMaximized() }, null, 2),
        );
      } else if (scenario === 'compact-hidpi-unplug') {
        // Move onto compact 150% secondary display (workArea 760x520 < 820x560).
        window.setBounds({ x: secondary.workArea.x + 20, y: secondary.workArea.y + 20, width: 860, height: 580 });
        window.emit('moved');
        await delay(100);
        screen.emit('display-metrics-changed', {}, secondary, ['workArea', 'scaleFactor']);
        const onCompact = await until(() => {
          const b = window.getBounds();
          const fits = b.x >= secondary.workArea.x - 2
            && b.y >= secondary.workArea.y - 2
            && b.width <= secondary.workArea.width + 2
            && b.height <= secondary.workArea.height + 2;
          return fits ? { bounds: b, minSize: window.getMinimumSize() } : false;
        }, 'window fits compact 150% secondary workArea (760x520)');

        // Unplug compact 150% secondary display; verify clamp + minSize restoration onto 100% primary.
        topology.activeDisplays = [primary];
        screen.emit('display-removed', {}, secondary);
        const recovered = await until(() => {
          const b = window.getBounds();
          const inside = b.x >= area.x - 2
            && b.y >= area.y - 2
            && b.x + b.width <= area.x + area.width + 2
            && b.y + b.height <= area.y + area.height + 2
            && b.width >= 820 - 2
            && b.height >= 560 - 2;
          return inside ? { bounds: b, normalBounds: window.getNormalBounds(), minSize: window.getMinimumSize() } : false;
        }, 'compact secondary unplug expands minSize and clamps onto 100% primary');
        assertReachableOnPrimary(recovered.normalBounds, 'compact-hidpi-unplug');

        await writeFile(
          path.join(home, 'mixed-observed.json'),
          JSON.stringify({
            scenario,
            secondaryWorkArea: secondary.workArea,
            secondaryScaleFactor: secondary.scaleFactor,
            onSecondaryCompact: onCompact,
            recoveredOnPrimary: recovered,
            recoveredNormalBounds: recovered.normalBounds,
          }, null, 2),
        );
      } else {
        // Standard 100% primary + 150% secondary unplug across normal, minimized, maximized, fullscreen.
        const onSecondaryTarget = { x: secondary.workArea.x + 60, y: secondary.workArea.y + 36, width: 860, height: 580 };
        window.setBounds(onSecondaryTarget);
        window.emit('moved');
        await delay(90);
        const beforeStateBounds = window.getBounds();

        if (scenario === 'unplug-minimized') {
          window.minimize();
          await until(() => window.isMinimized(), 'enter minimized on secondary');
        } else if (scenario === 'unplug-maximized') {
          window.maximize();
          await until(() => window.isMaximized(), 'enter maximized on secondary');
        } else if (scenario === 'unplug-fullscreen') {
          window.setFullScreen(true);
          await until(() => window.isFullScreen(), 'enter fullscreen on secondary');
        }

        // Unplug 150% secondary display while in the target window state.
        topology.activeDisplays = [primary];
        screen.emit('display-removed', {}, secondary);
        await delay(150);

        if (scenario === 'unplug-minimized') {
          assert.equal(window.isMinimized(), true);
          window.restore();
        } else if (scenario === 'unplug-maximized') {
          assert.equal(window.isMaximized(), true);
          window.unmaximize();
        } else if (scenario === 'unplug-fullscreen') {
          assert.equal(window.isFullScreen(), true);
          window.setFullScreen(false);
        }

        await until(
          () => !window.isMinimized() && !window.isMaximized() && !window.isFullScreen(),
          `${scenario}: return to normal window state`,
        );

        const recoveredBounds = await until(() => {
          const b = window.getBounds();
          const inside = b.x >= area.x - 2
            && b.y >= area.y - 2
            && b.x + b.width <= area.x + area.width + 2
            && b.y + b.height <= area.y + area.height + 2;
          return inside ? b : false;
        }, `${scenario}: clamped inside surviving 100% primary workArea`);
        const recoveredNormal = window.getNormalBounds();
        assertReachableOnPrimary(recoveredNormal, scenario);

        const viewCheck = await until(async () => {
          const cb = window.getContentBounds();
          const vb = contentView.getBounds();
          return vb.y === WINDOWS_HEADER_HEIGHT
            && Math.abs(vb.width - cb.width) <= 1
            && Math.abs(vb.height - (cb.height - WINDOWS_HEADER_HEIGHT)) <= 1
            ? { contentBounds: cb, viewBounds: vb }
            : false;
        }, `${scenario}: WebContentsView layout after unplug recovery`);

        await writeFile(
          path.join(home, 'mixed-observed.json'),
          JSON.stringify({
            scenario,
            primaryDisplay: { scaleFactor: primary.scaleFactor, workArea: primary.workArea },
            secondaryDisplay: { scaleFactor: secondary.scaleFactor, workArea: secondary.workArea },
            beforeUnplugBounds: beforeStateBounds,
            recoveredBounds,
            recoveredNormalBounds: recoveredNormal,
            postRecoveryViewLayout: viewCheck,
          }, null, 2),
        );
      }
    }

    server.close();
    server = null;
    clearTimeout(watchdog);
    window.close();
  } catch (error) {
    clearTimeout(watchdog);
    if (server) server.close();
    console.error(error);
    app.exit(1);
  }
}
