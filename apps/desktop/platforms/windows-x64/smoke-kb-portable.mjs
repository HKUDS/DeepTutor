// Run with Node 22+ on Windows against an official Portable.zip. No model calls.
// See ../../README.md. The Electron shell must own the core and its stdin pipe.
import assert from 'node:assert/strict';
import { execFileSync, spawn } from 'node:child_process';
import { once } from 'node:events';
import { mkdir, mkdtemp, readFile, readdir, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';
import { pathToFileURL } from 'node:url';
import { sha256 } from '../../src/bundles.mjs';
import { availablePort, killTree, withinTime } from '../../src/processes.mjs';
import { systemPath, systemTar } from '../../src/platform.mjs';

const release = {
  sha256: 'a3de153d6fced9bef44207afc275ddc2725de0d95124adbc489efc30a19724a6',
  runtimeId: '1.7.6-9fb92e0e8-x64',
};

export function inspectLog(log) {
  assert.ok(!log.includes('Core health probe failed'), 'Desktop watchdog missed a health probe');
  assert.ok(!log.includes('Desktop startup failed:'), 'Desktop startup failed');
  const starts = [...log.matchAll(/Started server process \[(\d+)\]/g)];
  assert.ok(starts.length <= 1, 'Core restarted during discovery');
  return {
    pid: Number(starts[0]?.[1]),
    backend: /Uvicorn running on (http:\/\/127\.0\.0\.1:\d+)/.exec(log)?.[1],
    frontend: /Local:\s+(http:\/\/127\.0\.0\.1:\d+)/.exec(log)?.[1],
  };
}

async function until(description, read, timeout = 30000) {
  const deadline = Date.now() + timeout;
  do {
    const value = await read();
    if (value) return value;
    await delay(250);
  } while (Date.now() < deadline);
  throw new Error('Timed out waiting for ' + description);
}

// Use only the disposable shell's loopback debugger and its own Next.js view.
async function connectView(port, frontend) {
  const target = await until('Electron learning view', async () => {
    const pages = await (await fetch(`http://127.0.0.1:${port}/json/list`, {
      signal: AbortSignal.timeout(3000),
    })).json();
    return pages.find(page => page.url.startsWith(frontend + '/'));
  });
  assert.equal(new URL(target.webSocketDebuggerUrl).host, '127.0.0.1:' + port);
  const socket = new WebSocket(target.webSocketDebuggerUrl);
  await withinTime(once(socket, 'open'), 10000, 'Cannot connect to Electron');
  let id = 0;
  async function evaluate(expression) {
    const request = ++id;
    const result = new Promise((resolve, reject) => {
      socket.onmessage = event => {
        const reply = JSON.parse(event.data);
        if (reply.id !== request) return;
        const details = reply.result?.exceptionDetails;
        const failure = reply.error?.message || details?.exception?.description || details?.text;
        if (failure) reject(new Error(failure));
        else resolve(reply.result.result.value);
      };
      socket.send(JSON.stringify({ id: request, method: 'Runtime.evaluate', params: { expression, returnByValue: true } }));
    });
    return withinTime(result, 10000, 'Electron view stopped responding');
  }
  return { evaluate, close: () => socket.close() };
}

// This runs in the renderer. Exercise the same React handlers as a user, with
// no stubs for engine discovery, settings, or the embedding option catalogue.
export function dialogStep(step) {
  if (step === 'open') {
    const button = [...document.querySelectorAll('button')].find(b =>
      /^(new knowledge base|新建知识库|创建知识库)$/i.test(b.textContent.trim()));
    if (!button) return false;
    button.click();
    return true;
  }
  const dialog = [...document.querySelectorAll('[role="dialog"]')].find(d => d.querySelector('input[aria-invalid]'));
  if (!dialog) return false;
  if (step === 'cancel') {
    dialog.lastElementChild.querySelector('button').click();
    return true;
  }
  if (step === 'LlamaIndex' || step === 'LightRAG') {
    const label = [...dialog.querySelectorAll('button span')].find(s => s.textContent.trim() === step);
    if (!label) return false;
    label.closest('button').click();
    return true;
  }
  const input = dialog.querySelector('input[aria-invalid]');
  if (!input.value) {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(input, 'portable-kb-check');
    input.dispatchEvent(new Event('input', { bubbles: true }));
    return false;
  }
  const picker = [...dialog.querySelectorAll('select')].find(s => s.labels.length);
  if (!picker || picker.disabled) return false;
  const create = dialog.lastElementChild.querySelector('button:last-child');
  if (step === 'configured' && (!picker.selectedOptions[0]?.textContent.includes('BAAI/bge-m3') || create.disabled)) return false;
  if (step === 'fresh' && !picker.value && !dialog.querySelector('a[href*="/settings/embedding"]')) return false;
  return { step, choices: picker.options.length - 1, createEnabled: !create.disabled };
}

async function exercise(view, backend) {
  // A full navigation forces fresh module caches. The app remains in its real
  // WebContentsView and all calls go to the installed core.
  await view.evaluate("localStorage.setItem('deeptutor-language', 'en'); location.assign('/knowledge-bases'); true");
  const step = action => until(action, async () => {
    try { return await view.evaluate(`(${dialogStep})(${JSON.stringify(action)})`); }
    catch (error) {
      // A hard navigation replaces the chat renderer's JavaScript context.
      if (action === 'open' && /context.*(destroyed|not found)|cannot find context/i.test(error.message)) return false;
      throw error;
    }
  });
  await step('open');
  await step('LlamaIndex');
  console.log('Fresh profile', await step('fresh'));
  await step('LightRAG');
  console.log('LightRAG', await step('fresh'));
  await step('cancel');
  await until('dialog closed', () => view.evaluate('!document.querySelector(\'[role="dialog"] input[aria-invalid]\')'));
  // No file or provider request is needed to reproduce #3353. The local-only
  // placeholder profile uses the normal settings endpoint and never a real key.
  const saved = await fetch(backend + '/api/settings/apply/provider', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, signal: AbortSignal.timeout(10000),
    body: JSON.stringify({
      service: 'embedding', activate: true, active_model_id: 'kb-bge',
      profile: {
        id: 'kb-smoke', name: 'SiliconFlow offline', binding: 'siliconflow',
        base_url: 'http://127.0.0.1:1/v1/embeddings', api_key: 'offline-test',
        models: [{ id: 'kb-bge', model: 'BAAI/bge-m3', dimension: 1024 }],
      },
    }),
  });
  assert.equal(saved.status, 200, 'Failed to save isolated embedding profile');
  await saved.body?.cancel();
  await step('open');
  await step('LlamaIndex');
  console.log('Configured profile', await step('configured'));
}

