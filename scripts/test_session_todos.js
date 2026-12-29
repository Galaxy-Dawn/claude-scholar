'use strict';

const assert = require('node:assert/strict');
const { execFileSync } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const test = require('node:test');
const { getTodoInfo } = require('../hooks/hook-common');

function fixture(t, content) {
  const cwd = fs.mkdtempSync(path.join(os.tmpdir(), 'scholar todos '));
  t.after(() => fs.rmSync(cwd, { recursive: true, force: true }));
  fs.writeFileSync(path.join(cwd, 'TODO.md'), content);
  return cwd;
}

test('count all tasks even when the first line is a task', (t) => {
  const cwd = fixture(t, '- [x] Done\n- [ ] Next\n* [X] Also done\n');
  const { total, done, pending } = getTodoInfo(cwd);
  assert.deepEqual({ total, done, pending }, { total: 3, done: 2, pending: 1 });
});

test('SessionStart and SessionEnd agree on tasks after a heading', (t) => {
  const cwd = fixture(t, [
    '# Tasks', '', '- [ ] Build', '* [x] Review', 'Text [ ] here', '* [ ] Run', '- [X] Ship',
  ].join('\r\n'));
  function runHook(file) {
    const output = execFileSync(process.execPath, [path.join(__dirname, '..', 'hooks', file)], {
      cwd,
      env: { ...process.env, HOME: cwd, USERPROFILE: cwd },
      input: JSON.stringify({ cwd, session_id: 'test-todos' }),
      encoding: 'utf8',
      timeout: 10000,
    });
    return JSON.parse(output).systemMessage;
  }

  const start = runHook('session-start.js');
  runHook('session-summary.js');
  const logDir = path.join(cwd, '.claude', 'logs');
  const log = fs.readFileSync(path.join(logDir, fs.readdirSync(logDir)[0]), 'utf8');
  assert.match(start, /2 pending \/ 2 completed/);
  assert.match(start, /Recent todos:\n  - Build\n  - Run\n/);
  assert.match(log, /Update todos: TODO\.md \(2 pending\)/);
});
