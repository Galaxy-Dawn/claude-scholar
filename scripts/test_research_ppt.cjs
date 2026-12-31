'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');
const { spawnSync } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { gzipSync } = require('node:zlib');
const pin = require('../skills/research-ppt/scripts/package-pin.json');
const cli = path.resolve(__dirname, '../skills/research-ppt/scripts/render.cjs');

function sandbox(t) {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'scholar ppt '));
  t.after(() => fs.rmSync(home, { recursive: true, force: true }));
  const env = { ...process.env, HOME: home, USERPROFILE: home, RESEARCH_PPT_ENGINE: '', RESEARCH_PPT_PACKAGE: '' };
  const run = (...args) => spawnSync(process.execPath, [cli, ...args], { cwd: home, env, encoding: 'utf8', timeout: 10000 });
  return { home, env, run };
}

test('Probing a clean home reports the pinned version without installing anything', t => {
  const { home, run } = sandbox(t);
  const result = run('--probe');
  assert.equal(result.status, 1);
  const info = JSON.parse(result.stdout);
  assert.equal(info.ready, false);
  assert.equal(info.version, pin.version);
  assert.match(pin.sha256, /^[a-f0-9]{64}$/);
  assert.deepEqual(fs.readdirSync(home), []);
});

test('Setup rejects missing, remote and modified archives before installation', t => {
  const { home, run } = sandbox(t);
  assert.match(run('--setup', '--offline').stderr, /Missing local/);
  assert.match(run('--setup', 'https://example.org/untrusted.tgz').stderr, /ABSOLUTE/);
  const file = path.join(home, 'engine.tgz');
  fs.writeFileSync(file, gzipSync('wrong package'));
  assert.match(run('--setup', file, '--offline').stderr, /integrity mismatch/);
  assert.equal(fs.existsSync(path.join(home, '.research-ppt')), false);
});

test('Setup retries a timeout but still rejects a modified download', async t => {
  const { home } = sandbox(t);
  const setup = require('../skills/research-ppt/scripts/setup.cjs');
  const { Readable } = require('node:stream');
  const { EventEmitter } = require('node:events');
  const saved = process.env.RESEARCH_PPT_PACKAGE;
  delete process.env.RESEARCH_PPT_PACKAGE;
  t.after(() => { if (saved !== undefined) process.env.RESEARCH_PPT_PACKAGE = saved; });
  const get = t.mock.method(require('node:https'), 'get', (url, options, receive) => {
    assert.equal(url.origin, 'https://github.com');
    const request = new EventEmitter();
    queueMicrotask(() => {
      if (get.mock.callCount() === 1) request.emit('error', Object.assign(Error(), { code: 'ETIMEDOUT' }));
      else receive(Object.assign(Readable.from([gzipSync('modified')]), { statusCode: 200 }));
    });
    return request;
  });
  const archive = path.join(home, 'absent.tgz'), portable = path.join(home, 'portable');
  await assert.rejects(setup([], { archive, portable, version: pin.version }), /integrity mismatch/);
  assert.equal(get.mock.callCount(), 2);
  assert.deepEqual(fs.readdirSync(home), []);
});

test('Only a matching local engine receives the original arguments and controls the exit status', t => {
  const { home, env, run } = sandbox(t);
  env.RESEARCH_PPT_ENGINE = 'relative';
  assert.match(run('--engine-dir').stderr, /absolute/);
  env.RESEARCH_PPT_ENGINE = home;
  const setVersion = version => fs.writeFileSync(path.join(home, 'package.json'),
    JSON.stringify({ name: 'research-ppt-local', version }));
  setVersion('0.0.0');
  assert.match(run('--engine-dir').stderr, /Expected/);
  setVersion(pin.version);
  assert.match(run('--engine-dir').stderr, /Incomplete/);
  fs.mkdirSync(path.join(home, 'scripts'));
  fs.writeFileSync(path.join(home, 'scripts/render.cjs'),
    'exports.main = args => { console.log(JSON.stringify(args)); process.exitCode = 7; };');
  assert.equal(run('--engine-dir').stdout.trim(), home);
  const args = ['组会 & results.md', 'paper talk.pptx', '--slides', '5'];
  const result = run(...args);
  assert.equal(result.status, 7);
  assert.deepEqual(JSON.parse(result.stdout), args);
});
