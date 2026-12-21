import { app, BrowserWindow, WebContentsView, Menu, ipcMain, shell, dialog, session, nativeTheme, screen, desktopCapturer, globalShortcut, systemPreferences } from 'electron';
import { fork } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { watch } from 'node:fs';
import { mkdir, readFile, writeFile, rename, cp, appendFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { installBundle, bundleConfig, startupRuntime } from './bundles.mjs';
import { externalURL } from './config.mjs';
import { mountFileMenu } from './file-menu.mjs';
import { resolveLanguage, translate } from './i18n.mjs';
import { WINDOWS, LINUX, agentMarker, edition, targetId } from './platform.mjs';
import { createContentZoom } from './content-zoom.mjs';
import { minWindowSize, restoreWindowBounds } from './window-bounds.mjs';
import { killTree, withinTime } from './processes.mjs';

app.setName('Open DeepTutor');
if (WINDOWS) app.setAppUserModelId('org.deeptutor.open-desktop');
const EDITION = edition();
const desktopFileKey = WINDOWS ? randomBytes(32).toString('hex') : '';
const DEV_WEB_URL = (process.env.DEEPTUTOR_DEV_WEB_URL || '').trim();
const DEV_BACKEND_URL = (process.env.DEEPTUTOR_DEV_BACKEND_URL || 'http://127.0.0.1:18820').trim();
const DEV_HOME = (process.env.DEEPTUTOR_DEV_HOME || '').trim();
const sourceDirectory = path.dirname(fileURLToPath(import.meta.url));
const shellURL = pathToFileURL(path.join(sourceDirectory, 'index.html')).href;
const companionURL = pathToFileURL(path.join(sourceDirectory, 'companion.html')).href;
// Runtimes are large and machine-specific, so Windows keeps them out of the roaming profile.
const userRoot = process.env.OPEN_DEEPTUTOR_TEST_HOME
  || path.join(WINDOWS ? process.env.LOCALAPPDATA ?? app.getPath('appData') : app.getPath('appData'), 'Open DeepTutor');
app.setPath('userData', userRoot);
const runtimeHome = DEV_HOME || path.join(userRoot, 'workspace');
const logPath = path.join(userRoot, 'logs/runtime.log');
const activeFile = path.join(userRoot, 'active.json');
const windowStateFile = path.join(userRoot, 'window-state.json');
const zoomFile = path.join(userRoot, 'content-zoom.json');
const transactionFile = path.join(userRoot, 'upgrade.json');
// DeepTutor's own Settings page writes the interface language and theme here.
const interfaceFile = path.join(runtimeHome, 'data/user/settings/interface.json');
const seed = app.isPackaged ? path.join(process.resourcesPath, 'seed/runtime.json') : path.join(sourceDirectory, '../.local', targetId(), 'seed/runtime.json');
const publicKey = await readFile(path.join(sourceDirectory, '../assets/runtime-public.pem'), 'utf8');
// The native macOS and Linux frames already exclude the title bar from the content bounds.
const HEADER_HEIGHT = WINDOWS ? 38 : 0;
// Once loaded, solid themes use the sampled sidebar color. The glass gradient
// keeps the fallback color for the window chrome.
const PALETTE_BACKGROUND = WINDOWS
  ? { snow: '#f7f7f8', light: '#f5f2ea', dark: '#171719', glass: '#0e0d1a' }
  : { snow: '#ffffff', light: '#faf8f5', dark: '#161618', glass: '#0e0d1a' };
const OVERLAY_SYMBOL = { light: '#27272a', dark: '#e4e4e7', glass: '#e9e7f5' };
const CONTENT_LOAD_TIMEOUT_MS = 60000;
let contentZoom;
let zoomWrite = Promise.resolve();
let window;
let view;
let companionWindow;
let companionPinned = false;
let mediaApproved = Boolean(DEV_WEB_URL);
let companionState = {
  active: false,
  forceVisible: false,
  connected: false,
  sessionState: 'IDLE',
  micActive: false,
  screenShareActive: false,
  cameraActive: false,
  stageBuildingTopic: null,
  theme: 'dark',
};
let contentVisible = false;
let worker;
let state = { phase: 'starting', step: 'opening' };
const PRIMARY_LANGUAGES = [
  { code: 'zh', label: '简体中文' },
  { code: 'en', label: 'English' },
];

const MORE_LANGUAGES = [
  { code: 'zh-tw', label: '繁體中文' },
  { code: 'fr', label: 'Français' },
  { code: 'de', label: 'Deutsch' },
  { code: 'ja', label: '日本語' },
  { code: 'ko', label: '한국어' },
  { code: 'uk', label: 'Українська' },
  { code: 'pl', label: 'Polski' },
  { code: 'pt', label: 'Português' },
  { code: 'vi', label: 'Tiếng Việt' },
  { code: 'tr', label: 'Türkçe' },
  { code: 'it', label: 'Italiano' },
  { code: 'hu', label: 'Magyar' },
  { code: 'ru', label: 'Русский' },
];

const SUPPORTED_LANGUAGES = new Set([
  ...PRIMARY_LANGUAGES.map(item => item.code),
  ...MORE_LANGUAGES.map(item => item.code),
]);

const THEME_PREFERENCES = ['system', 'snow', 'light', 'dark', 'glass'];
const VALID_THEME_SET = new Set(THEME_PREFERENCES);
const VALID_LAYOUT_SET = new Set(['modern', 'classic']);

let ui = {
  language: 'en',
  theme: 'light',
  themePreference: 'system',
  palette: 'snow',
  chromeBg: null,
  uiLayout: 'modern',
};
let chromeSyncTimer;
let interfaceWatcher;
let interfaceTimer;
let windowStateTimer;
let windowStateSnapshot;
let windowStateWrite = Promise.resolve();
let layoutTimer;
let displaySyncTimer;
let displayClampPending = false;
let menuPopups;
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

function currentChromeBackground() {
  if (process.platform === 'darwin') return ui.theme === 'dark' ? '#202023' : '#f5f5f7';
  if (!WINDOWS) return ui.theme === 'dark' ? '#161618' : '#ffffff';
  return ui.chromeBg || PALETTE_BACKGROUND[ui.palette] || PALETTE_BACKGROUND.snow;
}

function titleBarOverlayOptions(theme, color = currentChromeBackground()) {
  return {
    color,
    symbolColor: ui.palette === 'glass' ? OVERLAY_SYMBOL.glass : OVERLAY_SYMBOL[theme],
    height: HEADER_HEIGHT,
  };
}

/** What the shell page shows, already in the user's language. */
function snapshot() {
  const failed = state.phase === 'error';
  return {
    phase: state.phase, step: state.step, contentVisible, theme: ui.theme, palette: ui.palette, chromeBg: currentChromeBackground(), language: ui.language,
    title: failed ? t('errorTitle') : state.phase === 'stopped' ? t('stoppedTitle') : '',
    message: failed ? t('errorBody') : state.step ? t(state.step) : '',
    detail: failed ? state.message ?? '' : '',
    tagline: t('tagline'), slowHint: t('slowHint'), retry: t('retry'), logs: t('logs'),
    edition: `${EDITION.full} v${coreVersion()}`,
    menus: [
      { id: 'app', label: 'Open DeepTutor' },
      { id: 'preferences', label: t('preferences') },
      { id: 'view', label: t('view') },
      { id: 'core', label: t('core') },
    ],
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

function normalizeAppLanguage(value) {
  const code = String(value ?? '').trim().toLowerCase().replaceAll('_', '-');
  if (
    code === 'zh-tw' ||
    code === 'zh-hk' ||
    code === 'zh-mo' ||
    code.startsWith('zh-hant')
  ) {
    return 'zh-tw';
  }
  const base = code.split('-', 1)[0];
  if (base === 'cn') return 'zh';
  if (base === 'ua') return 'uk';
  if (base === 'jp') return 'ja';
  return SUPPORTED_LANGUAGES.has(base) ? base : resolveLanguage(value);
}

function normalizeThemePreference(value) {
  return VALID_THEME_SET.has(value) ? value : 'system';
}

function resolvePalette(preference) {
  if (preference === 'system') return nativeTheme.shouldUseDarkColors ? 'dark' : 'snow';
  return VALID_THEME_SET.has(preference) ? preference : 'snow';
}

function resolveChromeTheme(preference) {
  const palette = resolvePalette(preference);
  return palette === 'dark' || palette === 'glass' ? 'dark' : 'light';
}

function resolveMacTheme(preference) {
  const source = preference === 'system' ? 'system' : resolveChromeTheme(preference);
  if (nativeTheme.themeSource !== source) nativeTheme.themeSource = source;
  return nativeTheme.shouldUseDarkColors ? 'dark' : 'light';
}

async function readInterface() {
  let saved;
  try { saved = await readJSON(interfaceFile) ?? {}; }
  catch { return ui; } // A half-written or hand-edited file keeps the current choice.
  if (process.platform === 'darwin') {
    const themePreference = normalizeThemePreference(saved.theme);
    return { ...ui, language: resolveLanguage(saved.language), themePreference, theme: resolveMacTheme(themePreference) };
  }
  if (!WINDOWS) {
    const dark = saved.theme === 'dark' || (saved.theme === 'system' && nativeTheme.shouldUseDarkColors);
    return { ...ui, language: resolveLanguage(saved.language), theme: dark ? 'dark' : 'light' };
  }
  const language = normalizeAppLanguage(saved.language);
  const themePreference = normalizeThemePreference(saved.theme);
  const palette = resolvePalette(themePreference);
  return {
    ...ui,
    language,
    themePreference,
    palette,
    theme: resolveChromeTheme(themePreference),
    chromeBg: palette === ui.palette ? ui.chromeBg : null,
  };
}

function applyThemeChrome() {
  const bg = currentChromeBackground();
  if (window && !window.isDestroyed()) {
    window.setBackgroundColor(bg);
    if (WINDOWS) window.setTitleBarOverlay(titleBarOverlayOptions(ui.theme, bg));
  }
  if (view && !view.webContents.isDestroyed()) {
    view.setBackgroundColor(bg);
  }
}

async function refreshInterface() {
  updateInterface(await readInterface());
}

function updateInterface(next) {
  const paletteChanged = next.palette !== ui.palette;
  if (
    next.language === ui.language
    && next.theme === ui.theme
    && next.themePreference === ui.themePreference
    && !paletteChanged
  ) return;
  ui = next;
  buildMenu();
  applyThemeChrome();
  publish();
  if (paletteChanged) scheduleChromeColorSync(120);
}

/** Sample the composited sidebar color below the title bar to avoid a seam. */
async function syncChromeColorFromView() {
  if (!WINDOWS || !webViewReady()) return;
  try {
    const hex = await view.webContents.executeJavaScript(`(() => {
      const parse = value => {
        const m = /^rgba?\\(\\s*(\\d+)\\s*,\\s*(\\d+)\\s*,\\s*(\\d+)(?:\\s*,\\s*([\\d.]+))?\\s*\\)/.exec(value || '');
        if (!m) return null;
        return [+m[1], +m[2], +m[3], m[4] === undefined ? 1 : +m[4]];
      };
      const stack = document.elementsFromPoint(8, 8).reverse();
      let acc = null;
      for (const el of stack) {
        if (el.matches?.('button, a, input, svg, img, span, p')) continue;
        const style = getComputedStyle(el);
        if (style.backgroundImage && style.backgroundImage !== 'none' && style.backgroundImage.includes('gradient')) {
          return null; // Use the palette preset for gradients instead of a transparent sample.
        }
        const rgba = parse(style.backgroundColor);
        if (!rgba || rgba[3] <= 0.01) continue;
        if (!acc || rgba[3] >= 0.99) {
          acc = [rgba[0], rgba[1], rgba[2]];
        } else {
          const a = rgba[3];
          acc = [
            Math.round(rgba[0] * a + acc[0] * (1 - a)),
            Math.round(rgba[1] * a + acc[1] * (1 - a)),
            Math.round(rgba[2] * a + acc[2] * (1 - a)),
          ];
        }
      }
      if (!acc) return null;
      return '#' + acc.map(v => v.toString(16).padStart(2, '0')).join('');
    })()`);
    const nextBg = typeof hex === 'string' && /^#[0-9a-f]{6}$/i.test(hex) ? hex : null;
    if (nextBg === ui.chromeBg) return;
    ui = { ...ui, chromeBg: nextBg };
    applyThemeChrome();
    publish();
  } catch { /* Ignore a sample interrupted by navigation. */ }
}

function scheduleChromeColorSync(delay = 80) {
  clearTimeout(chromeSyncTimer);
  chromeSyncTimer = setTimeout(() => void syncChromeColorFromView(), delay);
}

function webViewReady() {
  return Boolean(view && state.phase === 'ready' && !view.webContents.isDestroyed());
}

/** Refresh checked preferences from page storage before showing the menu. */
async function syncPreferencesFromView() {
  if (!webViewReady()) return;
  try {
    const live = await view.webContents.executeJavaScript(`(() => {
      try {
        return {
          language: localStorage.getItem('deeptutor-language'),
          theme: localStorage.getItem('deeptutor-theme'),
          uiLayout: localStorage.getItem('deeptutor.ui-layout'),
        };
      } catch {
        return null;
      }
    })()`);
    if (!live) return;
    const nextLanguage = live.language ? normalizeAppLanguage(live.language) : ui.language;
    const nextThemePref = live.theme ? normalizeThemePreference(live.theme) : ui.themePreference;
    const nextPalette = resolvePalette(nextThemePref);
    const nextTheme = resolveChromeTheme(nextThemePref);
    const nextLayout = VALID_LAYOUT_SET.has(live.uiLayout) ? live.uiLayout : ui.uiLayout;

    const paletteChanged = nextPalette !== ui.palette;
    const shellChanged = nextLanguage !== ui.language || nextTheme !== ui.theme || paletteChanged;
    const menuChanged = shellChanged || nextThemePref !== ui.themePreference || nextLayout !== ui.uiLayout;
    if (!menuChanged) return;

    const prevTheme = ui.theme;
    ui = {
      language: nextLanguage,
      theme: nextTheme,
      themePreference: nextThemePref,
      palette: nextPalette,
      chromeBg: paletteChanged ? null : ui.chromeBg,
      uiLayout: nextLayout,
    };
    buildMenu();
    if (paletteChanged || nextTheme !== prevTheme) applyThemeChrome();
    if (shellChanged) publish();
    if (paletteChanged) scheduleChromeColorSync(60);
  } catch { /* Keep the current preferences while the page is unavailable. */ }
}

/** Persist through the UI API, falling back to an atomic settings-file write. */
let preferenceWrites = Promise.resolve();

function persistInterfacePatch(patch) {
  preferenceWrites = preferenceWrites.then(() => writeInterfacePreference(patch));
  return preferenceWrites;
}

async function writeInterfacePreference(patch) {
  if (state.backendURL && state.phase === 'ready') {
    try {
      const response = await fetch(`${state.backendURL}/api/settings/ui`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(patch),
      });
      if (response.ok) return;
    } catch { /* Fall back to the settings file when the API is unavailable. */ }
  }
  try {
    const current = await readJSON(interfaceFile) ?? {};
    await writeJSON(interfaceFile, { ...current, ...patch });
  } catch (error) {
    console.error('Failed to persist interface preference:', error);
  }
}

async function applyLanguagePreference(nextLanguage) {
  const language = normalizeAppLanguage(nextLanguage);
  if (ui.language !== language) {
    ui = { ...ui, language };
    buildMenu();
    publish();
  }
  if (webViewReady()) {
    await view.webContents.executeJavaScript(`(() => {
      const language = ${JSON.stringify(language)};
      try { localStorage.setItem('deeptutor-language', language); } catch {}
      window.dispatchEvent(new CustomEvent('deeptutor:language', { detail: { language, source: 'desktop' } }));
    })()`).catch(console.error);
  }
  await persistInterfacePatch({ language });
}

async function applyThemePreference(nextPreference) {
  const themePreference = normalizeThemePreference(nextPreference);
  const theme = process.platform === 'darwin' ? resolveMacTheme(themePreference) : resolveChromeTheme(themePreference);
  const palette = resolvePalette(themePreference);
  ui = { ...ui, themePreference, palette, theme, chromeBg: null };
  buildMenu();
  applyThemeChrome();
  publish();

  if (webViewReady()) {
    // Mirror web/lib/theme.ts before notifying listeners, including older frontends.
    await view.webContents.executeJavaScript(`(() => {
      const pref = ${JSON.stringify(themePreference)};
      const resolved = pref === 'system'
        ? (window.matchMedia?.('(prefers-color-scheme: dark)').matches ? 'dark' : 'snow')
        : pref;
      const html = document.documentElement;
      html.classList.remove('dark', 'theme-glass', 'theme-snow');
      if (resolved === 'dark') html.classList.add('dark');
      else if (resolved === 'glass') html.classList.add('dark', 'theme-glass');
      else if (resolved === 'snow') html.classList.add('theme-snow');
      try { localStorage.setItem('deeptutor-theme', pref); } catch {}
      window.dispatchEvent(new CustomEvent('deeptutor:theme', { detail: { theme: pref } }));
    })()`).catch(console.error);
    // Sample the sidebar after the new palette has repainted.
    scheduleChromeColorSync(80);
  }
  await persistInterfacePatch({ theme: themePreference });
}

async function applyUiLayoutPreference(nextLayout) {
  if (!VALID_LAYOUT_SET.has(nextLayout) || !webViewReady()) return;
  if (ui.uiLayout !== nextLayout) {
    ui = { ...ui, uiLayout: nextLayout };
    buildMenu();
  }
  await view.webContents.executeJavaScript(`(() => {
    const layout = ${JSON.stringify(nextLayout)};
    try { localStorage.setItem('deeptutor.ui-layout', layout); } catch {}
    document.documentElement.setAttribute('data-ui-layout', layout);
    window.dispatchEvent(new CustomEvent('deeptutor:ui-layout', { detail: { layout } }));
  })()`).catch(console.error);
  scheduleChromeColorSync(120);
}

function openSettingsPage() {
  if (!webViewReady() || !state.url) return;
  const target = new URL('/settings', state.url).href;
  if (!view.webContents.getURL().startsWith(target)) {
    void view.webContents.loadURL(target).catch(console.error);
  }
  view.webContents.focus();
}

function toggleAlwaysOnTop() {
  if (!window || window.isDestroyed()) return;
  window.setAlwaysOnTop(!window.isAlwaysOnTop());
  buildMenu();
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
  clearTimeout(chromeSyncTimer);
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

async function openContent(ready, installed) {
  hideContent();
  const origin = new URL(ready.url).origin;
  const nextView = new WebContentsView({ webPreferences: {
    preload: path.join(sourceDirectory, 'content-preload.cjs'),
    contextIsolation: true, sandbox: true, nodeIntegration: false, webSecurity: true,
    partition: 'persist:deeptutor',
  } });
  view = nextView;
  nextView.setBackgroundColor(currentChromeBackground());
  nextView.setVisible(false);
  const content = nextView.webContents;
  if (WINDOWS) {
    contentZoom.attach(content);
    content.on('did-finish-load', () => scheduleChromeColorSync(120));
    content.on('did-navigate-in-page', () => scheduleChromeColorSync(120));
    if (installed) {
      const { pythonPath } = bundleConfig(installed.destination, runtimeHome, installed.manifest.runtimeId);
      mountFileMenu(window, content, origin, desktopFileKey, t, pythonPath);
    }
  }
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
  if (WINDOWS && !content.isDestroyed()) void content.setVisualZoomLevelLimits(1, 1).catch(() => {});
  if (view === nextView && !quitting) {
    layout();
    nextView.setVisible(true);
    contentVisible = true;
    status(ready);
    content.focus();
    if (WINDOWS) buildMenu();
    return true;
  }
  return false;
}

function trustedShell(event) {
  if (event.sender !== window?.webContents || event.senderFrame !== window.webContents.mainFrame
    || event.senderFrame.url !== shellURL) throw new Error('Untrusted desktop IPC caller');
}

function trustedContent(event) {
  if (!view || view.webContents.isDestroyed() || event.sender !== view.webContents) {
    throw new Error('Untrusted web content IPC caller');
  }
}

const HANGUP_SHORTCUT = 'CommandOrControl+Shift+E';
let hangupShortcutBound = false;

function syncHangupShortcut(active) {
  try {
    if (active && !quitting) {
      if (!hangupShortcutBound) {
        hangupShortcutBound = globalShortcut.register(HANGUP_SHORTCUT, () => {
          if (view && !view.webContents.isDestroyed()) {
            view.webContents.send('deeptutor:companion-action', { type: 'end_call' });
          }
        });
      }
    } else if (hangupShortcutBound) {
      globalShortcut.unregister(HANGUP_SHORTCUT);
      hangupShortcutBound = false;
    }
  } catch {
    hangupShortcutBound = false;
  }
}

function destroyCompanionWindow() {
  syncHangupShortcut(false);
  if (companionWindow && !companionWindow.isDestroyed()) {
    companionWindow.destroy();
  }
  companionWindow = undefined;
}

function shouldShowCompanion() {
  if (!companionState.active || quitting || !window || window.isDestroyed()) return false;
  return Boolean(companionState.screenShareActive || companionPinned || companionState.forceVisible);
}

function pushCompanionState() {
  if (companionWindow && !companionWindow.isDestroyed() && !companionWindow.webContents.isLoading()) {
    companionWindow.webContents.send('companion:state', companionState);
  }
}

function ensureCompanionWindow() {
  if (companionWindow && !companionWindow.isDestroyed()) return companionWindow;
  const display = window && !window.isDestroyed()
    ? screen.getDisplayMatching(window.getBounds())
    : screen.getPrimaryDisplay();
  const { workArea } = display;
  const width = 468;
  const height = 72;
  companionWindow = new BrowserWindow({
    width,
    height,
    x: Math.round(workArea.x + workArea.width - width - 20),
    y: Math.round(workArea.y + 18),
    title: 'DeepTutor Companion',
    frame: false,
    transparent: true,
    acceptFirstMouse: true,
    resizable: false,
    minimizable: false,
    maximizable: false,
    fullscreenable: false,
    skipTaskbar: true,
    hasShadow: true,
    show: false,
    webPreferences: {
      preload: path.join(sourceDirectory, 'companion-preload.cjs'),
      contextIsolation: true,
      sandbox: true,
      nodeIntegration: false,
    },
  });
  companionWindow.setAlwaysOnTop(true, 'screen-saver');
  if (process.platform === 'darwin') {
    companionWindow.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true });
  }
  companionWindow.webContents.on('did-finish-load', () => pushCompanionState());
  companionWindow.on('closed', () => { companionWindow = undefined; });
  void companionWindow.loadURL(companionURL);
  return companionWindow;
}

function updateCompanionVisibility() {
  if (!shouldShowCompanion()) {
    if (companionWindow && !companionWindow.isDestroyed() && companionWindow.isVisible()) {
      companionWindow.hide();
    }
    return;
  }
  const win = ensureCompanionWindow();
  pushCompanionState();
  if (!win.isVisible()) {
    if (typeof win.showInactive === 'function') win.showInactive();
    else win.show();
  }
}

function focusMainWindow() {
  if (!window || window.isDestroyed()) return;
  if (window.isMinimized()) window.restore();
  window.show();
  window.focus();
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
    env: {
      ...process.env, ELECTRON_RUN_AS_NODE: '',
      DEEPTUTOR_DESKTOP_FILE_KEY: desktopFileKey,
    },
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

async function openAndActivate(ready, installed, transaction) {
  if (!await openContent(ready, installed) || quitting) return false;
  await writeJSON(activeFile, installed.manifest);
  if (transaction) await writeJSON(transactionFile, { ...transaction, phase: 'complete' });
  return true;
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
    const devWebUrl = typeof process !== 'undefined' ? (process.env.DEEPTUTOR_DEV_WEB_URL || '').trim() : '';
    if (devWebUrl) {
      if (window && !window.isDestroyed()) {
        window.setTitle('Open DeepTutor (Dev)');
      }
      const devBackendUrl = (process.env.DEEPTUTOR_DEV_BACKEND_URL || 'http://127.0.0.1:18820').trim();
      const ready = { phase: 'ready', step: null, url: devWebUrl, backendURL: devBackendUrl };
      watchInterface();
      await refreshInterface();
      await openContent(ready, null);
      status(ready);
      return;
    }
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
    watchInterface();
    await refreshInterface();
    await openAndActivate(ready, active, transaction);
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
    if (!await openAndActivate(ready, next, transaction)) return;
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
  const ready = webViewReady();
  const about = {
    label: t('about'),
    click: () => dialog.showMessageBox(window, {
      message: `${EDITION.full} v${coreVersion()}`,
      detail: t('aboutDetail', { core: active?.manifest.coreVersion ?? '—', runtime: active?.manifest.runtimeId ?? '—' }),
    }),
  };

  const settingsItem = {
    label: t('settings'),
    accelerator: 'CmdOrCtrl+,',
    enabled: ready,
    click: () => openSettingsPage(),
  };

  const appSubmenu = WINDOWS
    ? [
        settingsItem,
        { type: 'separator' },
        about,
        { type: 'separator' },
        { role: 'quit', label: t('quit') },
      ]
    : LINUX
      ? [
          about,
          { type: 'separator' },
          { role: 'quit', label: t('quit') },
        ]
      : [
          about,
          { type: 'separator' },
          { role: 'hide', label: t('hide') }, { role: 'hideOthers', label: t('hideOthers') }, { role: 'unhide', label: t('showAll') },
          { type: 'separator' },
          { role: 'quit', label: t('quit') },
        ];

  const activeMoreLang = MORE_LANGUAGES.find(item => item.code === ui.language);
  const preferencesSubmenu = [
    // Separate checkbox groups avoid Win32 radio selection crossing submenus.
    ...PRIMARY_LANGUAGES.map(item => ({
      label: item.label,
      type: 'checkbox',
      checked: ui.language === item.code,
      click: () => void applyLanguagePreference(item.code),
    })),
    {
      label: activeMoreLang ? `${t('moreLanguages')} (${activeMoreLang.label})` : t('moreLanguages'),
      submenu: MORE_LANGUAGES.map(item => ({
        label: item.label,
        type: 'checkbox',
        checked: ui.language === item.code,
        click: () => void applyLanguagePreference(item.code),
      })),
    },
    { type: 'separator' },
    {
      label: t('theme'),
      submenu: [
        { id: 'system', key: 'themeSystem' },
        { id: 'snow', key: 'themeDefault' },
        { id: 'light', key: 'themeCream' },
        { id: 'dark', key: 'themeDark' },
        { id: 'glass', key: 'themeGlass' },
      ].map(({ id, key }) => ({
        label: t(key),
        type: 'radio',
        checked: ui.themePreference === id,
        click: () => void applyThemePreference(id),
      })),
    },
    {
      label: t('layout'),
      submenu: [
        { id: 'modern', key: 'layoutModern' },
        { id: 'classic', key: 'layoutClassic' },
      ].map(({ id, key }) => ({
        label: t(key),
        type: 'radio',
        enabled: ready,
        checked: ui.uiLayout === id,
        click: () => void applyUiLayoutPreference(id),
      })),
    },
  ];

  const adjustZoom = direction => {
    if (!view || view.webContents.isDestroyed()) return;
    if (WINDOWS) {
      if (direction === 0) contentZoom.reset();
      else contentZoom.step(direction);
      return;
    }
    view.webContents.setZoomLevel(direction === 0 ? 0 : view.webContents.getZoomLevel() + direction * 0.5);
  };

  const viewSubmenu = [
    ...(WINDOWS ? [
      {
        label: t('alwaysOnTop'),
        type: 'checkbox',
        checked: Boolean(window && !window.isDestroyed() && window.isAlwaysOnTop()),
        click: () => toggleAlwaysOnTop(),
      },
      { type: 'separator' },
    ] : []),
    { label: t('reload'), accelerator: 'CmdOrCtrl+R', enabled: !WINDOWS || ready, click: () => view?.webContents.reload() },
    ...(WINDOWS ? [
      { label: t('forceReload'), accelerator: 'CmdOrCtrl+Shift+R', enabled: ready, click: () => view?.webContents.reloadIgnoringCache() },
    ] : []),
    { type: 'separator' },
    { label: t('actualSize'), accelerator: 'CmdOrCtrl+0', enabled: !WINDOWS || ready, click: () => adjustZoom(0) },
    { label: t('zoomIn'), accelerator: WINDOWS ? 'Ctrl+=' : 'CmdOrCtrl+Plus', enabled: !WINDOWS || ready, click: () => adjustZoom(1) },
    { label: t('zoomOut'), accelerator: 'CmdOrCtrl+-', enabled: !WINDOWS || ready, click: () => adjustZoom(-1) },
    { type: 'separator' },
    { role: 'togglefullscreen', label: t('fullscreen') },
  ];

  const coreSubmenu = [
    { label: t('restartCore'), click: async () => {
      const choice = await dialog.showMessageBox(window, { message: t('restartConfirm'), buttons: [t('cancel'), t('restart')], defaultId: 0, cancelId: 0 });
      if (choice.response === 1) void boot();
    } },
    { label: t('installUpdate'), click: () => void installUpdate() }, { type: 'separator' },
    { label: t('openData'), click: () => void shell.openPath(runtimeHome) },
    { label: t('openLogs'), click: () => void shell.openPath(path.dirname(logPath)) },
  ];

  if (WINDOWS) {
    Menu.setApplicationMenu(Menu.buildFromTemplate([
      { label: 'Open DeepTutor', submenu: appSubmenu },
      { label: t('preferences'), submenu: preferencesSubmenu },
      { label: t('view'), submenu: viewSubmenu },
      { label: t('core'), submenu: coreSubmenu },
    ]));

    menuPopups = new Map([
      ['app', Menu.buildFromTemplate(appSubmenu)],
      ['preferences', Menu.buildFromTemplate(preferencesSubmenu)],
      ['view', Menu.buildFromTemplate(viewSubmenu)],
      ['core', Menu.buildFromTemplate(coreSubmenu)],
    ]);

    // Keep native Win32 menu bar permanently hidden while retaining global shortcuts.
    if (window && !window.isDestroyed()) {
      window.setAutoHideMenuBar(false);
      window.setMenuBarVisibility(false);
    }
  } else {
    const editSubmenu = [
      { role: 'undo', label: t('undo') }, { role: 'redo', label: t('redo') }, { type: 'separator' },
      { role: 'cut', label: t('cut') }, { role: 'copy', label: t('copy') }, { role: 'paste', label: t('paste') },
      { role: 'selectAll', label: t('selectAll') },
    ];
    const windowSubmenu = LINUX
      ? [{ role: 'minimize', label: t('minimize') }]
      : [
          { role: 'minimize', label: t('minimize') }, { role: 'zoom', label: t('zoom') },
          { type: 'separator' }, { role: 'front', label: t('front') },
        ];
    Menu.setApplicationMenu(Menu.buildFromTemplate([
      { label: 'Open DeepTutor', submenu: appSubmenu },
      { label: t('edit'), submenu: editSubmenu },
      { label: t('view'), submenu: viewSubmenu },
      { label: t('core'), submenu: coreSubmenu },
      { role: 'windowMenu', label: t('window'), submenu: windowSubmenu },
    ]));
  }
}

if (!app.requestSingleInstanceLock()) { app.quit(); }
else {
  let shellReady = process.platform !== 'darwin';
  app.on('second-instance', () => {
    if (!shellReady || quitting) return;
    window?.show();
    window?.focus();
  });
  app.on('before-quit', event => {
    if (exitAllowed) return;
    event.preventDefault();
    if (quitting) return;
    quitting = true;
    destroyCompanionWindow();
    status({ phase: 'stopping', step: 'stopping' });
    void Promise.all([persistWindowState(true), zoomWrite, stopWorker()]).finally(() => {
      exitAllowed = true;
      app.quit();
    });
  });
  app.on('window-all-closed', () => app.quit());
  // Electron waits for ESM evaluation before emitting ready; do not await ready
  // at module scope or the packaged application deadlocks before its first window.
  app.whenReady().then(async () => {
  if (WINDOWS) {
    const saved = await readJSON(zoomFile).catch(() => null);
    contentZoom = createContentZoom(saved?.factor, factor => {
      zoomWrite = zoomWrite.then(() => writeJSON(zoomFile, { factor })).catch(console.error);
    });
  }
  ui = await readInterface();
  nativeTheme.on('updated', () => {
    if (process.platform !== 'darwin') {
      void refreshInterface();
    } else if (ui.themePreference === 'system' && nativeTheme.themeSource === 'system') {
      // An appearance event can also come from setting themeSource before the preference is saved.
      updateInterface({ ...ui, theme: nativeTheme.shouldUseDarkColors ? 'dark' : 'light' });
    }
  });
  const coreSession = session.fromPartition('persist:deeptutor');
  // The web UI reads this marker to name the client, e.g. "Open DeepTutor for MacOS with Apple Silicon".
  coreSession.setUserAgent(`${coreSession.getUserAgent()} ${agentMarker(app.getVersion())}`);
  coreSession.setPermissionCheckHandler((_contents, permission) => (
    permission === 'clipboard-sanitized-write' || (mediaApproved && permission === 'media')
  ));
  coreSession.setPermissionRequestHandler(async (contents, permission, callback, details) => {
    if (permission === 'clipboard-sanitized-write') return callback(true);
    if (permission !== 'media' || contents !== view?.webContents || !state.url) {
      return callback(false);
    }
    if (details.requestingUrl) {
      let sameOrigin = false;
      try {
        sameOrigin = new URL(details.requestingUrl).origin === new URL(state.url).origin;
      } catch {
        sameOrigin = false;
      }
      if (!sameOrigin) {
        return callback(false);
      }
    }
    if (!mediaApproved) {
      const result = await dialog.showMessageBox(window, { type: 'question', message: t('mediaPrompt'), buttons: [t('deny'), t('allow')], defaultId: 0, cancelId: 0 });
      mediaApproved = result.response === 1;
    }
    if (mediaApproved && process.platform === 'darwin' && typeof systemPreferences?.askForMediaAccess === 'function') {
      const mediaTypes = Array.isArray(details.mediaTypes) ? details.mediaTypes : ['audio'];
      if (mediaTypes.includes('audio')) {
        const ok = await systemPreferences.askForMediaAccess('microphone').catch(() => false);
        if (!ok) return callback(false);
      }
      if (mediaTypes.includes('video')) {
        const ok = await systemPreferences.askForMediaAccess('camera').catch(() => false);
        if (!ok) return callback(false);
      }
    }
    callback(mediaApproved);
  });
  coreSession.setDisplayMediaRequestHandler(async (request, callback) => {
    if (!view || view.webContents.isDestroyed() || request.frame?.top !== view.webContents.mainFrame) {
      callback({});
      return;
    }
    try {
      const sources = await desktopCapturer.getSources({
        types: ['screen', 'window'],
        thumbnailSize: { width: 0, height: 0 },
      });
      const filtered = sources.filter(
        src => !src.name.includes('Open DeepTutor') && !src.name.includes('DeepTutor Companion'),
      );
      const candidates = filtered.length > 0 ? filtered : sources;
      if (candidates.length === 0) {
        callback({});
        return;
      }
      if (candidates.length === 1 || !window || window.isDestroyed()) {
        callback({ video: candidates[0] });
        return;
      }
      let settled = false;
      const done = payload => {
        if (settled) return;
        settled = true;
        callback(payload);
      };
      const menu = Menu.buildFromTemplate([
        ...candidates.slice(0, 14).map(src => ({
          label: `${src.id.startsWith('screen:') ? '🖥 ' : '🪟 '}${src.name.slice(0, 56)}`,
          click: () => done({ video: src }),
        })),
        { type: 'separator' },
        { label: t('cancel'), click: () => done({}) },
      ]);
      menu.popup({ window, callback: () => setTimeout(() => done({}), 80) });
    } catch {
      callback({});
    }
  });
  const initialBounds = WINDOWS ? resolveWindowBounds(await readJSON(windowStateFile).catch(() => null)) : null;
  const size = initialBounds
    ? { x: initialBounds.x, y: initialBounds.y, width: initialBounds.width, height: initialBounds.height,
        ...minWindowSize(screen.getDisplayMatching(initialBounds).workArea) }
    : { width: 1360, height: 920, minWidth: 900, minHeight: 620 };
  window = new BrowserWindow({
    show: shellReady,
    title: 'Open DeepTutor', ...size,
    backgroundColor: currentChromeBackground(),
    ...(WINDOWS
      ? { titleBarStyle: 'hidden', titleBarOverlay: titleBarOverlayOptions(ui.theme) }
      : {}),
    webPreferences: { preload: path.join(sourceDirectory, 'preload.cjs'), contextIsolation: true, sandbox: true, nodeIntegration: false },
  });
  if (WINDOWS) {
    window.webContents.setZoomMode('disabled');
    window.webContents.setZoomFactor(1);
  }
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
    if (process.platform === "darwin") {
      window.on("enter-full-screen", layout);
      window.on("leave-full-screen", layout);
    }
  }
  window.on('blur', () => updateCompanionVisibility());
  window.on('focus', () => updateCompanionVisibility());
  window.on('minimize', () => updateCompanionVisibility());
  window.on('restore', () => updateCompanionVisibility());
  window.on('close', event => { if (!exitAllowed) { event.preventDefault(); app.quit(); } });
  ipcMain.on('deeptutor:backend-url-sync', event => {
    try {
      trustedContent(event);
      event.returnValue = state.backendURL || DEV_BACKEND_URL || '';
    } catch {
      event.returnValue = DEV_BACKEND_URL || '';
    }
  });
  ipcMain.handle('deeptutor:companion-sync', (event, nextState) => {
    trustedContent(event);
    companionState = {
      ...companionState,
      ...(nextState && typeof nextState === 'object' ? nextState : {}),
    };
    if (!companionState.active) {
      companionPinned = false;
    }
    syncHangupShortcut(Boolean(companionState.active));
    updateCompanionVisibility();
  });
  ipcMain.handle('deeptutor:companion-pin', (event, pinned) => {
    trustedContent(event);
    companionPinned = Boolean(pinned);
    updateCompanionVisibility();
  });
  ipcMain.handle('deeptutor:focus-main', event => {
    trustedContent(event);
    focusMainWindow();
  });
  ipcMain.on('companion:action', (event, actionType) => {
    if (!companionWindow || companionWindow.isDestroyed() || event.sender !== companionWindow.webContents) return;
    const type = String(actionType || '');
    if (type === 'focus_main') {
      focusMainWindow();
      return;
    }
    if (view && !view.webContents.isDestroyed()) {
      view.webContents.send('deeptutor:companion-action', { type });
    }
  });
  ipcMain.on('desktop:status-sync', event => {
    trustedShell(event);
    event.returnValue = snapshot();
  });
  for (const [channel, handler] of Object.entries({
    status: () => snapshot(),
    restart: () => { void boot(); },
    logs: async () => { await mkdir(path.dirname(logPath), { recursive: true }); await shell.openPath(path.dirname(logPath)); },
    popupMenu: async (id, position) => {
      if (!WINDOWS || !menuPopups?.has(id)) return;
      if (id === 'preferences') await syncPreferencesFromView();
      return new Promise(resolve => {
        const menu = menuPopups?.get(id);
        if (!menu || !window || window.isDestroyed()) return resolve();
        const x = Number.isFinite(position?.x) ? Math.max(0, Math.round(position.x)) : 8;
        const y = Number.isFinite(position?.y) ? Math.max(0, Math.round(position.y)) : HEADER_HEIGHT;
        menu.popup({ window, x, y, callback: resolve });
      });
    },
  })) ipcMain.handle(`desktop:${channel}`, (event, ...args) => { trustedShell(event); return handler(...args); });
  buildMenu();
  watchInterface();
  if (!shellReady) {
    window.once('ready-to-show', () => {
      shellReady = true;
      if (!quitting) window.show();
    });
  }
  await window.loadURL(shellURL);
  void boot();
  }).catch(async error => {
    await logStartupFailure(error);
    dialog.showErrorBox('Open DeepTutor', error.message);
    exitAllowed = true;
    app.quit();
  });
}
