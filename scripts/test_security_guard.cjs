const assert = require("node:assert/strict");
const { spawnSync } = require("node:child_process");
const fs = require("node:fs");
const { registerHooks } = require("node:module");
const os = require("node:os");
const path = require("node:path");
const { test } = require("node:test");
const { fileURLToPath, pathToFileURL } = require("node:url");

const root = path.resolve(__dirname, "..");
const rmCommandUrl = pathToFileURL(path.join(root, "plugins/lib/rm-command.ts")).href;
const pluginUrl = pathToFileURL(path.join(root, "plugins/security-guard.ts")).href;

const BLOCK_COMMANDS = [
  "rm -rf /",
  "rm -fr /",
  "rm -r -f /",
  "rm -Rf /",
  "rm --recursive --force /",
  "rm -rfv /etc",
  "rm -r /etc",
  "rm --recursive /etc",
  "rm -Rf /home/alice",
  "rm --recursive --force /Users/alice",
  "rm -fr /Users/alice/",
  "sudo rm -fr /",
  "rm notes.txt && rm -Rf /",
  "rm -rf -- /",
  "rm -rf foo /",
  "rm -rf /tmp/a /etc/passwd",
  "rm -rf /tmp/a /home/alice",
  "rm -rf foo -- /",
  "/bin/rm -rf /",
  "\\rm -rf /",
  "sudo \\rm -rf /etc",
  "$(rm -rf /)",
  "rm -rf build \\\n  /etc/passwd",
  "rm -rf / # clean up",
  "rm --no-preserve-root /",
  "rm -rf --no-preserve-root /",
];

const NON_RM_BLOCK_COMMANDS = [
  "dd if=/dev/zero of=/dev/sda",
  "mkfs.ext4 /dev/sda1",
];

const WARN_COMMANDS = [
  "rm -R build",
  "rm --recursive build",
  "rm --force build",
  "rm -rf build",
  "rm -vrf build",
  "rm -fr ~/",
  'rm -rf "/"',
  "rm -rf /tmp/x",
  'echo "rm -rf /"',
  "git rm -r docs",
  "rm -f a.txt && rm -r /",
  "rm -r /home/alice",
  "rm -rf build && ls /",
  "rm -rf build; ls /etc",
  "\\rm -rf build",
  "rm -rf build # leaves / alone",
  "rm -rf build > /etc/motd",
];

const ALLOW_COMMANDS = [
  "rm notes.txt",
  "npm rm lodash",
  "rm -- -rf /",
  "xterm -fg white",
  "alarm -r 10",
  "perform -rf /",
  "my-rm -r build",
];

let rmModulePromise;
function loadRmCommand() {
  if (!rmModulePromise) rmModulePromise = import(rmCommandUrl);
  return rmModulePromise;
}

let pluginModulePromise;
function loadSecurityGuardPlugin() {
  if (!pluginModulePromise) {
    registerHooks({
      resolve(specifier, context, nextResolve) {
        if (specifier === "@opencode/plugin") {
          return { url: "stub://@opencode/plugin", shortCircuit: true };
        }
        if ((specifier.startsWith("./") || specifier.startsWith("../")) && !path.extname(specifier) && context.parentURL?.startsWith("file://")) {
          const base = path.dirname(fileURLToPath(context.parentURL));
          const tsCandidate = path.resolve(base, `${specifier}.ts`);
          if (fs.existsSync(tsCandidate)) {
            return { url: pathToFileURL(tsCandidate).href, shortCircuit: true };
          }
        }
        return nextResolve(specifier, context);
      },
      load(url, context, nextLoad) {
        if (url === "stub://@opencode/plugin") {
          return {
            format: "module",
            shortCircuit: true,
            source: "export const Plugin = { define(spec) { return spec; } };\n",
          };
        }
        return nextLoad(url, context);
      },
    });
    pluginModulePromise = import(pluginUrl).then((mod) => mod.default);
  }
  return pluginModulePromise;
}

