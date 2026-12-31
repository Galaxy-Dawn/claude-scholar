#!/usr/bin/env node
/**
 * PreToolUse Hook: Security guard layer (cross-platform version)
 *
 * Event: PreToolUse
 * Two-tier security: Block (exit 2) | Confirm (exit 0 + ask user)
 */

const fs = require('fs');
const path = require('path');
const os = require('os');
const common = require('./hook-common');

// Read stdin input
let input = {};
try {
  const stdinData = require('fs').readFileSync(0, 'utf8');
  if (stdinData.trim()) {
    input = JSON.parse(stdinData);
  }
} catch {
  // Use default empty object
}

const toolName = input.tool_name || '';
const cwd = input.cwd || process.cwd();

let decision = 'allow';
let reason = '';
let confirmLabel = '';

function isPathInside(basePath, targetPath) {
  const relative = path.relative(basePath, targetPath);
  return relative === '' || (!relative.startsWith('..') && !path.isAbsolute(relative));
}

// Canonicalize a path before containment checks: expands Windows 8.3 short names
// (C:\Users\JOHNDO~1 -> C:\Users\John Doe) and resolves symlinks/junctions, so a
// link inside home that points elsewhere is judged by where it really leads.
// A path that doesn't exist yet (Write creating a file) is canonicalized through
// its nearest existing ancestor.
function canonicalPath(p) {
  let current = path.resolve(p);
  const rest = [];
  for (;;) {
    try {
      return path.join(fs.realpathSync.native(current), ...rest);
    } catch {
      const parent = path.dirname(current);
      if (parent === current) {
        return path.resolve(p);
      }
      rest.unshift(path.basename(current));
      current = parent;
    }
  }
}

const RM_BLOCK_FORCE_TARGETS = [
  /^\/$/,
  /^\/home\/[^\/\s]*\/?$/,
  /^\/Users\/[^\/\s]*\/?$/,
];
const RM_BLOCK_RECURSIVE_TARGETS = [
  /^\/(etc|usr|bin|sbin)(\/|$)/,
];

