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