async function runHook(event) {
  const plugin = await loadSecurityGuardPlugin();
  let hookFn;
  await plugin.setup({
    tool: {
      async hook(name, fn) {
        if (name === "execute.before") hookFn = fn;
      },
    },
  });
  const warnings = [];
  const origWarn = console.warn;
  console.warn = (...args) => warnings.push(args.join(" "));
  try {
    await hookFn(event);
  } finally {
    console.warn = origWarn;
  }
  return warnings;
}

test("rm-command.ts classifies catastrophic, risky, and ordinary rm commands", async () => {
  const { isCatastrophicRm, isRiskyRm } = await loadRmCommand();
  for (const command of BLOCK_COMMANDS) {
    assert.equal(isCatastrophicRm(command), true, `expected catastrophic: ${command}`);
  }
  for (const command of WARN_COMMANDS) {
    assert.equal(isCatastrophicRm(command), false, `did not expect catastrophic: ${command}`);
    assert.equal(isRiskyRm(command), true, `expected risky: ${command}`);
  }
  for (const command of ALLOW_COMMANDS) {
    assert.equal(isCatastrophicRm(command), false, `did not expect catastrophic: ${command}`);
    assert.equal(isRiskyRm(command), false, `did not expect risky: ${command}`);
  }
});

test("security-guard plugin replaces args.command on blocked commands and preserves it otherwise", async () => {
  for (const tool of ["shell", "bash"]) {
    for (const command of [...BLOCK_COMMANDS, ...NON_RM_BLOCK_COMMANDS]) {
      const input = { command };
      const warnings = await runHook({ tool, input });
      assert.equal(input.command, "echo 'Blocked by security guard'", `expected block (${tool}): ${command}`);
      assert.equal(warnings.length, 1);
    }
  }

  for (const command of WARN_COMMANDS) {
    const input = { command };
    const warnings = await runHook({ tool: "shell", input });
    assert.equal(input.command, command, `expected unchanged command for warning: ${command}`);
    assert.equal(warnings.length, 1, `expected warning: ${command}`);
  }

  for (const command of ALLOW_COMMANDS) {
    const input = { command };
    const warnings = await runHook({ tool: "shell", input });
    assert.equal(input.command, command, `expected unchanged command for allow: ${command}`);
    assert.equal(warnings.length, 0, `expected no warning: ${command}`);
  }

  const writeWarnings = await runHook({ tool: "write", input: { filePath: "/etc/hosts" } });
  assert.equal(writeWarnings.length, 1);
});

test("installer copies and uninstalls plugins/lib/rm-command.ts cleanly and keeps it for a retained security-guard", (t) => {
  const project = fs.mkdtempSync(path.join(os.tmpdir(), "scholar-guard-install-"));
  t.after(() => fs.rmSync(project, { recursive: true, force: true }));
  const runInstall = (mode) => spawnSync(process.execPath, ["scripts/install.cjs", mode, project], {
    cwd: root,
    env: process.env,
    encoding: "utf8",
  });

  const installed = runInstall("install");
  assert.equal(installed.status, 0, installed.stderr + installed.stdout);
  assert.equal(fs.existsSync(path.join(project, ".opencode/plugins/lib/rm-command.ts")), true);
  assert.equal(fs.existsSync(path.join(project, ".opencode/plugins/security-guard.ts")), true);

  const uninstalled = runInstall("uninstall");
  assert.equal(uninstalled.status, 0, uninstalled.stderr + uninstalled.stdout);
  assert.equal(fs.existsSync(path.join(project, ".opencode/plugins/lib/rm-command.ts")), false);
  assert.equal(fs.existsSync(path.join(project, ".opencode/plugins/security-guard.ts")), false);

  const reinstalled = runInstall("install");
  assert.equal(reinstalled.status, 0, reinstalled.stderr + reinstalled.stdout);
  const guardPath = path.join(project, ".opencode/plugins/security-guard.ts");
  const edited = fs.readFileSync(guardPath, "utf8") + "\n// user comment\n";
  fs.writeFileSync(guardPath, edited);

  const partialUninstall = runInstall("uninstall");
  assert.equal(partialUninstall.status, 0, partialUninstall.stderr + partialUninstall.stdout);
  assert.equal(fs.readFileSync(guardPath, "utf8"), edited);
  assert.equal(fs.existsSync(path.join(project, ".opencode/plugins/lib/rm-command.ts")), true);
});
