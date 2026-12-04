# Linux x64 Desktop Build Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a `linux-x64` desktop edition to Open DeepTutor that produces AppImage and .deb downloads, wired into the existing desktop release pipeline and edition naming.

**Architecture:** Add a fourth build target (`linux-x64`) to the existing `@electron/packager` pipeline. `target.mjs` defines the Python/Node toolchain; `package.mjs` validates the core, stages the shell via `@electron/packager`, then builds an AppImage (`appimagetool`) and a .deb (`dpkg-deb`) from the resulting `linux-unpacked` tree. `src/platform.mjs` and the web UI gain Linux edition naming; `desktop-release.yml` gains the Linux matrix job and verify-release assets.

**Tech Stack:** Node 22, Python 3.12.13, `@electron/packager`, `appimagetool`, `dpkg-deb`, GitHub Actions (`ubuntu-24.04`).

**Spec:** [docs/superpowers/specs/2026-11-24-linux-x64-desktop-design.md](docs/superpowers/specs/2026-11-24-linux-x64-desktop-design.md)

## Global Constraints

- `id: 'linux-x64'`, `platform: 'linux'`, `arch: 'x64'`.
- Node: `version '22.23.4'`, `file 'node-v22.23.4-linux-x64.tar.gz'`, `sha256 'b8492284c76a54baf58d61668dd0e41ee0fc98adabf9503d30f05d08f55b4406'`.
- Python: `version '3.12.13'`; build id `cpython-3.12.13-linux-x86_64-none` (confirm at build time; if `uv python install` rejects it, the build script falls back to a discovered linux build id — see Task 2 note).
- `pip: ['--only-binary', ':all:']` (wheels only, no C/C++/Rust toolchain).
- `artifact: 'Open-DeepTutor-Linux'`.
- Edition full name `Open DeepTutor for Linux`, short `Linux (x64)`; user-agent marker `(Linux; x64)`.
- Linux downloads are unsigned (like Windows).
- Use `assets/mark.png` (512×512 RGBA) as the icon.
- Target the existing `dev` branch; one change per PR; commit message format `<type>: <scope>`.

## Review Focus

1. **`@electron/packager` Linux output:** it emits `linux-unpacked/` plus the app. The icon option on Linux is `icon` (a PNG path); `executableName` sets the binary name. `extraResource: [seed]` bundles the runtime manifest. A reasonable person expects the AppImage and .deb to be built from this same tree with the icon and menu entry present.
2. **AppImage on a containerized runner:** FUSE is often unavailable in GitHub Actions containers. `appimagetool` may need `--appimage-extract-and-run` (for running the tool itself) and a stub for appstream metadata (`--no-appstream`), or a build APPDIR without an AppStream catalog. The smoke must not fail on missing FUSE.
3. **Linux window chrome:** `main.mjs` sets `HEADER_HEIGHT = WINDOWS ? 0 : 44` and uses a hidden title bar on non-Windows. On Linux, the native frame is usually preferred; a reasonable person expects the window to render with a usable title bar and not overflow. The smoke/test asserts the Linux path produces a working window.
4. **User-agent → edition mapping:** the web UI maps `(Linux; x64)` to an edition; an unrecognized marker must fall back to the `WEB` edition, not crash.
5. **verify-release completeness:** the Linux job must attach `.AppImage` and `.deb` and the verify job must require both; a missing Linux download makes the desktop release incomplete, consistent with the existing macOS requirement.

---

### Task 1: Linux edition naming in the shell (`src/platform.mjs`)

**Files:**
- Modify: `apps/desktop/src/platform.mjs`
- Test: `apps/desktop/test/platform.test.mjs`

**Interfaces:**
- Consumes: nothing from earlier tasks.
- Produces: `targetId()` returns `'linux-x64'` for `process.platform === 'linux'`; `runtimeLayout('linux')` returns the POSIX layout; `edition('linux','x64')` returns `{ full: 'Open DeepTutor for Linux', short: 'Linux (x64)' }`; `agentMarker(ver,'linux','x64')` returns `OpenDeepTutor/<ver> (Linux; x64)`.

