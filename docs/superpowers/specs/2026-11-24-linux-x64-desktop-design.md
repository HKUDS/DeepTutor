# Linux x64 Desktop Build — Design (AppImage + deb)

**Date:** 2026-11-24 (revised)
**Status:** Proposed
**Issue:** HKUDS/DeepTutor #2461 — "Should add Linux desktop build."

## Intent

Add a Linux x64 (x86_64) desktop edition to **Open DeepTutor**, so DeepTutor's
local runtime ships as a native Linux desktop app. The release produces **two**
download formats for `linux-x64`:

1. **AppImage** — a self-contained single file, double-clickable, integrates
   with the desktop menu / launcher.
2. **.deb** — a Debian/Ubuntu installable package (menu entry, uninstall).

Both are produced from the same staged `linux-unpacked` tree that
`@electron/packager` emits. The build participates in `desktop-release.yml`
and `verify-release`, and uses the editions naming shared by the shell and web
UI.

## Who it's for

Linux users who want DeepTutor as a native desktop app — no terminal, Python,
Node, npm, Git, or source checkout. Models and providers are configured in the
normal Settings; no credentials ship with the app.

## Non-goals

- Only **x64**. `linux-arm64` is a separate follow-up.
- Only **AppImage + .deb**. No tar.gz, no rpm/flatpak. The user chose these two.
- No code signing: Linux downloads are unsigned (like Windows). AppImage can
  be signed later via `--sign` if desired; out of scope.
- No automatic updates; mirrors the current manual "Install Core Update…" flow.

## Anti-goals

- Do **not** regress the existing macOS or Windows builds, their CI, or their
  release verification.
- Do **not** introduce `electron-builder` (which bundles its own AppImage/deb
  tooling) — the desktop repo deliberately uses `@electron/packager`. AppImage
  and .deb are built with lightweight, well-understood tools
  (`appimagetool`, `dpkg-deb`).
- Do **not** invent a new runtime process-management path. Linux uses POSIX
  process groups and signals, which `processes.mjs` already handles via the
  `!WINDOWS` branch; reuse it.

## Constraints

- Each target is built by its **own** Node (`target.nodeBin`), so native npm
  modules match the target architecture. Linux follows the same rule.
- `build-runtime.mjs` uses `uv` for Python and `pip install
  requirements/full.txt`. Linux needs its own `python.version` / `python.build`
  and wheels-only pip (`--only-binary :all:`) so the build machine needs no
  C/C++/Rust toolchain.
- `loadTarget()` rejects a target whose `platform`/`arch` differ from the build
  host. The Linux runner (`ubuntu-24.04`) is `process.platform === 'linux'`,
  `process.arch === 'x64'`.
- `stage.mjs`'s `PACKAGER` already supports Linux (`platform: 'linux'`); the
  packager emits `linux-unpacked/` containing the Electron binary, the app
  (asar), and the bundled `seed` via `extraResource`.
- `appimagetool` is a standalone binary fetched at build time (AppImageKit
  release). `dpkg-deb` ships with Ubuntu runners. Neither adds an npm
  dependency.
- Icon: `assets/mark.png` is 512×512 RGBA — usable directly as the AppImage and
  .deb icon. (A `resources` PNG inside the packager output is also copied.)
- Linux config path: `app.getPath('appData')` on Linux resolves to
  `~/.config/Open DeepTutor` (XDG_CONFIG_HOME). `main.mjs` already routes
  non-Windows through `app.getPath('appData')`; verified in smoke.
- Linux window chrome: the existing `WINDOWS ? 0 : 44` header height and
  `titleBarStyle` decision must be confirmed for Linux window managers during
  smoke. The start.sh / AppRun must not rely on a terminal.

## Approaches considered

1. **Add a `linux-x64` target; produce AppImage and .deb from the packager's
   `linux-unpacked` tree.** (Chosen)
   - Keeps `@electron/packager` as the only packaging library, consistent with
     macOS/Windows.
   - AppImage via `appimagetool` (AppDir: `AppRun` + `.desktop` + icon).
   - .deb via `dpkg-deb` (control files + `/opt/Open DeepTutor/` + menu entry).
   - Trade-off: two small external tools (`appimagetool`, `dpkg-deb`) used at
     package time; acceptable and standard for Linux.

2. **Switch to `electron-builder`** (native Linux targets).
   - Cleaner multi-format output, but abandons the repo's `@electron/packager`
     convention and its macOS/Windows code paths. Rejected: too invasive.

3. **Only tar.gz** (initial plan).
   - Simplest, distro-agnostic, but does not integrate with the desktop menu
     and is less "native". The user asked for AppImage + .deb instead.

## The how (as decided)

### New files

