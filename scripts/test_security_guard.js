#!/usr/bin/env node
'use strict';

const assert = require('node:assert/strict');
const { spawnSync } = require('node:child_process');
const path = require('node:path');
const test = require('node:test');

const root = path.join(__dirname, '..');

function runGuard(tool, input, expectedStatus = 0) {
  const result = spawnSync(process.execPath, [path.join(root, 'hooks/security-guard.js')], {
    cwd: root,
    input: JSON.stringify({ cwd: root, tool_name: tool, tool_input: input }),
    encoding: 'utf8',
    timeout: 10000,
    windowsHide: true,
  });
  assert.ifError(result.error);
  assert.equal(result.status, expectedStatus, result.stderr);
  return JSON.parse(expectedStatus === 0 ? result.stdout : result.stderr);
}

for (const [tool, input, reason] of [
  ['Bash', { command: 'git reset --hard' }, 'git reset --hard'],
  ['Bash', { command: 'git push -f origin main' }, 'git push'],
  ['Bash', { command: 'git push origin main --force' }, 'git push'],
  ['Bash', { command: 'git push --force-with-lease=main:abc origin main' }, 'git push'],
  ['Bash', { command: 'git push origin "-f"' }, 'git push'],
  ['Write', { file_path: '.env.local' }, '.env.local'],
  ['Edit', { file_path: 'key.pem' }, 'key.pem'],
]) {
  test('requests confirmation for ' + (input.command || input.file_path), () => {
    const { hookSpecificOutput } = runGuard(tool, input);
    assert.equal(hookSpecificOutput?.hookEventName, 'PreToolUse');
    assert.equal(hookSpecificOutput.permissionDecision, 'ask');
    assert.ok(hookSpecificOutput.permissionDecisionReason.includes(reason));
  });
}

test('leaves ordinary pushes to the normal permission rules', () => {
  for (const command of ['git push origin feature-fix', 'git push origin docs--force', 'git push origin main']) {
    assert.deepEqual(runGuard('Bash', { command }), { continue: true });
  }
});

test('a block takes precedence over confirmation', () => {
  const result = runGuard('Bash', { command: 'rm -rf /' }, 2);
  assert.equal(result.hookSpecificOutput.permissionDecision, 'deny');
});

for (const command of [
  'rm -rf /',
  'rm -fr /',
  'rm -r -f /',
  'rm -Rf /',
  'rm --recursive --force /',
  'rm -rfv /etc',
  'rm -r /etc',
  'rm --recursive /etc',
  'rm -Rf /home/alice',
  'rm --recursive --force /Users/alice',
  'rm -fr /Users/alice/',
  'sudo rm -fr /',
  'rm notes.txt && rm -Rf /',
  'rm -rf -- /',
  'rm -rf foo /',
  'rm -rf /tmp/a /etc/passwd',
  'rm -rf /tmp/a /home/alice',
  'rm -rf foo -- /',
  '/bin/rm -rf /',
  '\\rm -rf /',
  'sudo \\rm -rf /etc',
  '$(rm -rf /)',
  'rm -rf build \\\n  /etc/passwd',
  'rm -rf / # clean up',
]) {
  test('blocks catastrophic rm command: ' + command, () => {
    const { hookSpecificOutput } = runGuard('Bash', { command }, 2);
    assert.equal(hookSpecificOutput?.permissionDecision, 'deny');
  });
}

for (const command of [
  'rm -R build',
  'rm --recursive build',
  'rm --force build',
  'rm -rf build',
  'rm -vrf build',
  'rm -fr ~/',
  'rm -rf "/"',
  'rm -rf /tmp/x',
  'echo "rm -rf /"',
  'git rm -r docs',
  'rm -f a.txt && rm -r /',
  'rm -r /home/alice',
  'rm -rf build && ls /',
  'rm -rf build; ls /etc',
  '\\rm -rf build',
  'rm -rf build # leaves / alone',
  'rm -rf build > /etc/motd',
]) {
  test('requests confirmation for rm command: ' + command, () => {
    const { hookSpecificOutput } = runGuard('Bash', { command });
    assert.equal(hookSpecificOutput?.hookEventName, 'PreToolUse');
    assert.equal(hookSpecificOutput.permissionDecision, 'ask');
    assert.ok(hookSpecificOutput.permissionDecisionReason.includes('rm -rf'));
  });
}

test('leaves ordinary rm and package removal commands to normal permission rules', () => {
  for (const command of [
    'rm notes.txt',
    'npm rm lodash',
    'rm -- -rf /',
    'xterm -fg white',
    'alarm -r 10',
    'perform -rf /',
    'my-rm -r build',
  ]) {
    assert.deepEqual(runGuard('Bash', { command }), { continue: true });
  }
});