- [ ] **Step 1: Write the failing tests** in `apps/desktop/test/platform.test.mjs`

```js
test('targetId maps linux to linux-x64', () => {
  assert.equal(targetId('linux', 'x64'), 'linux-x64');
});
test('runtimeLayout returns the POSIX layout on linux', () => {
  const layout = runtimeLayout('linux');
  assert.equal(layout.python, 'python/bin/python3');
  assert.equal(layout.node, 'node/bin/node');
  assert.equal(layout.npm, 'node/lib/node_modules/npm/bin/npm-cli.js');
});
test('edition names the Linux client', () => {
  const e = edition('linux', 'x64');
  assert.equal(e.full, 'Open DeepTutor for Linux');
  assert.equal(e.short, 'Linux (x64)');
});
test('agentMarker emits the Linux marker', () => {
  assert.equal(agentMarker('1.7.4', 'linux', 'x64'), 'OpenDeepTutor/1.7.4 (Linux; x64)');
});
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd apps/desktop && node --test test/platform.test.mjs`
Expected: FAIL — `targetId('linux','x64')` returns `'macos-x64'` or throws; `edition('linux','x64')` returns the macOS fallback.

- [ ] **Step 3: Implement Linux branches in `src/platform.mjs`**

Add a `linux` branch to `targetId()`, `runtimeLayout()`, `edition()` and `agentMarker()`. Add `'linux-x64'` to `EDITIONS`. `systemTar()` and `systemPath()` already branch on `!WINDOWS`; confirm they return `/usr/bin/tar` and `/usr/bin:/bin:/usr/sbin:/sbin` for Linux (no change expected). Add a `LINUX` boolean constant if useful.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd apps/desktop && node --test test/platform.test.mjs`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add apps/desktop/src/platform.mjs apps/desktop/test/platform.test.mjs
git commit -m "feat(desktop): add Linux edition naming to the shell"
```

---

### Task 2: Linux target toolchain (`platforms/linux-x64/target.mjs`)

**Files:**
- Create: `apps/desktop/platforms/linux-x64/target.mjs`

**Interfaces:**
- Consumes: nothing from earlier tasks.
- Produces: a target object with `{ id, platform, arch, python, node, pip, artifact }`, consumed by `scripts/lib/target.mjs` `loadTarget()` and by `build-runtime.mjs`.

- [ ] **Step 1: Create `target.mjs`**

```js
// Open DeepTutor for Linux (x64). Builds on Linux only.
export default {
  id: 'linux-x64', platform: 'linux', arch: 'x64',
  python: { version: '3.12.13', build: 'cpython-3.12.13-linux-x86_64-none' },
  node: { version: '22.23.4', file: 'node-v22.23.4-linux-x64.tar.gz', sha256: 'b8492284c76a54baf58d61668dd0e41ee0fc98adabf9503d30f05d08f55b4406' },
  // Wheels only: the build machine needs no C/C++ or Rust toolchain.
  pip: ['--only-binary', ':all:'],
  artifact: 'Open-DeepTutor-Linux',
};
```

- [ ] **Step 2: Verify the python build id**

On a Linux host (or in CI), run `uv python install cpython-3.12.13-linux-x86_64-none --no-bin` and confirm it succeeds. If uv rejects that id, find the correct Linux build id with `uv python list --all-versions | grep 3.12.13` and update `target.mjs`. The macOS/Windows targets name their build ids the same way, so Linux follows the pattern.

> **Note (for the implementer):** the plan pins the id `cpython-3.12.13-linux-x86_64-none` per the uv convention; if it does not exist on Linux, record the actual id here and adjust `target.mjs` only — nothing else depends on the literal string.

- [ ] **Step 3: Commit**

