import { packager } from '@electron/packager';
import { mkdir, rm, writeFile, cp, access, symlink, lstat, readdir, chmod } from 'node:fs/promises';
import { execFileSync } from 'node:child_process';
import path from 'node:path';
import { appRoot } from '../../scripts/lib/target.mjs';
import { PACKAGER, stageApp } from '../../scripts/lib/stage.mjs';

export const APPIMAGE_APP_SUBDIR = 'app';
export const DEB_INSTALL_DIR = '/opt/open-deeptutor';
export const EXECUTABLE_NAME = 'open-deeptutor';
export const CHROME_SANDBOX = 'chrome-sandbox';

export function appRunScript() {
  return [
    '#!/bin/sh',
    'set -e',
    `exec "$(dirname "$0")/${APPIMAGE_APP_SUBDIR}/${EXECUTABLE_NAME}" "$@"`,
    '',
  ].join('\n');
}

export function desktopEntry(execPath) {
  return [
    '[Desktop Entry]',
    'Name=Open DeepTutor',
    'Comment=Open DeepTutor for Linux',
    `Exec=${execPath}`,
    `Icon=${EXECUTABLE_NAME}`,
    'Terminal=false',
    'Type=Application',
    'Categories=Education;',
    '',
  ].join('\n');
}

// The packaged tree keeps whatever modes the build left behind (a private 0700
// top directory, world-writable files). dpkg installs modes exactly as packaged,
// so give the payload ordinary ones: directories 0755, files 0644 or 0755, and
// Chromium's SUID sandbox helper 4755 (root-owned via --root-owner-group).
export async function normalizeDebModes(root) {
  const sandbox = path.join(root, 'opt', EXECUTABLE_NAME, CHROME_SANDBOX);
  async function visit(entry) {
    const stats = await lstat(entry);
    if (stats.isSymbolicLink()) return;
    if (stats.isDirectory()) {
      await chmod(entry, 0o755);
      for (const name of await readdir(entry)) await visit(path.join(entry, name));
    } else if (entry === sandbox) {
      await chmod(entry, 0o4755);
    } else {
      await chmod(entry, stats.mode & 0o111 ? 0o755 : 0o644);
    }
  }
  await visit(root);
}

/** Builds the .deb from a staged tree so installed files are root-owned with sane modes. */
export async function buildDeb(debRoot, deb) {
  await normalizeDebModes(debRoot);
  execFileSync('dpkg-deb', ['--root-owner-group', '--build', debRoot, deb], { stdio: 'inherit' });
}

async function findTool(name) {
  const candidates = [path.join(process.env.OPEN_DEEPTUTOR_TOOLS ?? '', name), name];
  for (const candidate of candidates) {
    if (!path.isAbsolute(candidate)) return candidate;
    try { await access(candidate); return candidate; } catch { /* next */ }
  }
}

// Open-DeepTutor-Linux-v<version>.AppImage and Open-DeepTutor-Linux-v<version>.deb
export default async function packageLinux(target) {
  const { stage, version, pkg, out } = await stageApp(target);
  // The packager emits a directory containing the Electron binary
  // (`open-deeptutor`), the app (asar) and the bundled seed resource.
  const [built] = await packager({
    ...PACKAGER, dir: stage, out,
    appVersion: version, electronVersion: pkg.devDependencies.electron,
    platform: 'linux', arch: target.arch,
    icon: path.join(appRoot, 'assets/mark.png'),
    executableName: EXECUTABLE_NAME,
    extraResource: [target.seed],
    appCopyright: 'Copyright HKUDS. Licensed under Apache-2.0.',
  });

  const stem = `${target.artifact}-v${version}`;

  // AppImage: copy the packaged directory to `app/` so AppRun executes the binary inside it.
  const appDir = path.join(target.local, 'appdir');
  await rm(appDir, { recursive: true, force: true });
  await mkdir(appDir, { recursive: true });
  await writeFile(path.join(appDir, 'AppRun'), appRunScript(), { mode: 0o755 });
  await cp(built, path.join(appDir, APPIMAGE_APP_SUBDIR), { recursive: true });
  await cp(path.join(appRoot, 'assets/mark.png'), path.join(appDir, `${EXECUTABLE_NAME}.png`));
  await writeFile(
    path.join(appDir, `${EXECUTABLE_NAME}.desktop`),
    desktopEntry(`${APPIMAGE_APP_SUBDIR}/${EXECUTABLE_NAME}`),
    { mode: 0o644 },
  );

  const appImage = path.join(out, `${stem}.AppImage`);
  await rm(appImage, { force: true });
  const appimagetool = await findTool('appimagetool');
  // --appimage-extract-and-run runs the tool even when FUSE is unavailable in
  // a container; --no-appstream skips the AppStream catalog requirement.
  execFileSync(appimagetool, ['--appimage-extract-and-run', '--no-appstream', appDir, appImage], { stdio: 'inherit' });

  // .deb: install the packaged tree directly under /opt/open-deeptutor (no spaces)
  // with a /usr/bin symlink, desktop entry, and icon.
  const deb = path.join(out, `${stem}.deb`);
  await rm(deb, { force: true });
  const debRoot = path.join(target.local, 'deb');
  await rm(debRoot, { recursive: true, force: true });
  await mkdir(path.join(debRoot, 'DEBIAN'), { recursive: true });
  await mkdir(path.join(debRoot, 'opt'), { recursive: true });
  await mkdir(path.join(debRoot, 'usr', 'bin'), { recursive: true });
  await mkdir(path.join(debRoot, 'usr', 'share', 'applications'), { recursive: true });
  await mkdir(path.join(debRoot, 'usr', 'share', 'icons', 'hicolor', '512x512', 'apps'), { recursive: true });
  await cp(built, path.join(debRoot, 'opt', EXECUTABLE_NAME), { recursive: true });
  await symlink(`${DEB_INSTALL_DIR}/${EXECUTABLE_NAME}`, path.join(debRoot, 'usr', 'bin', EXECUTABLE_NAME));
  await cp(path.join(appRoot, 'assets/mark.png'), path.join(debRoot, 'usr', 'share', 'icons', 'hicolor', '512x512', 'apps', `${EXECUTABLE_NAME}.png`));
  await writeFile(
    path.join(debRoot, 'usr', 'share', 'applications', `${EXECUTABLE_NAME}.desktop`),
    desktopEntry(`${DEB_INSTALL_DIR}/${EXECUTABLE_NAME}`),
    { mode: 0o644 },
  );
  await writeFile(path.join(debRoot, 'DEBIAN', 'control'), [
    `Package: ${EXECUTABLE_NAME}`,
    `Version: ${version}`,
    `Architecture: amd64`,
    `Maintainer: HKUDS <bingxizhao39@gmail.com>`,
    `Description: Open DeepTutor for Linux`,
    ` DeepTutor's local runtime in a native window.`,
    '',
  ].join('\n'), { mode: 0o644 });

  await buildDeb(debRoot, deb);
  return [appImage, deb];
}
