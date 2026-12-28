import assert from 'node:assert/strict';
import { fork } from 'node:child_process';
import { once } from 'node:events';
import { appendFile, mkdir, mkdtemp, readFile, realpath, rename, rm, symlink, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';
import { runInNewContext } from 'node:vm';
import { restoreWorkspace, snapshotWorkspace } from '../src/snapshot.mjs';

const main = await readFile(new URL('../src/main.mjs', import.meta.url), 'utf8');
const functions = [...main.matchAll(/^async function (writeJSON|readJSON|recoverInterruptedUpgrade|openAndActivate|logBackupFailure|boot|installUpdate)\([^]*?^\}/gm)]
  .map(match => match[0]).join('\n');
const previous = { runtimeId: 'old' };
const candidate = { runtimeId: 'new' };

function session(root, action) {
  const database = new DatabaseSync(path.join(root, 'sessions.sqlite3'));
  try { return action(database); } finally { database.close(); }
}

function run(root, command, openContent, installed = candidate) {
  const runtimeHome = path.join(root, 'workspace');
  return runInNewContext(`${functions}\n${command}`, {
    userRoot: root, runtimeHome, activeFile: path.join(root, 'active.json'),
    transactionFile: path.join(root, 'upgrade.json'),
    logPath: path.join(root, 'logs/runtime.log'),
    path, appendFile, mkdir, readFile, writeFile, rename, openContent,
    restoreWorkspace, snapshotWorkspace,
    busy: false, quitting: false, active: { manifest: previous }, publicKey: '',
    window: {}, t: key => key, buildMenu() {}, publish() {}, status() {}, stopWorker() {},
    dialog: {
      showOpenDialog: () => ({ filePaths: ['seed'] }),
      showMessageBox: () => ({ response: 1 }),
    },
    startupManifest: () => installed === previous
      ? { manifestFile: 'old' }
      : { manifestFile: 'seed', previous, installed: 'old' },
    installBundle: () => ({ manifest: installed }),
    launchRuntime: async ({ manifest }) => {
      if (manifest === previous) return { url: 'http://localhost/' };
      session(runtimeHome, database => database.exec("UPDATE messages SET content = 'candidate answer'"));
      await writeFile(path.join(runtimeHome, 'knowledge/document.txt'), 'candidate document');
      return { url: 'http://localhost/' };
    },
    watchInterface() {}, refreshInterface() {}, logStartupFailure(error) { throw error; },
  });
}

if (process.argv[2] === 'interrupt') {
  await run(process.argv[3], process.argv[4], () => {
    process.send('loading');
    return new Promise(() => setInterval(() => {}, 1000));
  });
} else for (const [entry, command] of [['overlay', 'boot()'], ['manual update', 'installUpdate()']]) {
  test(`an interrupted ${entry} restores the previous manifest and workspace before retry`, { timeout: 20000 }, async t => {
    const root = await mkdtemp(path.join(tmpdir(), 'desktop-upgrade-'));
    t.after(() => rm(root, { recursive: true, force: true }));
    const physical = path.join(root, 'data');
    const linked = path.join(root, 'linked');
    await mkdir(path.join(physical, 'workspace/knowledge'), { recursive: true });
    await symlink(physical, linked, process.platform === 'win32' ? 'junction' : 'dir');
    await writeFile(path.join(linked, 'active.json'), JSON.stringify(previous));
    session(path.join(linked, 'workspace'), database => database.exec(
      "CREATE TABLE messages (id INTEGER PRIMARY KEY, content TEXT); INSERT INTO messages VALUES (42, 'previous answer')",
    ));
    await writeFile(path.join(linked, 'workspace/knowledge/document.txt'), 'previous document');
    await mkdir(path.join(linked, 'workspace/legacy-state'));
    await writeFile(path.join(linked, 'workspace/legacy-state/saved'), 'previous state');
    const json = async name => JSON.parse(await readFile(path.join(linked, name), 'utf8'));
    const child = fork(fileURLToPath(import.meta.url), ['interrupt', linked, command], {
      execArgv: [], stdio: ['ignore', 'ignore', 'inherit', 'ipc'],
    });
    const exited = once(child, 'exit');
    try {
      assert.equal(await Promise.race([once(child, 'message').then(([message]) => message), exited]), 'loading');
    } finally {
      child.kill('SIGKILL');
      await exited;
    }
    assert.equal((await json('upgrade.json')).phase, 'testing');
    assert.deepEqual(await json('active.json'), previous);
    const stateFile = path.join(physical, 'workspace/knowledge/document.txt');
    const stateDir = path.join(physical, 'workspace/legacy-state');
    await rm(stateFile);
    await mkdir(stateFile);
    await writeFile(path.join(stateFile, 'candidate-state'), 'candidate state');
    await rm(stateDir, { recursive: true });
    await writeFile(stateDir, 'candidate file');
    await writeFile(path.join(linked, 'active.json'), JSON.stringify(candidate));

    await run(linked, 'boot()', async (_ready, installed) => {
      assert.deepEqual(installed.manifest, previous);
      assert.equal((await json('upgrade.json')).phase, 'recovered');
      assert.equal(await readFile(stateFile, 'utf8'), 'previous document');
      assert.equal(await readFile(path.join(stateDir, 'saved'), 'utf8'), 'previous state');
      return true;
    }, previous);
    assert.equal(await realpath(linked), await realpath(physical));
    assert.equal((await json('upgrade.json')).phase, 'recovered');
    assert.deepEqual(await json('active.json'), previous);
    const answer = session(path.join(physical, 'workspace'), database =>
      database.prepare('SELECT content FROM messages WHERE id = 42').get());
    assert.equal(answer.content, 'previous answer');
    assert.equal(await readFile(path.join(physical, 'workspace/knowledge/document.txt'), 'utf8'), 'previous document');
    await run(linked, command, async () => true);
    assert.deepEqual(await json('active.json'), candidate);
    assert.equal((await json('upgrade.json')).phase, 'complete');
  });

  test(`a failed backup during ${entry} is logged and the update can continue`, async t => {
    const root = await mkdtemp(path.join(tmpdir(), 'desktop-backup-warning-'));
    t.after(() => rm(root, { recursive: true, force: true }));
    const workspace = path.join(root, 'workspace');
    await mkdir(path.join(workspace, 'knowledge'), { recursive: true });
    await writeFile(path.join(root, 'backups'), 'blocks backup directory creation');
    await writeFile(path.join(root, 'active.json'), JSON.stringify(previous));
    session(workspace, database => database.exec(
      "CREATE TABLE messages (content TEXT); INSERT INTO messages VALUES ('previous answer')",
    ));
    await run(root, command, async () => true);
    assert.match(await readFile(path.join(root, 'logs/runtime.log'), 'utf8'), /Desktop workspace backup failed:/);
    assert.deepEqual(JSON.parse(await readFile(path.join(root, 'active.json'), 'utf8')), candidate);
    const transaction = JSON.parse(await readFile(path.join(root, 'upgrade.json'), 'utf8'));
    assert.equal(transaction.phase, 'complete');
    assert.equal(transaction.backup, undefined);
  });
}
