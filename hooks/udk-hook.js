// Universal Dev Kit hook launcher for plugin hosts (Claude Code, Codex).
// Loaded with: node -e "require(<plugin root>/hooks/udk-hook.js)" HOST EVENT
// It needs no shell features, so the same command works under cmd, PowerShell, and POSIX shells.
// Finds Python 3.10+, forwards the native payload on stdin, and denies an edit when the check cannot run.
'use strict';

const fs = require('fs');
const path = require('path');
const { spawnSync } = require('child_process');

const args = process.argv.slice(1).filter((value) => !value.endsWith('udk-hook.js'));
const [host, event] = args;
const root = path.resolve(__dirname, '..');
const devkit = path.join(root, 'devkit.py');

function deny(reason) {
  if (event === 'pre-tool-use') {
    process.stdout.write(JSON.stringify({
      hookSpecificOutput: { hookEventName: 'PreToolUse', permissionDecision: 'deny', permissionDecisionReason: reason },
    }) + '\n');
  }
  process.exit(0);
}

function python() {
  // The Windows Store "python3" alias exits with an error, so prefer python and py there.
  const names = process.platform === 'win32' ? ['python', 'py', 'python3'] : ['python3', 'python'];
  for (const name of names) {
    const probe = spawnSync(name, ['-c', 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)'], {
      stdio: 'ignore', windowsHide: true, timeout: 10000,
    });
    if (!probe.error && probe.status === 0) return name;
  }
  return null;
}

let input = '';
try {
  input = fs.readFileSync(0, 'utf8');
} catch (error) {
  input = '';
}
const interpreter = python();
if (!interpreter) deny('Universal Dev Kit needs Python 3.10+ on PATH to check this action.');
const result = spawnSync(interpreter, ['-B', devkit, 'hook', '--host', host, '--event', event], {
  input, encoding: 'utf8', windowsHide: true, timeout: 55000, maxBuffer: 16 * 1024 * 1024,
  env: { ...process.env, PYTHONUTF8: '1' },
});
if (result.stderr) process.stderr.write(result.stderr);
if (result.error || result.status !== 0) {
  deny(`Universal Dev Kit hook failed (${result.error ? result.error.message : 'exit ' + result.status}).`);
}
process.stdout.write(result.stdout || '');