function inspectRmInvocations(command) {
  const invocations = [];
  const source = command.replace(/\\\r?\n/g, ' ');
  // Skip names that only end in rm (xterm, my-rm), but keep \rm, /bin/rm and $(rm.
  const rmPattern = /(?<![\w.-])rm\s+/g;
  let match;

  while ((match = rmPattern.exec(source)) !== null) {
    const segment = source.slice(match.index + match[0].length).split(/[;|)\r\n`]|(?<!>)&/, 1)[0];
    const tokens = segment.trim().split(/\s+/);
    let recursive = false;
    let force = false;
    let afterDoubleDash = false;
    const targets = [];

    for (let i = 0; i < tokens.length; i++) {
      const token = tokens[i];
      if (!token) continue;
      if (token.startsWith('#')) break;
      if (/^\d*(>>?|<)$/.test(token)) {
        i++;
        continue;
      }
      if (!afterDoubleDash && token === '--') {
        afterDoubleDash = true;
        continue;
      }
      if (!afterDoubleDash && token.startsWith('--')) {
        if (token === '--recursive') recursive = true;
        else if (token === '--force') force = true;
        continue;
      }
      if (!afterDoubleDash && token.startsWith('-') && token.length > 1) {
        if (/[rR]/.test(token)) recursive = true;
        if (token.includes('f')) force = true;
        continue;
      }
      targets.push(token);
    }

    invocations.push({ recursive, force, targets });
  }

  return invocations;
}

function isCatastrophicRm(command) {
  for (const { recursive, force, targets } of inspectRmInvocations(command)) {
    for (const target of targets) {
      if (recursive && force && RM_BLOCK_FORCE_TARGETS.some((p) => p.test(target))) {
        return true;
      }
      if (recursive && RM_BLOCK_RECURSIVE_TARGETS.some((p) => p.test(target))) {
        return true;
      }
    }
  }
  return false;
}

function isRiskyRm(command) {
  return inspectRmInvocations(command).some(({ recursive, force }) => recursive || force);
}

// === Bash command security check ===
if (toolName === 'Bash') {
  const command = input.tool_input?.command || '';

  // Tier 1: Block — catastrophic, no recovery
  const blockPatterns = [
    /rm\s+--no-preserve-root/,                    // rm --no-preserve-root
    /dd\s+if=\/dev\/(zero|random)/,               // dd from /dev/zero or /dev/random
    />\s*\/dev\/(sd|nvme|vda)/,                   // Write to block devices
    /mkfs\./,                                      // Format filesystem
  ];

  if (isCatastrophicRm(command)) {
    decision = 'deny';
    reason = 'Catastrophic command detected';
  }

  if (decision === 'allow') {
    for (const pattern of blockPatterns) {
      if (pattern.test(command)) {
        decision = 'deny';
        reason = 'Catastrophic command detected';
        break;
      }
    }
  }

  // Tier 2: Confirm — dangerous but sometimes legitimate
  if (decision === 'allow') {
    const confirmPatterns = [
      { pattern: /\bgit\s+push\b[^\n;&|]*\s['"]?(?:-[a-zA-Z]*f[a-zA-Z]*|--force(?:-with-lease|-if-includes)?)(?=[\s'"=;&|)]|$)/, label: 'git push --force (overwrites remote history)' },
      { pattern: /git\s+reset\s+--hard/, label: 'git reset --hard (discards all uncommitted changes)' },
      { pattern: /git\s+clean\s+-[a-z]*f/, label: 'git clean -f (permanently deletes untracked files)' },
      { pattern: /git\s+(checkout|restore)\s+\./, label: 'git checkout/restore . (discards all working tree changes)' },
      { test: isRiskyRm, label: 'rm -rf (recursive/force delete)' },
      { pattern: /chmod\s+(-R\s+)?777/, label: 'chmod 777 (world-writable permissions)' },
      { pattern: /npm\s+publish/, label: 'npm publish (publishes package to registry)' },
      { pattern: /pip\s+upload|twine\s+upload/, label: 'pip/twine upload (publishes package to PyPI)' },
      { pattern: /docker\s+system\s+prune/, label: 'docker system prune (removes all unused resources)' },
      { pattern: /DROP\s+(DATABASE|TABLE)/i, label: 'SQL DROP (destroys database/table)' },
      { pattern: /DELETE\s+FROM\s+(?!.*WHERE)/i, label: 'DELETE without WHERE (deletes all rows)' },
      { pattern: /UPDATE\s+\S+\s+SET\s+(?!.*WHERE)/i, label: 'UPDATE without WHERE (updates all rows)' },
      { pattern: /TRUNCATE\s+TABLE/i, label: 'SQL TRUNCATE (empties entire table)' },
    ];

    for (const entry of confirmPatterns) {
      if (entry.test ? entry.test(command) : entry.pattern.test(command)) {
        confirmLabel = entry.label;
        break;
      }
    }
  }

// === File write security check ===
} else if (toolName === 'Write' || toolName === 'Edit') {
  const filePath = input.tool_input?.file_path || '';
  const homeDir = canonicalPath(os.homedir());
  const repoRoot = canonicalPath(common.getRepoRoot(cwd));
  const resolved = canonicalPath(path.resolve(cwd, filePath));

  // Tier 1: Block — system paths
  const sensitivePaths = [
    '/etc/', '/usr/bin/', '/usr/sbin/',
    '/bin/', '/sbin/', '/System/',
    '/dev/', '/proc/', '/sys/'
  ];

  for (const sp of sensitivePaths) {
    if (filePath.startsWith(sp)) {
      decision = 'deny';
      reason = `Writing to system path denied: ${sp}`;
      break;
    }
  }

  // Block — outside repo and home
  if (decision === 'allow') {
    const insideRepo = isPathInside(repoRoot, resolved);
    const insideHome = isPathInside(homeDir, resolved);

    if (!insideRepo && !insideHome) {
      decision = 'deny';
      reason = 'Path traversal attack detected: resolved path is outside the repository and home directory';
    } else if (!insideRepo && insideHome) {
      const relativeHomePath = path.relative(homeDir, resolved) || path.basename(resolved);
      confirmLabel = `home directory path outside repo (~/${relativeHomePath})`;
    }
  }

  // Tier 2: Confirm — sensitive files
  if (decision === 'allow') {
    const fileName = path.basename(filePath);

    if (fileName.startsWith('.env')) {
      confirmLabel = `.env file (${fileName})`;
    }

    if (!confirmLabel) {
      const sensitiveFiles = ['credentials.json', 'key.pem', 'key.json', 'id_rsa'];
      for (const sf of sensitiveFiles) {
        if (fileName === sf) {
          confirmLabel = `sensitive file (${sf})`;
          break;
        }
      }
    }

    if (!confirmLabel) {
      const sensitivePathPatterns = ['.aws/credentials', '.npmrc'];
      for (const sp of sensitivePathPatterns) {
        if (filePath.includes(sp)) {
          confirmLabel = `sensitive path (${sp})`;
          break;
        }
      }
    }
  }
}

// === Build output ===
if (decision === 'deny') {
  const errorOutput = {
    hookSpecificOutput: { permissionDecision: 'deny' },
    systemMessage: `🛑 Blocked: ${reason}\n\nTo perform this operation, run it manually in the terminal.`
  };
  console.error(JSON.stringify(errorOutput));
  process.exit(2);
} else {
  const result = { continue: true };

  if (confirmLabel) {
    result.hookSpecificOutput = {
      hookEventName: 'PreToolUse',
      permissionDecision: 'ask',
      permissionDecisionReason: 'Confirm required: ' + confirmLabel
    };
  }

  console.log(JSON.stringify(result));
  process.exit(0);
}
