'use strict';

const assert = require('node:assert/strict');
const { execFileSync } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const test = require('node:test');

const hook = path.join(__dirname, '..', 'hooks', 'skill-forced-eval.js');
const chart = 'publication-chart-skill';

function fixture(t, skills) {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'scholar prompt '));
  t.after(() => fs.rmSync(home, { recursive: true, force: true }));
  for (const skill of skills) {
    fs.mkdirSync(path.join(home, '.claude', 'skills', skill), { recursive: true });
  }

  function run(fields) {
    return execFileSync(process.execPath, [hook], {
      cwd: home,
      env: { ...process.env, HOME: home, USERPROFILE: home },
      input: JSON.stringify({ cwd: home, hook_event_name: 'UserPromptSubmit', ...fields }),
      encoding: 'utf8',
      timeout: 10000,
    });
  }

  // An available skill can be listed without being recommended.
  function matches(fields) {
    const line = run(fields).match(/^\*\*Pre-matched skills .*?\*\*: (.+)$/m);
    return line ? line[1].split(', ') : [];
  }
  return { home, run, matches };
}

test('prompt takes precedence, including an empty prompt, with a legacy fallback', (t) => {
  const { matches } = fixture(t, ['git-workflow', 'bug-detective']);
  assert.deepEqual(matches({ prompt: '提交代码', user_prompt: 'debug' }), ['git-workflow']);
  assert.deepEqual(matches({ prompt: '', user_prompt: 'debug' }), []);
  assert.deepEqual(matches({ user_prompt: 'debug' }), ['bug-detective']);
  assert.deepEqual(matches({ prompt: {}, user_prompt: null }), []);
});

test('slash commands bypass evaluation while a file path still gets scanned', (t) => {
  const { run, matches } = fixture(t, ['git-workflow']);
  assert.deepEqual(JSON.parse(run({ prompt: '/commit' })), { continue: true });
  assert.deepEqual(JSON.parse(run({ prompt: '/review ./plots/heatmap.csv' })), { continue: true });
  assert.deepEqual(matches({ prompt: '/project/src/file.js needs a git commit' }), ['git-workflow']);
});

test('English and Chinese requests for scientific figures get a chart hint', (t) => {
  const { matches } = fixture(t, [chart]);
  for (const prompt of [
    'Compare these four groups with a violin plot, showing each observation.',
    '请把四组测量值画成小提琴图，并叠加每个观测值。',
    'Turn this correlation matrix into a labelled heatmap.',
    '帮我把这张相关系数矩阵做成带刻度的热图。',
    'I need a scatter plot for a paper, with the outliers labelled.',
    '用这份数据做一张适合论文的散点图，标出异常值。',
    'Show how the proportions by source change each quarter in a stacked bar chart.',
    '把各季度不同来源的占比画成堆叠柱状图。',
    'Plot these estimates and their confidence intervals as a forest plot.',
    '这份实验结果能整理成一张带置信区间的森林图吗？',
    'Arrange the three plots as one multipanel figure with a shared legend and caption.',
    '把这三张图排成一页，统一颜色，给一段英文图注。',
    'Review this publication-quality figure and its companion table.',
    '请帮我优化这张论文插图。',
    '不要画热图，请分别画两张散点图。',
    'Use a forest plot without a table.',
    'Create a figure for my paper showing performance over time.',
    '帮我把这份结果做成论文三线表。',
  ]) {
    assert.deepEqual(matches({ prompt }), [chart], prompt);
  }
});

test('unrelated requests and explicit opt-outs do not force a chart', (t) => {
  const { matches } = fixture(t, [chart, 'git-workflow']);
  for (const prompt of [
    'Calculate the mean, no plots.', '只算均值，不用作图。',
    'Do not draw a heatmap, just return the matrix.', '不要画散点图，只给出相关系数。',
    'No boxplots please.', 'Do not draw a scatterplot.', '不画热图，只给相关系数。',
    'What is a heatmap?', '什么是小提琴图？', '把这两张图片拼成一张头像。',
    '把这两张图拼成一张头像。', '请将三张图组合成一张手机壁纸。',
    'What does this figure of speech mean?', '总结这篇论文的研究方法。',
    'Review my git commit', 'Write a plot summary for this novel.',
  ]) {
    assert.ok(!matches({ prompt }).includes(chart), prompt);
  }
});

test('project skills and symlinked skills remain eligible for hints', (t) => {
  const { home, matches } = fixture(t, []);
  const project = path.join(home, 'project');
  const projectSkill = path.join(project, '.claude', 'skills', 'git-workflow');
  fs.mkdirSync(projectSkill, { recursive: true });
  fs.writeFileSync(path.join(projectSkill, 'SKILL.md'), '# Git');
  assert.deepEqual(matches({ cwd: project, user_prompt: 'git commit' }), ['git-workflow']);

  const local = path.join(home, '.claude', 'skills');
  fs.mkdirSync(local, { recursive: true });
  fs.symlinkSync(projectSkill, path.join(local, 'git-workflow'), 'junction');
  assert.deepEqual(matches({ prompt: 'git commit' }), ['git-workflow']);
});

test('error bars on the main figure do not require debugging or Git', (t) => {
  const { matches } = fixture(t, [chart, 'bug-detective', 'git-workflow']);
  assert.deepEqual(matches({ prompt: 'Add error bars to the main figure of my paper.' }), [chart]);
});

test('use a discovered skill name, preferring a local copy over the plugin', (t) => {
  const { home, matches } = fixture(t, []);
  const request = { prompt: 'Draw a scatter plot.' };
  assert.deepEqual(matches(request), []);
  fs.mkdirSync(path.join(home, '.claude', 'plugins', 'cache', 'market', 'claude-scholar',
    '1.0.0', 'skills', chart), { recursive: true });
  assert.deepEqual(matches(request), ['claude-scholar:' + chart]);
  fs.mkdirSync(path.join(home, '.claude', 'skills', chart), { recursive: true });
  assert.deepEqual(matches(request), [chart]);
});
