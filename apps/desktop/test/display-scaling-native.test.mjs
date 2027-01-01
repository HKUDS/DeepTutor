import assert from 'node:assert/strict';
import { execFile } from 'node:child_process';
import { mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';
import { withWin32GuiLock } from './fixtures/win32-native-helpers.mjs';

const exec = promisify(execFile);
const fixture = fileURLToPath(new URL('./fixtures/display-scaling-native.mjs', import.meta.url));

async function runFixture(electron, args, extraEnv, label) {
  return withWin32GuiLock(() => runFixtureLocked(electron, args, extraEnv, label));
}

async function runFixtureLocked(electron, args, extraEnv, label) {
  const env = { ...process.env, ...extraEnv };
  delete env.ELECTRON_RUN_AS_NODE;
  try {
    await exec(electron, [...args, fixture], {
      env,
      timeout: 55_000,
      maxBuffer: 1024 * 1024,
    });
  } catch (error) {
    assert.fail(`${label} failed:\n${error.stdout ?? ''}\n${error.stderr ?? ''}`);
  }
}

test('Windows display scaling at 100%, 125%, and 150% preserves layout, themes, zoom, and cold-restart bounds', {
  skip: process.platform !== 'win32' && 'requires a Windows desktop',
  timeout: 150_000,
}, async t => {
  const root = await mkdtemp(path.join(os.tmpdir(), 'deeptutor-scaling-'));
  t.after(() => rm(root, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 }));
  const { default: electron } = await import('electron');

  const report = await (async () => {
    const probeHome = path.join(root, 'probe');
    await mkdir(probeHome, { recursive: true });
    await runFixture(electron, [], { OPEN_DEEPTUTOR_TEST_HOME: probeHome, DISPLAY_TEST_MODE: 'probe' }, 'OS display probe');
    const probe = JSON.parse(await readFile(path.join(probeHome, 'probe.json'), 'utf8'));

    const scales = [];
    for (const scale of [1, 1.25, 1.5]) {
      const scaleHome = path.join(root, `scale-${String(scale).replace('.', '_')}`);
      await mkdir(scaleHome, { recursive: true });
      const useForceScaleFlags = Math.abs(probe.primaryScaleFactor - scale) > 0.01;
      const dpiArgs = useForceScaleFlags
        ? ['--high-dpi-support=1', `--force-device-scale-factor=${scale}`]
        : [];

      const cycles = [];
      for (const [cycle, theme] of [[0, 'snow'], [1, 'dark'], [2, 'snow'], [3, 'dark']]) {
        await runFixture(
          electron,
          dpiArgs,
          {
            OPEN_DEEPTUTOR_TEST_HOME: scaleHome,
            DISPLAY_TEST_MODE: 'scale',
            DISPLAY_TEST_SCALE: String(scale),
            DISPLAY_TEST_CYCLE: String(cycle),
            DISPLAY_TEST_THEME: theme,
          },
          `scale=${scale} cycle=${cycle} (${theme})`,
        );
        const cycleData = JSON.parse(await readFile(path.join(scaleHome, `cycle-${cycle}.json`), 'utf8'));
        cycles.push(cycleData);
      }

      const savedWindowState = JSON.parse(await readFile(path.join(scaleHome, 'window-state.json'), 'utf8'));
      const target = cycles[0].targetBounds;
      for (const key of ['x', 'y', 'width', 'height']) {
        assert.ok(
          Math.abs(savedWindowState[key] - target[key]) <= 2,
          `scale=${scale}: final saved ${key}=${savedWindowState[key]} drifted from ${target[key]}`,
        );
      }
      scales.push({
        scale,
        nativeZeroFlags: !useForceScaleFlags,
        dpiArgs,
        savedWindowState,
        cycles,
      });
    }

    return { osProbe: probe, scales };
  })();

  await writeFile(path.join(root, 'display-scaling-report.json'), JSON.stringify(report, null, 2));
  t.diagnostic(JSON.stringify(report));
  assert.equal(report.scales.length, 3);
});