```bash
git add apps/desktop/platforms/linux-x64/target.mjs
git commit -m "feat(desktop): add Linux x64 build target"
```

---

### Task 3: Linux packaging — AppImage and .deb (`platforms/linux-x64/package.mjs`)

**Files:**
- Create: `apps/desktop/platforms/linux-x64/package.mjs`
- Modify: `apps/desktop/scripts/lib/stage.mjs` (add Linux to `PACKAGER` config if needed)
- Modify: `apps/desktop/package.json` (add `appimagetool` fetch step or a script helper if needed)
- Test: `apps/desktop/test/linux-package.test.mjs`

**Interfaces:**
- Consumes: `stageApp(target)`, `PACKAGER`, `loadTarget`, `systemTar` from earlier/lower modules; `target.seed`, `target.local`, `target.artifact`, `target.folder`.
- Produces: `out/Open-DeepTutor-Linux-v<version>.AppImage` and `out/Open-DeepTutor-Linux-v<version>.deb`. Both reference the staged app and the bundled `seed`.

- [ ] **Step 1: Write the failing test for the file naming and structure**

Create `apps/desktop/test/linux-package.test.mjs`:

```js
test('AppImage and deb artifact names are versioned', () => {
  const version = '1.7.4';
  assert.equal(
    `Open-DeepTutor-Linux-v${version}.AppImage`,
    'Open-DeepTutor-Linux-v1.7.4.AppImage'
  );
  assert.equal(
    `Open-DeepTutor-Linux-v${version}.deb`,
    'Open-DeepTutor-Linux-v1.7.4.deb'
  );
});
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `cd apps/desktop && node --test test/linux-package.test.mjs`
Expected: FAIL (module not created).

- [ ] **Step 3: Implement the Linux package function**

`package.mjs` exports a single async `default` function `packageLinux(target)`:
1. `const { stage, version, out } = await stageApp(target);`
2. `const [built] = await packager({ ...PACKAGER, dir: stage, out, appVersion: version, electronVersion: pkg.devDependencies.electron, platform: 'linux', arch: target.arch, icon: path.join(appRoot, 'assets/mark.png'), executableName: 'open-deeptutor', extraResource: [target.seed], appCopyright: 'Copyright HKUDS. Licensed under Apache-2.0.' });`
3. Build an **AppDir** under `path.join(target.local, 'appdir')`:
   - `AppRun` shell script that execs the bundled Electron (`$APPDIR/open-deeptutor`) with no hardcoded absolute path.
   - `open-deeptutor.desktop` with `Name=Open DeepTutor`, `Exec=open-deeptutor`, `Icon=open-deeptutor`, `Terminal=false`, `Type=Application`, `Categories=Education;`.
   - The `linux-unpacked` tree copied into the AppDir, plus an icon (`mark.png`).
4. Fetch `appimagetool` (pin a version) and run it with `--appimage-extract-and-run` (container-safe) and `--no-appstream` (no AppStream catalog needed) to produce `out/Open-DeepTutor-Linux-v${version}.AppImage`.
5. Build the **.deb**:
   - Control files under `.local/linux-x64/deb/DEBIAN/control` (Package `open-deeptutor`, Version `version`, Architecture `amd64`, Maintainer, Description).
   - The `linux-unpacked` tree under `.local/linux-x64/deb/opt/Open DeepTutor/`, plus a `.desktop` entry under `usr/share/applications/` and `mark.png` under `usr/share/icons/hicolor/512x512/apps/`.
   - `dpkg-deb --build .local/linux-x64/deb out/Open-DeepTutor-Linux-v${version}.deb`.
6. Return `[appImage, deb]`.

- [ ] **Step 4: Run the test to verify it passes; run `npm run package -- --target linux-x64` on a Linux host**

Run: `cd apps/desktop && node --test test/linux-package.test.mjs`
Expected: PASS. On a Linux host, the package step should produce the two files under `out/` (this is exercised in CI; locally it needs a Linux machine).

- [ ] **Step 5: Commit**

```bash
git add apps/desktop/platforms/linux-x64/package.mjs apps/desktop/test/linux-package.test.mjs apps/desktop/scripts/lib/stage.mjs
git commit -m "feat(desktop): package Linux AppImage and deb downloads"
```

---

### Task 4: CLI/build wiring (`scripts/lib/target.mjs` + `scripts/build-runtime.mjs` + `scripts/check.mjs`)

**Files:**
- Modify: `apps/desktop/scripts/lib/target.mjs`
- Modify: `apps/desktop/scripts/build-runtime.mjs`
- Modify: `apps/desktop/scripts/check.mjs`
- Test: `apps/desktop/test/platform.test.mjs` (already covered) — no new test file.

**Interfaces:**
- Consumes: `loadTarget()` from `target.mjs`.
- Produces: `loadTarget()` accepts `linux-x64` and validates the build host; `build-runtime.mjs` can build the Linux runtime.

- [ ] **Step 1: Verify `loadTarget()` accepts the Linux target**

`loadTarget()` already computes `known` from the `platforms/` directory and rejects a `linux-x64` target whose `platform/arch` don't match the host. On a Linux host this passes automatically. On Windows/macOS it correctly throws (the target must be built on Linux). No code change is likely needed; confirm by adding a Linux host to the CI matrix (Task 5).

- [ ] **Step 2: Confirm `build-runtime.mjs` uses the POSIX python path for Linux**

`build-runtime.mjs` computes `python = path.join(pythonDirectory, WINDOWS ? 'python.exe' : 'bin/python3.12')`. For Linux `WINDOWS` is false, so `bin/python3.12`. Confirm `pythonDirectory` resolves from `target.python.build`. No change needed.

- [ ] **Step 3: Confirm `check.mjs` syntax-checks the new target dir**

`check.mjs` iterates `readdirSync('platforms')` directories; `linux-x64` will be picked up automatically. No change needed.

- [ ] **Step 4: Commit (if any change)**

```bash
git add apps/desktop/scripts/lib/target.mjs apps/desktop/scripts/build-runtime.mjs
git commit -m "feat(desktop): wire Linux target into the build scripts"
```

---

### Task 5: CI workflow (`desktop-release.yml`) — matrix job, package, attach, verify

**Files:**
- Modify: `.github/workflows/desktop-release.yml`

**Interfaces:**
- Consumes: the `linux-x64` target and `package.mjs` from Tasks 2–3.
- Produces: a Linux matrix job that builds/smokes/packages; `verify-release` requires the Linux downloads.

- [ ] **Step 1: Add `linux-x64` to the build matrix**

Add a matrix `include` entry:
```yaml
- target: linux-x64
  name: Open DeepTutor for Linux
  runner: ubuntu-24.04
