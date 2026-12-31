/**
 * Shell rm invocation inspection for the OpenCode security guard.
 */

export interface RmInvocation {
  recursive: boolean;
  force: boolean;
  noPreserveRoot: boolean;
  targets: string[];
}

const RM_BLOCK_FORCE_TARGETS = [
  /^\/$/,
  /^\/home\/[^\/\s]*\/?$/,
  /^\/Users\/[^\/\s]*\/?$/,
];

const RM_BLOCK_RECURSIVE_TARGETS = [
  /^\/(etc|usr|bin|sbin)(\/|$)/,
];

export function inspectRmInvocations(command: string): RmInvocation[] {
  const invocations: RmInvocation[] = [];
  const source = command.replace(/\\\r?\n/g, " ");
  // Skip names that only end in rm (xterm, my-rm), but keep \rm, /bin/rm and $(rm.
  const rmPattern = /(?<![\w.-])rm\s+/g;
  let match: RegExpExecArray | null;

  while ((match = rmPattern.exec(source)) !== null) {
    const segment = source.slice(match.index + match[0].length).split(/[;|)\r\n`]|(?<!>)&/, 1)[0];
    const tokens = segment.trim().split(/\s+/);
    let recursive = false;
    let force = false;
    let noPreserveRoot = false;
    let afterDoubleDash = false;
    const targets: string[] = [];

    for (let i = 0; i < tokens.length; i++) {
      const token = tokens[i];
      if (!token) continue;
      if (token.startsWith("#")) break;
      if (/^\d*(>>?|<)$/.test(token)) {
        i++;
        continue;
      }
      if (!afterDoubleDash && token === "--") {
        afterDoubleDash = true;
        continue;
      }
      if (!afterDoubleDash && token.startsWith("--")) {
        if (token === "--recursive") recursive = true;
        else if (token === "--force") force = true;
        else if (token === "--no-preserve-root") noPreserveRoot = true;
        continue;
      }
      if (!afterDoubleDash && token.startsWith("-") && token.length > 1) {
        if (/[rR]/.test(token)) recursive = true;
        if (token.includes("f")) force = true;
        continue;
      }
      targets.push(token);
    }

    invocations.push({ recursive, force, noPreserveRoot, targets });
  }

  return invocations;
}

export function isCatastrophicRm(command: string): boolean {
  for (const { recursive, force, noPreserveRoot, targets } of inspectRmInvocations(command)) {
    if (noPreserveRoot) return true;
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

export function isRiskyRm(command: string): boolean {
  return inspectRmInvocations(command).some(({ recursive, force }) => recursive || force);
}
