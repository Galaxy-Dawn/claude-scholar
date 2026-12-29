#!/usr/bin/env node
/**
 * UserPromptSubmit Hook: Forced skill activation flow (cross-platform version)
 *
 * Event: UserPromptSubmit
 * Function: Force AI to evaluate available skills and begin implementation after activation
 */

const path = require('path');
const fs = require('fs');
const os = require('os');
const common = require('./hook-common');

// Read stdin input
let input = {};
try {
  const stdinData = require('fs').readFileSync(0, 'utf8');
  if (stdinData.trim()) {
    input = JSON.parse(stdinData) || {};
  }
} catch {
  // Use default empty object
}

// UserPromptSubmit sends prompt. Keep compatibility with older callers.
const userPrompt = typeof input.prompt === 'string' ? input.prompt
  : typeof input.user_prompt === 'string' ? input.user_prompt : '';
// Git reports the physical repository path. Use the same spelling for a
// linked checkout or a Windows short path before comparing directories.
function physicalPath(dir) {
  try {
    return fs.realpathSync.native(dir);
  } catch {
    return path.resolve(dir);
  }
}
const cwd = physicalPath(input.cwd || process.cwd());

// Only inspect the first token: /review ./file is a command, /dir/file is a path.
if (/^\/[^/\s]+(?:\s|$)/.test(userPrompt)) {
  console.log(JSON.stringify({ continue: true }));
  process.exit(0);
}

const homeDir = os.homedir();

function directories(dir) {
  try {
    return fs.readdirSync(dir, { withFileTypes: true })
      .filter(entry => entry.isDirectory() || entry.isSymbolicLink())
      .map(entry => entry.name);
  } catch {
    // A missing, unreadable or non-directory source must not hide other installs.
    return [];
  }
}