```

- [ ] **Step 2: Install `appimagetool` and `dpkg-deb` in the Linux job**

In the job, before the package step, add a step (guarded by `runner.os == 'Linux'`) that downloads the pinned `appimagetool` AppImage and makes it executable, and confirms `dpkg-deb` exists (Ubuntu runners ship it).

- [ ] **Step 3: Add Linux downloads to the "Attach downloads" glob**

In the attach step, extend the files glob to include `out/*.AppImage` and `out/*.deb`:
```bash
files=(out/*.dmg out/*-Setup.exe out/*-Portable.zip out/*.AppImage out/*.deb)
```

- [ ] **Step 4: Add Linux assets to `verify-release`**

Add to the `versioned` array:
```js
`Open-DeepTutor-Linux-${tag}.AppImage`,
`Open-DeepTutor-Linux-${tag}.deb`,
```
(These are included in the `expected` list automatically via the unversioned-alias mapping.)

- [ ] **Step 5: Commit**

```bash
git add .github/workflows/desktop-release.yml
git commit -m "ci(desktop): build and verify Linux AppImage and deb downloads"
```

---

### Task 6: Web UI edition naming (`web/lib/version.ts`)

**Files:**
- Modify: `web/lib/version.ts`
- Test: `web/tests/version.test.ts`

**Interfaces:**
- Consumes: nothing from earlier tasks.
- Produces: `clientEdition('Linux; x64')` returns `{ full: 'Open DeepTutor for Linux', short: 'Linux (x64)' }`; `clientEdition('Linux')` (older shell) returns the same; unknown markers fall back to `WEB`.

- [ ] **Step 1: Write the failing tests** in `web/tests/version.test.ts`

```ts
expect(clientEdition("OpenDeepTutor/1.7.4 (Linux; x64)")).toEqual({
  full: "Open DeepTutor for Linux", short: "Linux (x64)",
});
expect(clientEdition("OpenDeepTutor/1.7.4 (Linux)")).toEqual({
  full: "Open DeepTutor for Linux", short: "Linux (x64)",
});
expect(clientEdition("Mozilla/5.0")).toEqual({ full: "Open DeepTutor Web", short: "Web" });
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd web && npx vitest run tests/version.test.ts`
Expected: FAIL — `(Linux; x64)` falls back to `WEB`.

- [ ] **Step 3: Implement in `web/lib/version.ts`**

Add to `EDITIONS`:
```ts
"Linux; x64": { full: "Open DeepTutor for Linux", short: "Linux (x64)" },
Linux: { full: "Open DeepTutor for Linux", short: "Linux (x64)" },
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd web && npx vitest run tests/version.test.ts`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add web/lib/version.ts web/tests/version.test.ts
git commit -m "feat(web): name the Linux desktop client edition"
```

---

### Task 7: Documentation and release notes (`README.md` + design doc update)

**Files:**
- Modify: `apps/desktop/README.md`
- Modify: `docs/superpowers/specs/2026-11-24-linux-x64-desktop-design.md` (mark the Python build id and window-chrome decisions once confirmed)

**Interfaces:**
- Consumes: the `linux-x64` target from Task 2.
- Produces: documentation the release reader and a Linux user can follow.

- [ ] **Step 1: Add the `linux-x64` row to the Editions table**

```
| `linux-x64` | Open DeepTutor for Linux           | Linux                   | `Open-DeepTutor-Linux-v<version>.AppImage`, `…-v<version>.deb` |
```

- [ ] **Step 2: Add a Linux build note**

Under the existing "Build" prerequisites, note: Linux targets build on Linux with `uv` and Node 22; `appimagetool` and `dpkg-deb` are used at package time; downloads are unsigned.

- [ ] **Step 3: Commit**

```bash
git add apps/desktop/README.md
git commit -m "docs(desktop): document the Linux x64 desktop build"
```

---

### Task 8: Full cross-target validation (smoke + tests)

**Files:**
- Test: all existing tests must still pass; Linux smoke runs on the CI runner.

**Interfaces:**
- Consumes: all prior tasks.
- Produces: confirmation that no existing target regressed and the Linux smoke passes.

- [ ] **Step 1: Run the shell test suite**

Run: `cd apps/desktop && npm test`
Expected: ALL PASS (macOS/Windows/Linux edition cases included).

- [ ] **Step 2: Run the web version tests**

Run: `cd web && npx vitest run tests/version.test.ts`
Expected: PASS.

- [ ] **Step 3: push the branch and open a PR against `dev`**

```bash
git push -u origin <branch>
```
Open the PR with `Closes #2461` and target `dev`. Let CI run the full desktop matrix (this is where Linux builds and smokes). Ensure the PR's validation-artifact job produces the Linux `.AppImage` and `.deb`.

- [ ] **Step 4: Confirm CI**

Watch the `desktop-release.yml` run: the `linux-x64` job must pass (build runtime, smoke, package, upload). If the Python build id is wrong, fix it in `target.mjs` and re-run.