test('Windows mixed-DPI multi-display moves, compact high-DPI work areas, and unplug recovery restore bounds', {
  skip: process.platform !== 'win32' && 'requires a Windows desktop',
  timeout: 150_000,
}, async t => {
  const root = await mkdtemp(path.join(os.tmpdir(), 'deeptutor-mixed-dpi-'));
  t.after(() => rm(root, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 }));
  const { default: electron } = await import('electron');

  const report = await (async () => {
    const probeHome = path.join(root, 'probe');
    await mkdir(probeHome, { recursive: true });
    await runFixture(electron, [], { OPEN_DEEPTUTOR_TEST_HOME: probeHome, DISPLAY_TEST_MODE: 'probe' }, 'Win32 monitor probe');
    const probe = JSON.parse(await readFile(path.join(probeHome, 'probe.json'), 'utf8'));

    const unplugScenarios = [
      'unplug-normal',
      'unplug-minimized',
      'unplug-maximized',
      'unplug-fullscreen',
      'compact-hidpi-unplug',
    ];
    const results = [];

    for (const scenario of unplugScenarios) {
      const scenarioHome = path.join(root, scenario);
      await mkdir(scenarioHome, { recursive: true });
      await runFixture(
        electron,
        [],
        {
          OPEN_DEEPTUTOR_TEST_HOME: scenarioHome,
          DISPLAY_TEST_MODE: 'mixed-dpi',
          MIXED_DPI_SCENARIO: scenario,
        },
        `mixed-dpi ${scenario}`,
      );
      const observed = JSON.parse(await readFile(path.join(scenarioHome, 'mixed-observed.json'), 'utf8'));
      const saved = JSON.parse(await readFile(path.join(scenarioHome, 'window-state.json'), 'utf8'));
      for (const key of ['x', 'y', 'width', 'height']) {
        assert.ok(
          Math.abs(saved[key] - observed.recoveredNormalBounds[key]) <= 2,
          `${scenario}: saved ${key}=${saved[key]} vs recovered ${observed.recoveredNormalBounds[key]}`,
        );
      }

      await runFixture(
        electron,
        [],
        {
          OPEN_DEEPTUTOR_TEST_HOME: scenarioHome,
          DISPLAY_TEST_MODE: 'mixed-dpi',
          MIXED_DPI_SCENARIO: `${scenario}-reopen`,
        },
        `mixed-dpi ${scenario}-reopen`,
      );
      const reopen = JSON.parse(await readFile(path.join(scenarioHome, 'mixed-reopen.json'), 'utf8'));
      results.push({ scenario, observed, saved, reopen });
    }

    // Cold-start reopen when window-state.json still points to an unplugged 150% compact secondary display.
    const offlineHome = path.join(root, 'offline-unplug-reopen');
    await mkdir(offlineHome, { recursive: true });
    await writeFile(
      path.join(offlineHome, 'window-state.json'),
      JSON.stringify({ x: 1920, y: 0, width: 760, height: 520, maximized: false }, null, 2),
    );
    await runFixture(
      electron,
      [],
      {
        OPEN_DEEPTUTOR_TEST_HOME: offlineHome,
        DISPLAY_TEST_MODE: 'mixed-dpi',
        MIXED_DPI_SCENARIO: 'offline-unplug-reopen',
      },
      'mixed-dpi offline-unplug-reopen',
    );
    const offlineObserved = JSON.parse(await readFile(path.join(offlineHome, 'mixed-observed.json'), 'utf8'));

    return {
      osMonitorProbe: {
        smCmonitors: probe.win32Metrics.smCmonitors,
        systemDpi: probe.win32Metrics.systemDpi,
        electronDisplayCount: probe.electronDisplayCount,
        topologyMode: probe.win32Metrics.smCmonitors > 1 ? 'multi-monitor-host' : 'single-monitor-host-with-synthetic-mixed-dpi-topology',
      },
      scenarios: results,
      offlineUnplugReopen: offlineObserved,
    };
  })();

  await writeFile(path.join(root, 'mixed-dpi-report.json'), JSON.stringify(report, null, 2));
  t.diagnostic(JSON.stringify(report));
  assert.equal(report.scenarios.length, 5);
});
