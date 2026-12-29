'use strict';

const assert = require('node:assert/strict');
const { spawnSync } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const test = require('node:test');

const root = path.join(__dirname, '..');
const settings = JSON.parse(fs.readFileSync(path.join(root, 'settings.json.template'), 'utf8'));
const launcher = settings.hooks.SessionStart[0].hooks[0].command;

for (const withHelpers of [false, true]) {
  test(`SessionStart launcher ${withHelpers ? 'with' : 'without'} package manager helpers`, (t) => {
    const home = fs.mkdtempSync(path.join(os.tmpdir(), 'scholar manual '));
    t.after(() => fs.rmSync(home, { recursive: true, force: true }));
    const files = ['hooks/session-start.js', 'hooks/hook-common.js'];
    if (withHelpers) files.push('scripts/lib/package-manager.js', 'scripts/lib/utils.js');
    for (const file of files) {
      const dest = path.join(home, '.claude', file);
      fs.mkdirSync(path.dirname(dest), { recursive: true });
      fs.copyFileSync(path.join(root, file), dest);
    }

    const result = spawnSync(launcher, {
      shell: process.env.SCHOLAR_TEST_SHELL || true,
      cwd: home,
      env: { ...process.env, HOME: home, USERPROFILE: home, CLAUDE_PACKAGE_MANAGER: 'pnpm' },
      input: JSON.stringify({ cwd: home, hook_event_name: 'SessionStart' }),
      encoding: 'utf8',
      timeout: 10000,
    });
    assert.ifError(result.error);
    assert.equal(result.status, 0, result.stderr);
    const { continue: proceed, systemMessage } = JSON.parse(result.stdout);
    assert.equal(proceed, true);
    assert.match(systemMessage, /Session started/);
    assert.match(systemMessage, /Available commands/);
    if (withHelpers) assert.match(systemMessage, /Package manager: pnpm \(environment\)/);
    else assert.doesNotMatch(systemMessage, /Package manager:/);
  });
}
