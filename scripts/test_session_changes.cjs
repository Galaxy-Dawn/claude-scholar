'use strict';

const assert = require('node:assert/strict');
const { execFileSync } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { test } = require('node:test');
const { pathToFileURL } = require('node:url');

const root = path.resolve(__dirname, '..');
const supportsTypeStripping = Boolean(process.features && process.features.typescript);
const nodeSkipReason = supportsTypeStripping
  ? false
  : 'requires Node >= 22.18 for built-in TypeScript type stripping';

function git(cwd, ...args) {
  execFileSync('git', [
    '-c', 'user.name=Test',
    '-c', 'user.email=test@example.com',
    '-c', 'commit.gpgsign=false',
    ...args,
  ], { cwd, stdio: 'pipe' });
}

async function loadPlugins(t) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'scholar-opencode-plugins-'));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));

  const libDir = path.join(dir, 'lib');
  fs.mkdirSync(libDir, { recursive: true });

  const commonSrc = fs.readFileSync(path.join(root, 'plugins/lib/common.ts'), 'utf8')
    .replace(/import\s+\{\s*YAML\s*\}\s+from\s+["']bun["'];?/, 'const YAML = { parse: () => ({}) };');
  fs.writeFileSync(path.join(libDir, 'common.ts'), commonSrc, 'utf8');

  const summarySrc = fs.readFileSync(path.join(root, 'plugins/session-summary.ts'), 'utf8')
    .replace(/from\s+["']\.\/lib\/common["'];?/, 'from "./lib/common.ts";')
    .replace(
      /import\s+\{\s*Plugin\s*\}\s+from\s+["']@opencode\/plugin["'];?/,
      'const Plugin = { define: (spec) => spec };',
    );
  fs.writeFileSync(path.join(dir, 'session-summary.ts'), summarySrc, 'utf8');

  const common = await import(pathToFileURL(path.join(libDir, 'common.ts')).href);
  const summary = await import(pathToFileURL(path.join(dir, 'session-summary.ts')).href);
  return { common, summaryPlugin: summary.default };
}

async function runSessionSummary(summaryPlugin, cwd, projectDir) {
  const queue = [];
  let notify = null;

  const ctx = {
    location: { directory: projectDir },
    event: {
      subscribe() {
        return {
          async *[Symbol.asyncIterator]() {
            for (;;) {
              if (queue.length > 0) {
                yield queue.shift();
                continue;
              }
              const hasEvent = await new Promise((resolve) => {
                notify = resolve;
              });
              if (!hasEvent) break;
              yield queue.shift();
            }
          },
        };
      },
    },
  };

  const dispose = await summaryPlugin.setup(ctx);
  try {
    const push = (event) => {
      queue.push(event);
      if (notify) {
        const resolve = notify;
        notify = null;
        resolve(true);
      }
    };

    push({ type: 'session.created', data: { sessionID: 's1', location: { directory: projectDir } } });
    push({ type: 'session.deleted', data: { sessionID: 's1' } });

    const logDir = path.join(cwd, '.opencode', 'logs');
    const deadline = Date.now() + 5000;
    while (Date.now() < deadline) {
      if (fs.existsSync(logDir)) {
        const files = fs.readdirSync(logDir);
        if (files.length > 0) {
          return fs.readFileSync(path.join(logDir, files[0]), 'utf8');
        }
      }
      await new Promise((resolve) => setTimeout(resolve, 20));
    }
    assert.fail(`session log was not written under ${logDir}`);
  } finally {
    if (notify) {
      const resolve = notify;
      notify = null;
      resolve(false);
    }
    if (typeof dispose === 'function') dispose();
  }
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

test('parseStatusEntries preserves status columns and handles renames and special names', {
  skip: nodeSkipReason,
}, async (t) => {
  const { common } = await loadPlugins(t);
  assert.deepEqual(common.parseStatusEntries(''), []);
  assert.deepEqual(common.parseStatusEntries(' M README.md\0?? notes.md\0'), [
    ' M README.md',
    '?? notes.md',
  ]);
  assert.deepEqual(
    common.parseStatusEntries('R  new name.py\0old_name.py\0C  copy file.md\0src.md\0 M RC_name.txt\0'),
    [
      'R  old_name.py -> new name.py',
      'C  src.md -> copy file.md',
      ' M RC_name.txt',
    ],
  );
});

test('first entry unstaged keeps its leading status column in git info and work log', {
  skip: nodeSkipReason,
}, async (t) => {
  const { common, summaryPlugin } = await loadPlugins(t);
  const cwd = fixture(t);
  fs.appendFileSync(path.join(cwd, 'README.md'), 'two\n');

  const info = common.getGitInfo(cwd);
  assert.equal(info.is_repo, true);
  assert.equal(info.has_changes, true);
  assert.equal(info.changes_count, 1);
  assert.deepEqual(info.changes, [' M README.md']);

  const log = await runSessionSummary(summaryPlugin, cwd, cwd);
  assert.match(log, /## Changes\n-  M README\.md\n/);
});

test('staged and unstaged entries keep both status columns', {
  skip: nodeSkipReason,
}, async (t) => {
  const { common, summaryPlugin } = await loadPlugins(t);
  const cwd = fixture(t);
  fs.writeFileSync(path.join(cwd, 'staged.txt'), 'staged\n');
  git(cwd, 'add', 'staged.txt');
  fs.appendFileSync(path.join(cwd, 'README.md'), 'two\n');
  fs.appendFileSync(path.join(cwd, 'staged.txt'), 'more\n');

  const info = common.getGitInfo(cwd);
  assert.equal(info.changes_count, 2);
  assert.deepEqual(info.changes, [' M README.md', 'AM staged.txt']);

  const log = await runSessionSummary(summaryPlugin, cwd, cwd);
  assert.match(log, /## Changes\n-  M README\.md\n- AM staged\.txt\n/);
});

test('rename reports one entry with old and new names without quoting spaces', {
  skip: nodeSkipReason,
}, async (t) => {
  const { common, summaryPlugin } = await loadPlugins(t);
  const cwd = fixture(t);
  git(cwd, 'mv', 'old_name.py', 'new name.py');

  const info = common.getGitInfo(cwd);
  assert.equal(info.changes_count, 1);
  assert.deepEqual(info.changes, ['R  old_name.py -> new name.py']);

  const log = await runSessionSummary(summaryPlugin, cwd, cwd);
  assert.match(log, /## Changes\n- R  old_name\.py -> new name\.py\n/);
});

test('spaces and Chinese characters appear as they are on disk without quotes or escapes', {
  skip: nodeSkipReason,
}, async (t) => {
  const { common, summaryPlugin } = await loadPlugins(t);
  const cwd = fixture(t);
  fs.writeFileSync(path.join(cwd, 'meeting notes.md'), 'notes\n');
  fs.writeFileSync(path.join(cwd, '实验记录.md'), 'log\n');

  const info = common.getGitInfo(cwd);
  assert.equal(info.changes_count, 2);
  assert.deepEqual(info.changes, ['?? meeting notes.md', '?? 实验记录.md']);

  const log = await runSessionSummary(summaryPlugin, cwd, cwd);
  assert.match(log, /## Changes\n- \?\? meeting notes\.md\n- \?\? 实验记录\.md\n/);
});

test('untracked directory is reported with its trailing slash', {
  skip: nodeSkipReason,
}, async (t) => {
  const { common, summaryPlugin } = await loadPlugins(t);
  const cwd = fixture(t);
  fs.mkdirSync(path.join(cwd, 'notes_dir'));
  fs.writeFileSync(path.join(cwd, 'notes_dir', 'draft.md'), 'hi\n');

  const info = common.getGitInfo(cwd);
  assert.equal(info.changes_count, 1);
  assert.deepEqual(info.changes, ['?? notes_dir/']);

  const log = await runSessionSummary(summaryPlugin, cwd, cwd);
  assert.match(log, /## Changes\n- \?\? notes_dir\/\n/);
});

test('clean repository reports no changes', {
  skip: nodeSkipReason,
}, async (t) => {
  const { common, summaryPlugin } = await loadPlugins(t);
  const cwd = fixture(t);

  const info = common.getGitInfo(cwd);
  assert.equal(info.is_repo, true);
  assert.equal(info.has_changes, false);
  assert.equal(info.changes_count, 0);
  assert.deepEqual(info.changes, []);

  const log = await runSessionSummary(summaryPlugin, cwd, cwd);
  assert.match(log, /## Changes\nNo changes\n/);
});

test('directory outside a git repository reports is_repo false and no changes', {
  skip: nodeSkipReason,
}, async (t) => {
  const { common, summaryPlugin } = await loadPlugins(t);
  const cwd = fs.mkdtempSync(path.join(os.tmpdir(), 'scholar non-repo '));
  t.after(() => fs.rmSync(cwd, { recursive: true, force: true }));

  const info = common.getGitInfo(cwd);
  assert.equal(info.is_repo, false);
  assert.equal(info.branch, 'unknown');
  assert.equal(info.has_changes, false);
  assert.equal(info.changes_count, 0);
  assert.deepEqual(info.changes, []);

  const log = await runSessionSummary(summaryPlugin, cwd, cwd);
  assert.match(log, /## Changes\nNo changes\n/);
});

test('plain ASCII names with a staged first entry produce the exact same output', {
  skip: nodeSkipReason,
}, async (t) => {
  const { common, summaryPlugin } = await loadPlugins(t);
  const cwd = fixture(t);
  fs.writeFileSync(path.join(cwd, 'alpha.txt'), 'a\n');
  git(cwd, 'add', 'alpha.txt');
  fs.writeFileSync(path.join(cwd, 'beta.txt'), 'b\n');

  const info = common.getGitInfo(cwd);
  assert.equal(info.changes_count, 2);
  assert.deepEqual(info.changes, ['A  alpha.txt', '?? beta.txt']);

  const log = await runSessionSummary(summaryPlugin, cwd, cwd);
  assert.match(log, /## Changes\n- A  alpha\.txt\n- \?\? beta\.txt\n/);
});