- `apps/desktop/platforms/linux-x64/target.mjs`
  - `id: 'linux-x64'`, `platform: 'linux'`, `arch: 'x64'`
  - `python: { version: '3.12.13', build: 'cpython-3.12.13-linux-x86_64-none' }`
  - `node: { version: '22.23.4', file: 'node-v22.23.4-linux-x64.tar.gz', sha256: 'b8492284c76a54baf58d61668dd0e41ee0fc98adabf9503d30f05d08f55b4406' }`
  - `pip: ['--only-binary', ':all:']`
  - `artifact: 'Open-DeepTutor-Linux'`

- `apps/desktop/platforms/linux-x64/package.mjs`
  - Uses `packager({ platform: 'linux', arch: 'x64', icon: <mark.png>, executableName: 'open-deeptutor', extraResource: [seed] })`.
  - **AppImage**: build an AppDir under `.local/linux-x64/appdir` containing
    `AppRun`, `.desktop` (with `Icon` pointing to the PNG), and the packaged
    `linux-unpacked` app. Run `appimagetool` to produce
    `out/Open-DeepTutor-Linux-v<version>.AppImage`.
  - **.deb**: build a Debian package root with `/opt/Open DeepTutor/` (the
    unpacked app) and a `.desktop` menu entry + icon under `/usr/share`. Run
    `dpkg-deb --build` to produce
    `out/Open-DeepTutor-Linux-v<version>.deb`.
  - Both formats reference the shell's `AppRun`/`exec` for the bundled Node and
    Electron launch.

- `apps/desktop/platforms/linux-x64/desktop.in` (or inline)
  - `.desktop` entry: `Name=Open DeepTutor`, `Exec=/opt/Open DeepTutor/open-deeptutor` (deb) or the AppRun (AppImage), `Icon`, `Terminal=false`, `Type=Application`.

### Modified files

- `apps/desktop/src/platform.mjs`
  - `targetId()`: ensure `linux` → `'linux'` (`${platform}-${arch}`).
  - `runtimeLayout()`: POSIX branch already covers Linux
    (`python/bin/python3`, `node/bin/node`, `node/lib/node_modules/npm/bin/npm-cli.js`);
    confirm.
  - `EDITIONS`: add `'linux-x64': { full: 'Open DeepTutor for Linux', short: 'Linux (x64)' }`.
  - `edition()` fallback for `process.platform === 'linux'`.
  - `agentMarker()`: add `linux` → `'Linux'`.
  - `systemTar()` / `systemPath()`: confirm the `!WINDOWS` POSIX branch works on
    Linux (`/usr/bin/tar`, `/usr/bin:/bin:...`).
- `apps/desktop/src/main.mjs`
  - Confirm `userRoot` uses a Linux config path (`~/.config/Open DeepTutor`).
  - Confirm window chrome decision; adjust `HEADER_HEIGHT` / `titleBarStyle`
    path if the Linux WM needs the native frame.
- `apps/desktop/README.md`
  - Add the `linux-x64` row (AppImage + deb) and build prerequisites
    (build on Linux, `uv`, Node 22, `appimagetool`, `dpkg-deb`).
- `.github/workflows/desktop-release.yml`
  - Add `linux-x64` matrix entry (runner `ubuntu-24.04`).
  - Install `appimagetool` (download from AppImageKit release) in the job.
  - Add to "Attach downloads" the `out/*.AppImage` and `out/*.deb` globs.
  - Add to `verify-release` expected assets:
    `Open-DeepTutor-Linux-<tag>.AppImage`, `Open-DeepTutor-Linux-<tag>.deb`,
    and their unversioned aliases.
- `web/lib/version.ts`
  - Add `"Linux; x64"` and `Linux` entries to `EDITIONS`.

### Tests / verification

- `apps/desktop/test/platform.test.mjs`: add Linux cases for `targetId()`,
  `edition()`, `runtimeLayout()`, `agentMarker()`.
- `web/tests/version.test.ts`: add the Linux edition cases.
- CI smoke (`npm run smoke -- --target linux-x64`) boots the bundled core on
  Linux with no developer tools on PATH; `systemPath()` must yield a POSIX
  `/usr/bin` path.
- Package smoke: run `appimagetool` and `dpkg-deb` on Linux and verify the
  produced artifacts exist and are non-empty; verify the AppImage launches and
  the .deb installs/opens in a headless check or documents how to verify
  manually.

## What's left to the builder

- Confirm the exact `uv` Python build id for `cpython-3.12.13-linux-x86_64-none`
  (or the correct cpdef name) at build time.
- Decide and verify the Linux window chrome (`titleBarStyle` vs native frame).
- Pin the `appimagetool` version/download URL and confirm it runs on
  `ubuntu-24.04` (it needs FUSE or can run with `--appimage-extract-and-run`;
  the AppImage build step may need `--no-appstream` or a stub to avoid
  requiring appstream metadata).
- Confirm the AppRun script is robust (no hardcoded absolute paths, uses the
  bundled Node, launches the bundled Electron).
