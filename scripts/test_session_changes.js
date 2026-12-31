'use strict';

const assert = require('node:assert/strict');
const { execFileSync } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const test = require('node:test');
const { getGitInfo } = require('../hooks/hook-common');

function git(cwd, ...args) {
  execFileSync('git', [
    '-c', 'user.name=Test', '-c', 'user.email=test@example.com', '-c', 'commit.gpgsign=false', ...args,
  ], { cwd, stdio: 'pipe' });
}

function fixture(t) {
  const cwd = fs.mkdtempSync(path.join(os.tmpdir(), 'scholar changes '));
  t.after(() => fs.rmSync(cwd, { recursive: true, force: true }));
  git(cwd, 'init', '-q');
  fs.writeFileSync(path.join(cwd, 'README.md'), 'one\n');
  fs.writeFileSync(path.join(cwd, 'old_name.py'), 'pass\n');
  git(cwd, 'add', '.');
  git(cwd, 'commit', '-q', '-m', 'init');
  return cwd;
}

function runHook(file, cwd) {
  const output = execFileSync(process.execPath, [path.join(__dirname, '..', 'hooks', file)], {
    cwd,
    env: { ...process.env, HOME: cwd, USERPROFILE: cwd },
    input: JSON.stringify({ cwd, session_id: 'test-changes' }),
    encoding: 'utf8',
    timeout: 10000,
  });
  return JSON.parse(output).systemMessage;
}

test('keep the full name of a first entry that is only modified in the working tree', (t) => {
  const cwd = fixture(t);
  fs.appendFileSync(path.join(cwd, 'README.md'), 'two\n');

  assert.deepEqual(getGitInfo(cwd).changes, [' M README.md']);
  assert.match(runHook('session-start.js', cwd), /Uncommitted changes \(1 files\):\n  📝 README\.md\n/);
});

test('show names with spaces and non-ASCII characters as they are on disk', (t) => {
  const cwd = fixture(t);
  fs.appendFileSync(path.join(cwd, 'README.md'), 'two\n');
  fs.writeFileSync(path.join(cwd, 'meeting notes.md'), 'notes\n');
  fs.writeFileSync(path.join(cwd, '实验记录.md'), 'log\n');

  const { changes, changes_count: count } = getGitInfo(cwd);
  assert.deepEqual(changes, [' M README.md', '?? meeting notes.md', '?? 实验记录.md']);
  assert.equal(count, 3);

  const start = runHook('session-start.js', cwd);
  assert.match(start, /  📝 README\.md\n  ❓ meeting notes\.md\n  ❓ 实验记录\.md\n/);

  runHook('session-summary.js', cwd);
  const logDir = path.join(cwd, '.claude', 'logs');
  const log = fs.readFileSync(path.join(logDir, fs.readdirSync(logDir)[0]), 'utf8');
  assert.match(log, /```\n M README\.md\n\?\? meeting notes\.md\n\?\? 实验记录\.md\n```/);
});

test('report a rename as one entry with the old and new names', (t) => {
  const cwd = fixture(t);
  git(cwd, 'mv', 'old_name.py', 'new name.py');

  assert.deepEqual(getGitInfo(cwd).changes, ['R  old_name.py -> new name.py']);
  assert.match(runHook('session-start.js', cwd), /Uncommitted changes \(1 files\):\n  🔄 old_name\.py -> new name\.py\n/);
});
