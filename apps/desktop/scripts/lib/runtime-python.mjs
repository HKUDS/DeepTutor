import { execFileSync } from 'node:child_process';
import path from 'node:path';

export function pythonInstallArgs(python, build, pip = []) {
  // DEEPTUTOR_SOURCE can point to a different checkout. Read its archived
  // version constraints with the target interpreter before installing anything.
  const claudeCode = JSON.parse(execFileSync(python, ['-E', '-S', '-B', '-c', [
    'import json',
    'from build_metadata import source_optional_dependencies',
    "print(json.dumps(source_optional_dependencies()['claude-code']))",
  ].join('\n')], { cwd: build, encoding: 'utf8' }));
  return [
    'pip', 'install', '--break-system-packages', '--python', python, ...pip,
    // The wheel ships its own CLI, which would shadow the user's installation.
    // Replace it even if a previous build cached that version in this Python.
    '--no-binary', 'claude-agent-sdk', '--reinstall-package', 'claude-agent-sdk',
    '-r', path.join(build, 'requirements/full.txt'), ...claudeCode,
  ];
}

// Check the copied runtime even on --assemble, isolated from host packages.
export function verifyRuntimePython(python) {
  execFileSync(python, ['-I', '-B', '-c', [
    'from pathlib import Path',
    'try:',
    '    import claude_agent_sdk',
    '    from claude_agent_sdk import ClaudeAgentOptions, ClaudeSDKClient',
    'except ImportError as exc:',
    "    raise SystemExit(f'Cannot import the Claude Agent SDK ({exc}). Rebuild without --assemble.')",
    "bundled = Path(claude_agent_sdk.__file__).parent / '_bundled'",
    "if any((bundled / name).is_file() for name in ('claude', 'claude.exe')):",
    "    raise SystemExit('Unexpected bundled Claude Code CLI. Rebuild without --assemble.')",
  ].join('\n')], { stdio: 'pipe' });
}
