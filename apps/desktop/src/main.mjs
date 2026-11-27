import { app, BrowserWindow, WebContentsView, Menu, ipcMain, shell, dialog, session, nativeTheme, screen } from 'electron';
import { fork } from 'node:child_process';
import { watch } from 'node:fs';
import { mkdir, readFile, writeFile, rename, cp, appendFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { installBundle, bundleConfig, startupRuntime } from './bundles.mjs';
import { externalURL } from './config.mjs';
import { resolveLanguage, translate } from './i18n.mjs';
import { WINDOWS, agentMarker, edition, targetId } from './platform.mjs';
import { minWindowSize, restoreWindowBounds } from './window-bounds.mjs';
import { killTree, withinTime } from './processes.mjs';

app.setName('Open DeepTutor');
if (WINDOWS) app.setAppUserModelId('org.deeptutor.open-desktop');
const EDITION = edition();
const sourceDirectory = path.dirname(fileURLToPath(import.meta.url));
const shellURL = pathToFileURL(path.join(sourceDirectory, 'index.html')).href;
// Runtimes are large and machine-specific, so Windows keeps them out of the roaming profile.
const userRoot = process.env.OPEN_DEEPTUTOR_TEST_HOME
  || path.join(WINDOWS ? process.env.LOCALAPPDATA ?? app.getPath('appData') : app.getPath('appData'), 'Open DeepTutor');
app.setPath('userData', userRoot);
const runtimeHome = path.join(userRoot, 'workspace');
const logPath = path.join(userRoot, 'logs/runtime.log');
const activeFile = path.join(userRoot, 'active.json');
const windowStateFile = path.join(userRoot, 'window-state.json');
const transactionFile = path.join(userRoot, 'upgrade.json');
// DeepTutor's own Settings page writes the interface language and theme here.
const interfaceFile = path.join(runtimeHome, 'data/user/settings/interface.json');
const seed = app.isPackaged ? path.join(process.resourcesPath, 'seed/runtime.json') : path.join(sourceDirectory, '../.local', targetId(), 'seed/runtime.json');
const publicKey = await readFile(path.join(sourceDirectory, '../assets/runtime-public.pem'), 'utf8');
// macOS draws the shell's own title bar under the traffic lights; Windows keeps its native frame and menu bar.
const HEADER_HEIGHT = WINDOWS ? 0 : 44;
const BACKGROUND = { light: '#ffffff', dark: '#161618' };
const CONTENT_LOAD_TIMEOUT_MS = 60000;
let window;
let view;
let contentVisible = false;
let worker;
let state = { phase: 'starting', step: 'opening' };
let ui = { language: 'en', theme: 'light' };
let interfaceWatcher;
let interfaceTimer;
let windowStateTimer;
let windowStateSnapshot;
let windowStateWrite = Promise.resolve();
let layoutTimer;
let displaySyncTimer;
let displayClampPending = false;
let busy = false;
let quitting = false;
let exitAllowed = false;
let active;

const t = (key, values) => translate(ui.language, key, values);

async function writeJSON(file, data) {
  await mkdir(path.dirname(file), { recursive: true, mode: 0o700 });
  await writeFile(`${file}.tmp`, JSON.stringify(data, null, 2), { mode: 0o600 });
  await rename(`${file}.tmp`, file);
}

async function readJSON(file) {
  try { return JSON.parse(await readFile(file, 'utf8')); }
  catch (error) { if (error.code === 'ENOENT') return null; throw error; }
}

function coreVersion() {
  return active?.manifest.coreVersion ?? app.getVersion();
}

function defaultWindowBounds() {
  const { workArea } = screen.getPrimaryDisplay();
  const { minWidth, minHeight } = minWindowSize(workArea);
  const width = Math.min(1360, Math.max(minWidth, Math.round(workArea.width * 0.86)), workArea.width);
  const height = Math.min(900, Math.max(minHeight, Math.round(workArea.height * 0.86)), workArea.height);
  return {
    x: Math.round(workArea.x + (workArea.width - width) / 2),
    y: Math.round(workArea.y + (workArea.height - height) / 2),
    width,
    height,
    maximized: false,
  };
}

function resolveWindowBounds(saved) {
  if (!saved || ![saved.x, saved.y, saved.width, saved.height].every(Number.isFinite)) {
    return defaultWindowBounds();
  }
  const restored = restoreWindowBounds(saved, screen.getAllDisplays()) ?? defaultWindowBounds();
  return { ...restored, maximized: saved.maximized === true };
}

function persistWindowState(immediate = false) {
  if (!WINDOWS || !window || window.isDestroyed() || (quitting && !immediate)) return windowStateWrite;
  const minimized = window.isMinimized();
  const fullscreen = window.isFullScreen();
  if (!minimized && !fullscreen) {
    windowStateSnapshot = { ...window.getNormalBounds(), maximized: window.isMaximized() };
  } else if (immediate && minimized && !fullscreen) {
    // Win32 clears isMaximized() on minimize, but still exposes the normal bounds.
    windowStateSnapshot = { ...window.getNormalBounds(), maximized: windowStateSnapshot?.maximized === true };
  }
  if (!immediate && (minimized || fullscreen)) return windowStateWrite;
  clearTimeout(windowStateTimer);
  const payload = windowStateSnapshot;
  if (!payload) return windowStateWrite;
  const write = () => {
    windowStateWrite = windowStateWrite.then(() => writeJSON(windowStateFile, payload)).catch(console.error);
  };
  if (immediate) write();
  else windowStateTimer = setTimeout(write, 300);
  return windowStateWrite;
}

/** What the shell page shows, already in the user's language. */
function snapshot() {
  const failed = state.phase === 'error';
  return {
    phase: state.phase, step: state.step, contentVisible, theme: ui.theme, language: ui.language,
    title: failed ? t('errorTitle') : state.phase === 'stopped' ? t('stoppedTitle') : '',
    message: failed ? t('errorBody') : state.step ? t(state.step) : '',
    detail: failed ? state.message ?? '' : '',
    tagline: t('tagline'), slowHint: t('slowHint'), retry: t('retry'), logs: t('logs'),
    edition: `${EDITION.full} v${coreVersion()}`,
  };
}

function publish() {
  if (window && !window.isDestroyed() && !window.webContents.isDestroyed()) window.webContents.send('desktop:status', snapshot());
}

function status(next) {
  state = { ...state, ...next };
  if (next.phase && next.phase !== 'ready') hideContent();
  publish();
}

async function readInterface() {
  let saved;
  try { saved = await readJSON(interfaceFile) ?? {}; }
  catch { return ui; } // A half-written or hand-edited file keeps the current choice.
  const dark = saved.theme === 'dark' || (saved.theme === 'system' && nativeTheme.shouldUseDarkColors);
  return { language: resolveLanguage(saved.language), theme: dark ? 'dark' : 'light' };
}

async function refreshInterface() {
  const next = await readInterface();
  if (next.language === ui.language && next.theme === ui.theme) return;
  ui = next;
  buildMenu();
  window?.setBackgroundColor(BACKGROUND[ui.theme]);
  publish();
}

function watchInterface() {
  if (interfaceWatcher) return;
  try {
    // Settings are replaced atomically, so watch the folder rather than the file.
    interfaceWatcher = watch(path.dirname(interfaceFile), () => {
      clearTimeout(interfaceTimer);
      interfaceTimer = setTimeout(() => void refreshInterface(), 150);
    });
    interfaceWatcher.on('error', () => { interfaceWatcher?.close(); interfaceWatcher = undefined; });
  } catch { /* The folder appears after the core's first init; boot() tries again. */ }
}

function hideContent() {
  contentVisible = false;
  const current = view;
  view = undefined;
  if (!current) return;
  if (window && !window.isDestroyed()) {
    try { window.contentView.removeChildView(current); } catch { /* ignore */ }
  }
  if (!current.webContents.isDestroyed()) {
    current.webContents.close();
  }
}

function layout() {
  if (!view || !window || window.isDestroyed() || window.isMinimized()) return;
  const bounds = window.getContentBounds();
  if (bounds.width <= 0 || bounds.height <= HEADER_HEIGHT) return;
  view.setBounds({
    x: 0,
    y: HEADER_HEIGHT,
    width: bounds.width,
    height: bounds.height - HEADER_HEIGHT,
  });
}

function scheduleLayout() {
  layout();
  clearTimeout(layoutTimer);
  // Catch post-animation / post-DPI-change final bounds on Windows.
  layoutTimer = setTimeout(layout, 60);
}

function scheduleDisplayConstraints({ clampPosition = false } = {}) {
  // A topology change must survive minimize/maximize/fullscreen until normal bounds are editable.
  displayClampPending ||= clampPosition;
  clearTimeout(displaySyncTimer);
  // Win32 can ignore setBounds until the native restore transition has settled.
  displaySyncTimer = setTimeout(() => { syncDisplayConstraints(); persistWindowState(); }, 60);
}

function syncDisplayConstraints() {
  if (!window || window.isDestroyed() || window.isMinimized()) return;
  const currentBounds = window.getBounds();
  const display = screen.getDisplayMatching(currentBounds);
  const { workArea } = display;
  const { minWidth, minHeight } = minWindowSize(workArea);
  window.setMinimumSize(minWidth, minHeight);

  if (displayClampPending && !window.isMaximized() && !window.isFullScreen()) {
    displayClampPending = false;
    const width = Math.min(workArea.width, Math.max(minWidth, currentBounds.width));
    const height = Math.min(workArea.height, Math.max(minHeight, currentBounds.height));
    const x = Math.min(Math.max(currentBounds.x, workArea.x), workArea.x + workArea.width - width);
    const y = Math.min(Math.max(currentBounds.y, workArea.y), workArea.y + workArea.height - height);
    if (x !== currentBounds.x || y !== currentBounds.y || width !== currentBounds.width || height !== currentBounds.height) {
      window.setBounds({ x, y, width, height });
    }
  }
  scheduleLayout();
}

async function openContent(ready) {
  hideContent();
  const origin = new URL(ready.url).origin;
  const nextView = new WebContentsView({ webPreferences: {
    contextIsolation: true, sandbox: true, nodeIntegration: false, webSecurity: true,
    partition: 'persist:deeptutor',
  } });
  view = nextView;
  nextView.setBackgroundColor(BACKGROUND[ui.theme]);
  nextView.setVisible(false);
  const content = nextView.webContents;
  content.setWindowOpenHandler(({ url: target }) => {
    if (target.startsWith(origin + '/') || target.startsWith(`blob:${origin}/`)) {
      return { action: 'allow', overrideBrowserWindowOptions: {
        webPreferences: { contextIsolation: true, sandbox: true, nodeIntegration: false, webSecurity: true },
      } };
    }
    if (externalURL(target)) void shell.openExternal(target);
    return { action: 'deny' };
  });
  const restrict = (event, target) => {
    if (new URL(target).origin !== origin) {
      event.preventDefault();
      if (externalURL(target)) void shell.openExternal(target);
    }
  };
  content.on('will-navigate', restrict);
  content.on('will-redirect', restrict);
  content.on('will-attach-webview', event => event.preventDefault());
  content.on('render-process-gone', () => status({ phase: 'error', step: null, message: t('pageGone') }));
  // Mount and size while hidden so Next.js hydrates at the real viewport width without flashing white.
  window.contentView.addChildView(nextView);
  layout();
  // Load the canonical chat route directly; the Next.js root redirects to it.
  // The splash waits for this load, so a load that never settles must still end in Retry.
  await withinTime(content.loadURL(new URL('/chat', ready.url).href), CONTENT_LOAD_TIMEOUT_MS,
    `The learning space did not finish loading within ${CONTENT_LOAD_TIMEOUT_MS / 1000} seconds.`);
  if (view === nextView && !quitting) {
    layout();
    nextView.setVisible(true);
    contentVisible = true;
    status(ready);
    content.focus();
  }
}

function trustedShell(event) {
  if (event.sender !== window?.webContents || event.senderFrame !== window.webContents.mainFrame
    || event.senderFrame.url !== shellURL) throw new Error('Untrusted desktop IPC caller');
}

async function stopWorker() {
  const previous = worker;
  worker = undefined;
  if (!previous || previous.exitCode !== null) return;
  await new Promise(resolve => {
    // Windows cannot signal the worker, so a stuck worker is ended with its services.
    const force = () => { if (WINDOWS) killTree(previous.pid); else previous.kill('SIGTERM'); };
    const timer = setTimeout(force, 12000);
    previous.once('exit', () => { clearTimeout(timer); resolve(); });
    if (previous.connected) previous.send({ type: 'stop' });
    else force();
  });
}

async function launchRuntime(installed) {
  const config = bundleConfig(installed.destination, runtimeHome, installed.manifest.runtimeId);
  const child = fork(path.join(sourceDirectory, 'supervisor.mjs'), [], {
    execPath: config.nodePath, stdio: ['ignore', 'ignore', 'pipe', 'ipc'],
    env: { ...process.env, ELECTRON_RUN_AS_NODE: '' },
  });
  worker = child;
  child.stderr.on('data', chunk => console.error(chunk.toString()));
  return new Promise((resolve, reject) => {
    let ready = false;
    child.on('message', next => {
      if (worker !== child || quitting) return;
      if (next.phase === 'ready') {
        if (!ready) { ready = true; resolve(next); }
        return;
      }
      status(next);
      if (next.phase === 'error' && !ready) reject(new Error(next.message));
    });
    child.once('error', reject);
    child.once('exit', code => {
      if (worker !== child || quitting) return;
      status({ phase: 'error', step: null, message: t('workerExited', { code }) });
      if (!ready) reject(new Error(state.message));
    });
    child.send({ type: 'start', config, logPath, cachePath: path.join(userRoot, 'cache', installed.manifest.runtimeId) });
  });
}

async function recoverInterruptedUpgrade() {
  const transaction = await readJSON(transactionFile);
  if (!transaction || transaction.phase !== 'testing') return;
  status({ phase: 'starting', step: 'recovering' });
  if (transaction.backup) {
    try { await rename(runtimeHome, `${runtimeHome}.interrupted-${Date.now()}`); }
    catch (error) { if (error.code !== 'ENOENT') throw error; }
    await cp(transaction.backup, runtimeHome, { recursive: true });
  }
  await writeJSON(activeFile, transaction.previous);
  await writeJSON(transactionFile, { ...transaction, phase: 'recovered' });
}

async function logStartupFailure(error) {
  // Bundle extraction can fail before the supervisor creates the runtime log.
  console.error(error);
  try {
    await mkdir(path.dirname(logPath), { recursive: true });
    await appendFile(logPath, `\nDesktop startup failed: ${error.stack ?? error}\n`);
  } catch (logError) { console.error(logError); }
}

async function startupManifest() {
  const saved = await readJSON(activeFile);
  if (!saved) return { manifestFile: seed };
  // A missing or unreadable seed must not stop the installed core from starting.
  const bundled = await readJSON(seed).catch(error => { console.error(error); return null; });
  const { current, upgrade, seedError, replaceUntrusted } = startupRuntime({
    saved, seed: bundled, transaction: await readJSON(transactionFile), publicKey,
  });
  if (replaceUntrusted) return { manifestFile: seed, replaceUntrusted: true };
  if (seedError) console.error(seedError);
  const installed = path.join(userRoot, 'runtimes', current.runtimeId, 'installed.json');
  return upgrade ? { manifestFile: seed, previous: current, installed } : { manifestFile: installed };
}

async function boot() {
  if (busy || quitting) return;
  busy = true;
  let transaction;
  try {
    status({ phase: 'starting', step: 'starting' });
    await stopWorker();
    await recoverInterruptedUpgrade();
    const { manifestFile, previous, installed, replaceUntrusted } = await startupManifest();
    try { active = await installBundle(manifestFile, userRoot, publicKey, step => status({ step })); }
    catch (error) {
      if (!previous) throw error;
      // The bundled core could not be unpacked; keep starting the installed one.
      await logStartupFailure(error);
      active = await installBundle(installed, userRoot, publicKey, step => status({ step }));
    }
    if (quitting) return;
    if (replaceUntrusted || (previous && active.manifest.runtimeId !== previous.runtimeId)) {
      // The app was installed over an older core: switch to the bundled one with the
      // same backup and rollback as a manual update.
      status({ phase: 'starting', step: 'updating' });
      let backup = path.join(userRoot, 'backups', `before-${active.manifest.runtimeId}-${Date.now()}`);
      await mkdir(path.dirname(backup), { recursive: true });
      try { await cp(runtimeHome, backup, { recursive: true }); }
      catch (error) {
        // No workspace yet means nothing to restore on rollback.
        if (error.code !== 'ENOENT') throw error;
        backup = undefined;
      }
      transaction = { phase: 'testing', previous: previous ?? null, candidate: active.manifest, backup };
      await writeJSON(transactionFile, transaction);
    }
    const ready = await launchRuntime(active);
    if (quitting) return;
    await writeJSON(activeFile, active.manifest);
    if (transaction) await writeJSON(transactionFile, { ...transaction, phase: 'complete' });
    watchInterface();
    await refreshInterface();
    await openContent(ready);
  } catch (error) {
    if (quitting) return;
    await logStartupFailure(error);
    if (transaction) {
      // Restore the previous core and workspace; the next start uses them again.
      await stopWorker();
      try {
        await writeJSON(transactionFile, { ...transaction, failed: true });
        await recoverInterruptedUpgrade();
      }
      catch (recoveryError) { await logStartupFailure(recoveryError); }
    }
    status({ phase: 'error', step: null, message: error.message });
    await stopWorker();
  } finally { busy = false; }
}

async function installUpdate() {
  if (busy || quitting || !active) return;
  const choice = await dialog.showOpenDialog(window, { title: t('updateTitle'), properties: ['openFile'], filters: [{ name: t('updateFilter'), extensions: ['json'] }] });
  if (choice.canceled) return;
  const confirmation = await dialog.showMessageBox(window, {
    type: 'question', buttons: [t('cancel'), t('updateConfirm')], defaultId: 0, cancelId: 0,
    message: t('updateMessage'), detail: t('updateDetail'),
  });
  if (confirmation.response !== 1) return;
  busy = true;
  let transaction;
  try {
    const next = await installBundle(choice.filePaths[0], userRoot, publicKey);
    if (next.manifest.runtimeId === active.manifest.runtimeId) return;
    status({ phase: 'starting', step: 'updating' });
    await stopWorker();
    const backup = path.join(userRoot, 'backups', `before-${next.manifest.runtimeId}-${Date.now()}`);
    await mkdir(path.dirname(backup), { recursive: true });
    await cp(runtimeHome, backup, { recursive: true });
    transaction = { phase: 'testing', previous: active.manifest, candidate: next.manifest, backup };
    await writeJSON(transactionFile, transaction);
    const ready = await launchRuntime(next);
    await openContent(ready);
    await writeJSON(activeFile, next.manifest);
    await writeJSON(transactionFile, { ...transaction, phase: 'complete' });
    active = next;
    buildMenu();
    publish();
  } catch (error) {
    await stopWorker();
    if (transaction) await recoverInterruptedUpgrade();
    await dialog.showMessageBox(window, { type: 'error', message: t('updateFailed'), detail: error.message, buttons: [t('reopen')] });
    busy = false;
    await boot();
  } finally { busy = false; }
}

function buildMenu() {
  const about = { label: t('about'), click: () => dialog.showMessageBox(window, {
    message: `${EDITION.full} v${coreVersion()}`,
    detail: t('aboutDetail', { core: active?.manifest.coreVersion ?? '—', runtime: active?.manifest.runtimeId ?? '—' }),
  }) };
  Menu.setApplicationMenu(Menu.buildFromTemplate([
    { label: 'Open DeepTutor', submenu: WINDOWS ? [about, { type: 'separator' }, { role: 'quit', label: t('quit') }] : [
      about,
      { type: 'separator' },
      { role: 'hide', label: t('hide') }, { role: 'hideOthers', label: t('hideOthers') }, { role: 'unhide', label: t('showAll') },
      { type: 'separator' },
      { role: 'quit', label: t('quit') },
    ] },
    { label: t('edit'), submenu: [
      { role: 'undo', label: t('undo') }, { role: 'redo', label: t('redo') }, { type: 'separator' },
      { role: 'cut', label: t('cut') }, { role: 'copy', label: t('copy') }, { role: 'paste', label: t('paste') },
      { role: 'selectAll', label: t('selectAll') },
    ] },
    { label: t('view'), submenu: [
      { label: t('reload'), accelerator: 'CmdOrCtrl+R', click: () => view?.webContents.reload() },
      { type: 'separator' },
      { label: t('actualSize'), accelerator: 'CmdOrCtrl+0', click: () => view?.webContents.setZoomLevel(0) },
      { label: t('zoomIn'), accelerator: 'CmdOrCtrl+Plus', click: () => view?.webContents.setZoomLevel(view.webContents.getZoomLevel() + 0.5) },
      { label: t('zoomOut'), accelerator: 'CmdOrCtrl+-', click: () => view?.webContents.setZoomLevel(view.webContents.getZoomLevel() - 0.5) },
      { type: 'separator' },
      { role: 'togglefullscreen', label: t('fullscreen') },
    ] },
    { label: t('core'), submenu: [
      { label: t('restartCore'), click: async () => {
        const choice = await dialog.showMessageBox(window, { message: t('restartConfirm'), buttons: [t('cancel'), t('restart')], defaultId: 0, cancelId: 0 });
        if (choice.response === 1) void boot();
      } },
      { label: t('installUpdate'), click: () => void installUpdate() }, { type: 'separator' },
      { label: t('openData'), click: () => void shell.openPath(runtimeHome) },
      { label: t('openLogs'), click: () => void shell.openPath(path.dirname(logPath)) },
    ] },
    { role: 'windowMenu', label: t('window'), submenu: WINDOWS ? [{ role: 'minimize', label: t('minimize') }] : [
      { role: 'minimize', label: t('minimize') }, { role: 'zoom', label: t('zoom') },
      { type: 'separator' }, { role: 'front', label: t('front') },
    ] },
  ]));
}

if (!app.requestSingleInstanceLock()) { app.quit(); }
else {
  app.on('second-instance', () => { window?.show(); window?.focus(); });
  app.on('before-quit', event => {
    if (exitAllowed) return;
    event.preventDefault();
    if (quitting) return;
    quitting = true;
    status({ phase: 'stopping', step: 'stopping' });
    void Promise.all([persistWindowState(true), stopWorker()]).finally(() => { exitAllowed = true; app.quit(); });
  });
  app.on('window-all-closed', () => app.quit());
  // Electron waits for ESM evaluation before emitting ready; do not await ready
  // at module scope or the packaged application deadlocks before its first window.
  app.whenReady().then(async () => {
  ui = await readInterface();
  nativeTheme.on('updated', () => void refreshInterface());
  const coreSession = session.fromPartition('persist:deeptutor');
  // The web UI reads this marker to name the client, e.g. "Open DeepTutor for MacOS with Apple Silicon".
  coreSession.setUserAgent(`${coreSession.getUserAgent()} ${agentMarker(app.getVersion())}`);
  coreSession.setPermissionCheckHandler((_contents, permission) => permission === 'clipboard-sanitized-write');
  coreSession.setPermissionRequestHandler(async (contents, permission, callback, details) => {
    if (permission === 'clipboard-sanitized-write') return callback(true);
    if (permission !== 'media' || contents !== view?.webContents || details.requestingUrl && !details.requestingUrl.startsWith(state.url + '/')) return callback(false);
    const result = await dialog.showMessageBox(window, { type: 'question', message: t('mediaPrompt'), buttons: [t('deny'), t('allow')], defaultId: 0, cancelId: 0 });
    callback(result.response === 1);
  });
  const initialBounds = WINDOWS ? resolveWindowBounds(await readJSON(windowStateFile).catch(() => null)) : null;
  const size = initialBounds
    ? { x: initialBounds.x, y: initialBounds.y, width: initialBounds.width, height: initialBounds.height,
        ...minWindowSize(screen.getDisplayMatching(initialBounds).workArea) }
    : { width: 1360, height: 920, minWidth: 900, minHeight: 620 };
  window = new BrowserWindow({
    title: 'Open DeepTutor', ...size,
    backgroundColor: BACKGROUND[ui.theme],
    ...(WINDOWS ? {} : { titleBarStyle: 'hiddenInset', trafficLightPosition: { x: 18, y: 16 } }),
    webPreferences: { preload: path.join(sourceDirectory, 'preload.cjs'), contextIsolation: true, sandbox: true, nodeIntegration: false },
  });
  window.webContents.on('will-navigate', event => event.preventDefault());
  window.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
  if (WINDOWS) {
    // Apply outer bounds after creation: Win32 adjusts constructor dimensions
    // for native frame metrics on fractional-DPI displays.
    const bounds = { x: size.x, y: size.y, width: size.width, height: size.height };
    window.setBounds(bounds);
    const measured = window.getNormalBounds();
    if (measured.width !== size.width || measured.height !== size.height) {
      // Avoid accumulating a pixel of fractional-DPI rounding on every relaunch.
      window.setBounds({ ...bounds,
        width: Math.max(size.minWidth, size.width + size.width - measured.width),
        height: Math.max(size.minHeight, size.height + size.height - measured.height),
      });
    }
    windowStateSnapshot = { ...window.getNormalBounds(), maximized: initialBounds.maximized };
    if (initialBounds.maximized) window.maximize();
    const syncLayoutAndState = () => {
      scheduleLayout();
      persistWindowState();
    };
    window.on('resize', syncLayoutAndState);
    window.on('move', () => persistWindowState());
    window.on('moved', () => scheduleDisplayConstraints());
    window.on('maximize', syncLayoutAndState);
    window.on('unmaximize', () => scheduleDisplayConstraints());
    window.on('restore', () => scheduleDisplayConstraints());
    window.on('enter-full-screen', scheduleLayout);
    window.on('leave-full-screen', () => scheduleDisplayConstraints());

    const onDisplayChanged = () => scheduleDisplayConstraints({ clampPosition: true });
    screen.on('display-metrics-changed', onDisplayChanged);
    screen.on('display-removed', onDisplayChanged);
    window.once('closed', () => {
      clearTimeout(layoutTimer);
      clearTimeout(windowStateTimer);
      clearTimeout(displaySyncTimer);
      screen.off('display-metrics-changed', onDisplayChanged);
      screen.off('display-removed', onDisplayChanged);
    });
  } else {
    window.on('resize', layout);
  }
  window.on('close', event => { if (!exitAllowed) { event.preventDefault(); app.quit(); } });
  ipcMain.on('desktop:status-sync', event => {
    trustedShell(event);
    event.returnValue = snapshot();
  });
  for (const [channel, handler] of Object.entries({
    status: () => snapshot(),
    restart: () => { void boot(); },
    logs: async () => { await mkdir(path.dirname(logPath), { recursive: true }); await shell.openPath(path.dirname(logPath)); },
  })) ipcMain.handle(`desktop:${channel}`, (event, ...args) => { trustedShell(event); return handler(...args); });
  buildMenu();
  watchInterface();
  await window.loadURL(shellURL);
  void boot();
  }).catch(async error => {
    await logStartupFailure(error);
    dialog.showErrorBox('Open DeepTutor', error.message);
    exitAllowed = true;
    app.quit();
  });
}