function canSuggest(dir) {
  const file = path.join(dir, 'SKILL.md');
  try {
    if (!fs.statSync(file).isFile()) return false;
    const content = fs.readFileSync(file, 'utf8').trim();
    const header = content.match(/^---[ \t]*\r?\n([\s\S]*?)\r?\n---(?:\s|$)/);
    return !!content && !(header && /^disable-model-invocation:[ \t]*true[ \t]*(?:#.*)?$/im.test(header[1]));
  } catch {
    return false;
  }
}

function collectSkills(repoRoot) {
  const skills = new Set();
  function collect(dir, prefix = '') {
    for (const name of directories(dir)) {
      if (canSuggest(path.join(dir, name))) skills.add(prefix + name);
    }
  }

  // Walk only the path from the repository root to the current package.
  const bases = new Set([homeDir, cwd, repoRoot]);
  const relative = path.relative(repoRoot, cwd);
  const segments = relative.split(path.sep);
  if (relative && !path.isAbsolute(relative) && segments[0] !== '..') {
    let dir = repoRoot;
    for (const segment of segments) {
      dir = path.join(dir, segment);
      bases.add(dir);
    }
  }
  for (const base of bases) collect(path.join(base, '.claude', 'skills'));

  const cache = path.join(homeDir, '.claude', 'plugins', 'cache');
  for (const market of directories(cache)) {
    const marketplace = path.join(cache, market);
    for (const plugin of directories(marketplace)) {
      if (plugin.startsWith('.')) continue;
      const dir = path.join(marketplace, plugin);
      const version = directories(dir).sort().pop();
      if (version) collect(path.join(dir, version, 'skills'), plugin + ':');
    }
  }
  return [...skills].sort();
}

// Categorize skills into groups
function categorizeSkills(skills) {
  const categories = {
    'Research & Writing': /research|paper|writing|citation|review-response|rebuttal|post-acceptance|doc-coauthoring|latex|daily-paper|ml-paper|results-analysis|results-report|publication-chart|brainstorm/,
    'Development': /coding|git|code-review|bug|architecture|verification|tdd|uv-package|webapp-testing|kaggle|driven-development|development-branch|planning|dispatching|executing|using-superpowers/,
    'Plugin Dev': /skill-|command-|hook-|mcp-|agent-identifier|plugin-structure/,
    'Design & UI': /frontend|ui-ux|web-design|canvas|brand|theme|algorithmic-art|slack-gif|figma/,
    'Documents': /docx|xlsx|pptx|pdf|internal-comms|web-artifacts/,
  };

  const grouped = {};
  for (const cat of Object.keys(categories)) {
    grouped[cat] = [];
  }
  grouped['Other'] = [];

  for (const skill of skills) {
    let matched = false;
    for (const [cat, regex] of Object.entries(categories)) {
      if (regex.test(skill)) {
        grouped[cat].push(skill);
        matched = true;
        break;
      }
    }
    if (!matched) {
      grouped['Other'].push(skill);
    }
  }

  return grouped;
}

function wantsPublicationChart(prompt) {
  const subjects = [
    /\b(heat[ -]?maps?|histograms?|(?:violin|scatter|box|forest|volcano|dot|line|bar|bubble)[ -]?(?:plots?|charts?))\b/i,
    /\b(?:(?:publication|paper)(?:[ -](?:quality|ready))?|scientific|multi[ -]?panel) (?:figures?|charts?|plots?|tables?)\b/i,
    /\b(?:figures?|charts?|plots?|tables?) (?:for|of) (?:my |a |the |our )?(?:paper|manuscript|publication)\b/i,
    /热力?图|(?:小提琴|散点|箱线|森林|火山|折线|柱状|气泡|多面板|直方)图|三线表/,
    /(?:论文|科研|科学|出版级)(?:插图|配图|图表|绘图|作图|用的图|图)/,
  ];
  if (/图注|图例|子图|论文|多面板/.test(prompt)) subjects.push(/张图(?:排成|拼成|组合)/);
  // A new drawing instruction starts a fresh request. A plain "and" can
  // still join two names under the same "skip" or "not needed".
  const boundary = /[,;.!?，；。！？\n]|而是|改为|改画|改用|换成|但(?:是)?|\bbut\b|\b(?:and|then)\s+(?=(?:please\s+)?(?:draw|plot|create|make|show|use|render|generate)\b)/i;
  const before = /\b(?:no|without|do not|don['’]t|skip|avoid|instead of|what is|what are)\b|不要|不需要|不用|无需|不必|不画|(?<!分)别画|什么是/i;
  const after = /^(?:\s+(?:is|are)\s+(?:not\s+(?:needed|required|necessary)|unnecessary)\b|\s*都?(?:不用|不需要|无需|不必|不要|不画))/i;
  const chart = new RegExp(subjects.map(pattern => pattern.source).join('|'), 'gi');
  return prompt.split(boundary).some(part => {
    let requested = false;
    for (const match of part.matchAll(chart)) {
      if (after.test(part.slice(match.index + match[0].length))) return false;
      if (!requested && before.test(part.slice(0, match.index))) return false;
      requested = true;
    }
    return requested;
  });
}

// Keyword-to-skill mapping for pre-matching
// Note: \b doesn't work with CJK characters, so we use separate patterns
// English keywords use \b for precision; Chinese keywords match without \b
const KEYWORD_SKILL_MAP = [
  { keywords: /\b(git|github|commit|push|pull|merge|rebase|branch|tag|stash|cherry.?pick|develop|master|main(?! (?:figure|plot|chart|table)))\b|分支|合并|推送|提交代码|上传.*分支|主分支/i, skills: ['git-workflow'] },
  { keywords: /\b(debug|bug|error(?![ -]bars?\b)|broken|failing|traceback|exception)\b|排查|调试|报错|出错|不工作/i, skills: ['bug-detective'] },
  { keywords: /\b(tdd|test.?driven)\b|写测试|测试驱动/i, skills: ['superpowers:test-driven-development'] },
  { keywords: /\b(code.?review|review code)\b|审查代码|代码审查/i, skills: ['code-review-excellence'] },
  { keywords: /\b(paper|manuscript|draft)\b|论文|写作|投稿/i, skills: ['ml-paper-writing'] },
  { keywords: /\b(research|idea|brainstorm)\b|研究|构思|文献/i, skills: ['research-ideation'] },
  { keywords: /\b(rebuttal|reviewer|response to reviewer)\b|审稿|回复审稿/i, skills: ['review-response'] },
  { keywords: /\b(frontend|landing.?page|dashboard)\b|前端|界面|网页设计/i, skills: ['frontend-design'] },
  { keywords: /\b(create|write|develop|improve).*skill|skill.*(开发|创建|写|改进)|开发.*skill|写.*skill|改进.*skill/i, skills: ['skill-development'] },
  { keywords: /\b(create|write|develop).*hook|hook.*(开发|创建|写)|开发.*hook|写.*hook/i, skills: ['hook-development'] },
  { keywords: /\b(create|write|develop).*command|slash.*command|command.*(开发|创建|写)|开发.*command|写.*命令/i, skills: ['command-development'] },
  { keywords: /\b(create|write|develop).*agent|agent.*(开发|创建|写)|开发.*agent|写.*agent/i, skills: ['agent-identifier'] },
  { keywords: /\b(mcp)\b|mcp.*server|mcp.*集成/i, skills: ['mcp-integration'] },
  { keywords: /\b(architecture|factory|registry)\b|架构|设计模式/i, skills: ['architecture-design'] },
  { keywords: /\b(uv|pip|package.*manager|venv)\b|包管理|虚拟环境/i, skills: ['uv-package-manager'] },
  { keywords: /\b(kaggle|competition)\b|竞赛/i, skills: ['kaggle-learner'] },
  { keywords: /\b(citation|reference.*check)\b|引用|引文|参考文献/i, skills: ['citation-verification'] },
  { keywords: /\b(latex.*template|overleaf)\b|模板整理/i, skills: ['latex-conference-template-organizer'] },
  { keywords: /\b(ablation)\b|实验结果|results.*analysis|统计检验|消融实验|科学绘图|实验统计/i, skills: ['results-analysis'] },
  { keywords: /\b(experiment.?report|results.?report|retrospective|wrap.?up)\b|实验报告|实验总结|实验复盘|结果总结/i, skills: ['results-report'] },
  { keywords: /\b(poster|presentation|promote)\b|海报|演讲|推广/i, skills: ['post-acceptance'] },
  { keywords: /\b(verify|verification)\b|验证/i, skills: ['verification-loop'] },
  { keywords: /\b(self.?review)\b|自审|论文检查/i, skills: ['paper-self-review'] },
  { keywords: /\b(anti.?ai|humanize)\b|去.*ai.*痕迹|AI写作/i, skills: ['writing-anti-ai'] },
  { keywords: /\b(implement|write code|add feature|modify|refactor)\b|写代码|改代码|实现|添加功能|修改|重构/i, skills: ['daily-coding'] },
];

// Pre-match user prompt against keyword map
function suggestSkills(prompt) {
  const suggested = new Set();
  for (const { keywords, skills } of KEYWORD_SKILL_MAP) {
    if (keywords.test(prompt)) {
      for (const s of skills) suggested.add(s);
    }
  }
  if (wantsPublicationChart(prompt)) suggested.add('publication-chart-skill');
  return [...suggested];
}

// Generate skill list
const binding = common.getProjectMemoryBinding(cwd);
const SKILL_LIST = collectSkills(physicalPath(binding.repoRoot));
const SKILL_GROUPS = categorizeSkills(SKILL_LIST);
const suggestedSkills = suggestSkills(userPrompt);
const isResearchPrompt = common.promptLooksResearchRelated(userPrompt);

if (binding.bound && isResearchPrompt) {
  suggestedSkills.push('obsidian-project-kb-core');
  if (/\b(zotero|collection|doi|arxiv|citation)\b|zotero|文献|参考文献|collection/i.test(userPrompt)) {
    suggestedSkills.push('zotero-obsidian-bridge');
  }
  if (/\b(paper|papers|literature|review|claim|method|evidence)\b|论文|综述|paper/i.test(userPrompt)) {
    suggestedSkills.push('obsidian-literature-workflow');
  }
}

// Mandatory hints must use the discovered name, even on selective or plugin installs.
const dedupedSuggestedSkills = [...new Set(suggestedSkills)]
  .map(name => SKILL_LIST.includes(name) ? name : 'claude-scholar:' + name)
  .filter(name => SKILL_LIST.includes(name));

// Format grouped skills (skip empty groups)
const groupedDisplay = Object.entries(SKILL_GROUPS)
  .filter(([, skills]) => skills.length > 0)
  .map(([cat, skills]) => `[${cat}] ${skills.join(', ')}`)
  .join('\n');

// Build suggested skills hint
const suggestedHint = dedupedSuggestedSkills.length > 0
  ? `\n**Pre-matched skills (MUST activate these)**: ${dedupedSuggestedSkills.join(', ')}\nThese skills matched keywords in the user's prompt. You MUST activate them via Skill tool.\n`
  : '';

const boundRepoHint = binding.bound && isResearchPrompt
  ? `\n**Bound Obsidian repo detected**: ${binding.projectId || 'unknown-project'}\nUse lightweight curator behavior by default: keep \`Daily/YYYY-MM-DD.md\` and \`.claude/project-memory/<project_id>.md\` in sync when this turn changes research state, and touch \`00-Hub.md\` only when top-level project status really changes. Prefer \`obsidian-project-kb-core\` by default, and add \`obsidian-source-ingestion\`, \`obsidian-literature-workflow\`, or \`obsidian-kb-artifacts\` only when the task clearly needs them.\n`
  : '';

// Generate output
const output = `## Instruction: Forced Skill Activation (Mandatory)

Silently scan the user's request against available skills. Do NOT list every skill with Yes/No.

Available skills:
${groupedDisplay}
${suggestedHint}${boundRepoHint}
**Action**:
- If any skill matches → Activate via Skill tool, then output: "Activating: [skill-name] — [reason]"
- If no skill matches → Output: "No skills needed"
- Begin implementation only after activation is complete.
- When multiple skills match, activate all of them.
`;

console.log(output);

process.exit(0);
