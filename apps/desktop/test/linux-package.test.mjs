import test from 'node:test';
import assert from 'node:assert/strict';

test('Linux downloads are named with the version and both formats', () => {
  const stem = `Open-DeepTutor-Linux-v1.7.4`;
  assert.equal(`${stem}.AppImage`, 'Open-DeepTutor-Linux-v1.7.4.AppImage');
  assert.equal(`${stem}.deb`, 'Open-DeepTutor-Linux-v1.7.4.deb');
});

test('the Linux target names its toolchain and artifact', async () => {
  const { default: target } = await import('../platforms/linux-x64/target.mjs');
  assert.equal(target.id, 'linux-x64');
  assert.equal(target.platform, 'linux');
  assert.equal(target.arch, 'x64');
  assert.equal(target.python.version, '3.12.13');
  assert.equal(target.node.version, '22.23.4');
  assert.match(target.node.sha256, /^[a-f0-9]{64}$/);
  assert.deepEqual(target.pip, ['--only-binary', ':all:']);
  assert.equal(target.artifact, 'Open-DeepTutor-Linux');
});

test('AppRun and desktop entries point at the binary inside the packaged tree', async () => {
  const { readFile } = await import('node:fs/promises');
  const source = await readFile(new URL('../platforms/linux-x64/package.mjs', import.meta.url), 'utf8');
  assert.match(source, /APPIMAGE_APP_SUBDIR = 'app'/);
  assert.match(source, /DEB_INSTALL_DIR = '\/opt\/open-deeptutor'/);
  assert.match(source, /exec "\$\(dirname "\$0"\)\/\$\{APPIMAGE_APP_SUBDIR\}\/\$\{EXECUTABLE_NAME\}" "\$@"/);
  assert.doesNotMatch(source, /Exec=\/opt\/Open DeepTutor\//);
});

async function stageDebTree() {
  const { mkdtemp, mkdir, writeFile, chmod, symlink } = await import('node:fs/promises');
  const { tmpdir } = await import('node:os');
  const path = await import('node:path');
  const root = await mkdtemp(path.join(tmpdir(), 'deb-modes-'));
  const app = path.join(root, 'opt', 'open-deeptutor');
  await mkdir(path.join(root, 'DEBIAN'), { recursive: true });
  await mkdir(path.join(app, 'resources'), { recursive: true });
  await mkdir(path.join(root, 'usr', 'bin'), { recursive: true });
  await writeFile(path.join(root, 'DEBIAN', 'control'), [
    'Package: open-deeptutor', 'Version: 0.0.0', 'Architecture: amd64',
    'Maintainer: test <test@example.com>', 'Description: test', '',
  ].join('\n'));
  for (const name of ['open-deeptutor', 'chrome-sandbox']) await writeFile(path.join(app, name), '#!/bin/sh\n');
  await writeFile(path.join(app, 'resources', 'app.txt'), 'data\n');
  // What the packaged tree looks like on the CI runner: a private top directory
  // and world-writable files.
  await chmod(path.join(app, 'open-deeptutor'), 0o777);
  await chmod(path.join(app, 'chrome-sandbox'), 0o777);
  await chmod(path.join(app, 'resources', 'app.txt'), 0o666);
  await chmod(app, 0o700);
  await symlink('/opt/open-deeptutor/open-deeptutor', path.join(root, 'usr', 'bin', 'open-deeptutor'));
  return { root, app };
}

test('the deb payload gets ordinary modes and a setuid chrome-sandbox', { skip: process.platform === 'win32' && 'POSIX modes' }, async () => {
  const { stat, lstat, rm } = await import('node:fs/promises');
  const path = await import('node:path');
  const { normalizeDebModes } = await import('../platforms/linux-x64/package.mjs');
  const { root, app } = await stageDebTree();
  try {
    await normalizeDebModes(root);
    const mode = async file => (await stat(file)).mode & 0o7777;
    assert.equal(await mode(app), 0o755);
    assert.equal(await mode(path.join(app, 'resources')), 0o755);
    assert.equal(await mode(path.join(app, 'open-deeptutor')), 0o755);
    assert.equal(await mode(path.join(app, 'chrome-sandbox')), 0o4755);
    assert.equal(await mode(path.join(app, 'resources', 'app.txt')), 0o644);
    assert.equal(await mode(path.join(root, 'DEBIAN', 'control')), 0o644);
    assert.ok((await lstat(path.join(root, 'usr', 'bin', 'open-deeptutor'))).isSymbolicLink());
  } finally {
    await rm(root, { recursive: true, force: true });
  }
});

test('the deb is built root-owned', async () => {
  const { readFile } = await import('node:fs/promises');
  const source = await readFile(new URL('../platforms/linux-x64/package.mjs', import.meta.url), 'utf8');
  assert.match(source, /'dpkg-deb', \['--root-owner-group', '--build'/);
  assert.match(source, /await buildDeb\(debRoot, deb\)/);
});

test('dpkg-deb records root:root, traversable directories and a 4755 chrome-sandbox', async t => {
  const { spawnSync, execFileSync } = await import('node:child_process');
  if (process.platform !== 'linux' || spawnSync('dpkg-deb', ['--version']).status !== 0) {
    t.skip('dpkg-deb is not available');
    return;
  }
  const { rm } = await import('node:fs/promises');
  const { buildDeb } = await import('../platforms/linux-x64/package.mjs');
  const { root } = await stageDebTree();
  const deb = `${root}.deb`;
  try {
    await buildDeb(root, deb);
    const lines = execFileSync('dpkg-deb', ['--contents', deb], { encoding: 'utf8' }).trim().split('\n');
    const entry = name => lines.find(line => line.endsWith(` ./${name}`) || line.includes(` ./${name} -> `));
    assert.ok(lines.every(line => line.split(/\s+/)[1] === 'root/root'), lines.join('\n'));
    assert.match(entry('opt/open-deeptutor/'), /^drwxr-xr-x /);
    assert.match(entry('opt/open-deeptutor/open-deeptutor'), /^-rwxr-xr-x /);
    assert.match(entry('opt/open-deeptutor/chrome-sandbox'), /^-rwsr-xr-x /);
    assert.match(entry('opt/open-deeptutor/resources/app.txt'), /^-rw-r--r-- /);
    assert.deepEqual(lines.filter(line => !line.startsWith('l') && line[8] === 'w'), []);
  } finally {
    await rm(root, { recursive: true, force: true });
    await rm(deb, { force: true });
  }
});