async function check(home, app, port) {
  const readLog = () => readFile(path.join(home, 'logs/runtime.log'), 'utf8');
  const manifest = await until('portable runtime', async () => {
    assert.equal(app.exitCode, null, 'Electron exited early');
    try { return JSON.parse(await readFile(path.join(home, 'active.json'), 'utf8')); }
    catch (error) { if (error.code !== 'ENOENT') throw error; }
  }, 600000);
  assert.equal(manifest.runtimeId, release.runtimeId);
  const { pid, frontend, backend } = inspectLog(await readLog());
  assert.ok(pid && frontend && backend, 'Missing app-owned service addresses or PID');
  console.log('Active runtime', manifest.runtimeId, { pid, frontend, backend });
  const view = await connectView(port, frontend);
  const started = Date.now();
  let probes = 0, worstMs = 0, stop = false, configuredAt;
  const monitor = async () => {
    do {
      assert.equal(inspectLog(await readLog()).pid, pid);
      const begin = Date.now();
      await Promise.all(['ready', 'live'].map(async endpoint => {
        const response = await fetch(`${backend}/health/${endpoint}`, { signal: AbortSignal.timeout(10000) });
        assert.equal(response.status, 200, 'Health check failed: ' + endpoint);
        await response.text();
      }));
      worstMs = Math.max(worstMs, Date.now() - begin);
      probes++;
      await delay(2000);
    } while (!stop && (!configuredAt || Date.now() - configuredAt < 120000));
  };
  try {
    await Promise.all([monitor(), exercise(view, backend).then(() => { configuredAt = Date.now(); })]);
    assert.ok(probes >= 30, 'Too few successful probe pairs');
    assert.equal(app.exitCode, null);
    const log = await readLog();
    assert.equal(inspectLog(log).pid, pid);
    for (const endpoint of ['llamaindex/config', 'lightrag/model-options', 'model-options']) {
      const hit = log.split('\n').some(line => line.includes('/knowledge-bases/rag-pipelines/' + endpoint) && line.includes(' 200 OK'));
      assert.ok(hit, 'Missing successful discovery request: ' + endpoint);
    }
    const current = await view.evaluate(`(${dialogStep})("configured")`);
    assert.equal(current.createEnabled, true, 'Dialog no longer usable after the watchdog window');
    console.log('PASS: portable KB discovery', { pid, probesPerEndpoint: probes, worstMs, elapsedMs: Date.now() - started });
  } finally {
    stop = true;
    view.close();
  }
}

async function run(zip) {
  assert.equal(process.platform, 'win32', 'Requires Windows');
  assert.ok(zip, 'Pass the path to Open-DeepTutor-Windows-v1.7.6-Portable.zip');
  assert.equal(await sha256(zip), release.sha256, 'Expected the official v1.7.6 portable archive');
  const root = await mkdtemp(path.join(tmpdir(), 'dt-kb-'));
  const home = path.join(root, 'profile');
  let app;
  try {
    execFileSync(systemTar(), ['-xf', path.resolve(zip), '-C', root]);
    const [folder] = await readdir(root);
    await mkdir(home);
    const port = await availablePort();
    const env = { ...process.env, OPEN_DEEPTUTOR_TEST_HOME: home };
    for (const key of Object.keys(env)) {
      if (/^(PATH$|DEEPTUTOR_|ELECTRON_|GH_|GITHUB_|PYTHON)|API_KEY$|TOKEN$/i.test(key)) delete env[key];
    }
    env.PATH = systemPath();
    app = spawn(path.join(root, folder, 'Open DeepTutor.exe'), [
      '--lang=en-US', '--remote-debugging-address=127.0.0.1', '--remote-debugging-port=' + port,
    ], { env, stdio: 'ignore', cwd: root });
    await once(app, 'spawn');
    await check(home, app, port);
  } finally {
    if (app?.pid && app.exitCode === null) killTree(app.pid, console.warn);
    await rm(root, { recursive: true, force: true, maxRetries: 10, retryDelay: 300 });
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) await run(process.argv[2]);
