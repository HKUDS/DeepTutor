import test from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync, spawnSync } from 'node:child_process';
import { mkdtemp, mkdir, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { pythonInstallArgs, verifyRuntimePython } from '../scripts/lib/runtime-python.mjs';

// The shell suite runs before the target Python is downloaded. Use a local
// interpreter for these offline fixtures when one is available.
const python = process.platform === 'win32' ? 'python' : 'python3';
const skip = spawnSync(python, ['-I', '-c', 'pass']).status !== 0 && 'No local Python 3';

async function fixture(t) {
  const dir = await mkdtemp(path.join(tmpdir(), 'desktop python '));
  t.after(() => rm(dir, { recursive: true, force: true }));
  return dir;
}

test('desktop resolves the Claude extra from the archived build alongside full', { skip }, async t => {
  const build = await fixture(t);
  await writeFile(path.join(build, 'build_metadata.py'),
    "def source_optional_dependencies():\n    return {'claude-code': ['claude-agent-sdk==0.2.999'], 'other': ['unused']}\n");
  for (const pip of [[], ['--only-binary', ':all:']]) {
    assert.deepEqual(pythonInstallArgs(python, build, pip), [
      'pip', 'install', '--break-system-packages', '--python', python, ...pip,
      '--no-binary', 'claude-agent-sdk', '--reinstall-package', 'claude-agent-sdk',
      '-r', path.join(build, 'requirements/full.txt'), 'claude-agent-sdk==0.2.999',
    ]);
  }
});

test('assembled Python must load the SDK without a bundled CLI', { skip }, async t => {
  const env = await fixture(t);
  execFileSync(python, ['-m', 'venv', '--without-pip', env]);
  const executable = path.join(env, process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
  const packages = JSON.parse(execFileSync(executable, ['-I', '-c',
    "import json, sysconfig; print(json.dumps(sysconfig.get_path('purelib')))"], { encoding: 'utf8' }));
  const sdk = path.join(packages, 'claude_agent_sdk');
  const expectImportFailure = reason => assert.throws(() => verifyRuntimePython(executable), error => {
    assert.match(error.stderr.toString(), reason);
    assert.match(error.stderr.toString(), /Rebuild without --assemble\./);
    return true;
  });
  expectImportFailure(/No module named 'claude_agent_sdk'/);
  await mkdir(path.join(sdk, '_bundled'), { recursive: true });
  await writeFile(path.join(sdk, '__init__.py'), "raise ImportError('missing SDK dependency')\n");
  expectImportFailure(/missing SDK dependency/);
  await writeFile(path.join(sdk, '__init__.py'), 'ClaudeAgentOptions = ClaudeSDKClient = object\n');
  verifyRuntimePython(executable);
  await writeFile(path.join(sdk, '_bundled', process.platform === 'win32' ? 'claude.exe' : 'claude'), '');
  assert.throws(() => verifyRuntimePython(executable), /bundled Claude Code CLI/);
});
