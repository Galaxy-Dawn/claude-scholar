"""Exercise hook schema validation and hook script linting scripts."""

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
VALIDATE_SCHEMA = REPO_ROOT / "skills/hook-development/scripts/validate-hook-schema.sh"
HOOK_LINTER = REPO_ROOT / "skills/hook-development/scripts/hook-linter.sh"
REPO_HOOKS_JSON = REPO_ROOT / "hooks/hooks.json"

HAS_BASH = shutil.which("bash") is not None
HAS_JQ = shutil.which("jq") is not None


@unittest.skipUnless(HAS_BASH and HAS_JQ, "bash and jq are required")
class HookValidatorsTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.tmp = Path(temporary.name)

    def run_validator(self, path, cwd=None):
        return subprocess.run(
            ["bash", str(VALIDATE_SCHEMA), str(path)],
            cwd=cwd,
            capture_output=True,
            encoding="utf-8",
            timeout=15,
        )

    def run_linter(self, *paths):
        return subprocess.run(
            ["bash", str(HOOK_LINTER), *(str(p) for p in paths)],
            capture_output=True,
            encoding="utf-8",
            timeout=15,
        )

    def write_json(self, name, payload):
        path = self.tmp / name
        if isinstance(payload, str):
            path.write_text(payload, encoding="utf-8")
        else:
            path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return path

    def write_script(self, name, content, executable=False):
        path = self.tmp / name
        path.write_text(content, encoding="utf-8")
        if executable:
            path.chmod(0o755)
        return path

    def test_repo_plugin_hooks_json_passes(self):
        result = self.run_validator("hooks/hooks.json", cwd=REPO_ROOT)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("All checks passed!", result.stdout)
        self.assertNotIn("Unknown event type", result.stdout)
        self.assertNotIn("jq: error", result.stderr)
        self.assertTrue(REPO_HOOKS_JSON.is_file())

    def test_plugin_wrapper_without_description_passes(self):
        config = self.write_json(
            "plugin-hooks.json",
            {
                "hooks": {
                    "PreToolUse": [
                        {
                            "matcher": "Bash",
                            "hooks": [
                                {
                                    "type": "command",
                                    "command": "${CLAUDE_PLUGIN_ROOT}/scripts/check.sh",
                                    "timeout": 10,
                                }
                            ],
                        }
                    ]
                }
            },
        )
        result = self.run_validator(config)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("All checks passed!", result.stdout)
        self.assertNotIn("Unknown event type", result.stdout)

    def test_settings_format_passes(self):
        config = self.write_json(
            "settings.json",
            {
                "PreToolUse": [
                    {
                        "matcher": "Write|Edit",
                        "hooks": [
                            {
                                "type": "command",
                                "command": "${CLAUDE_PLUGIN_ROOT}/scripts/check.sh",
                                "timeout": 30,
                            }
                        ],
                    }
                ],
                "Stop": [
                    {
                        "matcher": "*",
                        "hooks": [
                            {
                                "type": "prompt",
                                "prompt": "Verify all checks passed.",
                                "timeout": 30,
                            }
                        ],
                    }
                ],
            },
        )
        result = self.run_validator(config)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("All checks passed!", result.stdout)
        self.assertNotIn("Unknown event type", result.stdout)

    def test_documented_events_accepted_without_unknown_warning(self):
        config = self.write_json(
            "events.json",
            {
                "PermissionRequest": [
                    {
                        "matcher": "Bash",
                        "hooks": [
                            {
                                "type": "command",
                                "command": "${CLAUDE_PLUGIN_ROOT}/scripts/perm.sh",
                                "timeout": 10,
                            }
                        ],
                    }
                ],
                "PostToolUseFailure": [
                    {
                        "matcher": "*",
                        "hooks": [
                            {
                                "type": "command",
                                "command": "${CLAUDE_PLUGIN_ROOT}/scripts/fail.sh",
                                "timeout": 10,
                            }
                        ],
                    }
                ],
                "SubagentStart": [
                    {
                        "matcher": "*",
                        "hooks": [
                            {
                                "type": "command",
                                "command": "${CLAUDE_PLUGIN_ROOT}/scripts/subagent.sh",
                                "timeout": 10,
                            }
                        ],
                    }
                ],
            },
        )
        result = self.run_validator(config)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("Unknown event type", result.stdout)
        self.assertIn("All checks passed!", result.stdout)

    def test_multiple_problems_in_one_file_are_all_reported_and_counted(self):
        config = self.write_json(
            "multi-issues.json",
            {
                "PreToolUse": [
                    {
                        "matcher": "Bash",
                        "hooks": [
                            {
                                "type": "command",
                                "command": "/usr/local/bin/check.sh",
                                "timeout": 2,
                            },
                            {
                                "type": "command",
                            },
                            {
                                "type": "bogus",
                            },
                            {
                                "type": "command",
                                "command": "${CLAUDE_PLUGIN_ROOT}/scripts/ok.sh",
                                "timeout": "not-a-number",
                            },
                        ],
                    }
                ]
            },
        )
        result = self.run_validator(config)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("Hardcoded absolute path detected", result.stdout)
        self.assertIn("Timeout 2 seconds is very low", result.stdout)
        self.assertIn("PreToolUse[0].hooks[1]: Command hooks must have 'command' field", result.stdout)
        self.assertIn("PreToolUse[0].hooks[2]: Invalid type 'bogus'", result.stdout)
        self.assertIn("PreToolUse[0].hooks[3]: Timeout must be a number", result.stdout)
        self.assertIn("Validation failed with 3 error(s) and 2 warning(s)", result.stdout)

    def test_warnings_only_exits_zero_and_counts_all_warnings(self):
        config = self.write_json(
            "warnings-only.json",
            {
                "PreToolUse": [
                    {
                        "matcher": "Bash",
                        "hooks": [
                            {
                                "type": "command",
                                "command": "/usr/local/bin/check.sh",
                                "timeout": 2,
                            },
                            {
                                "type": "command",
                                "command": "${CLAUDE_PLUGIN_ROOT}/scripts/slow.sh",
                                "timeout": 900,
                            },
                        ],
                    }
                ]
            },
        )
        result = self.run_validator(config)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Hardcoded absolute path detected", result.stdout)
        self.assertIn("Timeout 2 seconds is very low", result.stdout)
        self.assertIn("Timeout 900 seconds is very high", result.stdout)
        self.assertIn("Validation passed with 3 warning(s)", result.stdout)

    def test_every_documented_hook_type_is_checked(self):
        complete = [
            {"type": "command", "command": "bash check.sh"},
            {"type": "http", "url": "http://localhost:8080/hook"},
            {"type": "mcp_tool", "server": "memory", "tool": "save"},
            {"type": "prompt", "prompt": "Check $ARGUMENTS"},
            {"type": "agent", "prompt": "Verify $ARGUMENTS"},
        ]
        path = self.write_json("complete.json", {"PostToolUse": [{"matcher": "Write", "hooks": complete}]})
        result = self.run_validator(path)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("All checks passed", result.stdout)

        incomplete = [{"type": hook["type"]} for hook in complete] + [{"type": "mcp_tool", "server": "memory"}, {"type": "shell"}]
        path = self.write_json("incomplete.json", {"PostToolUse": [{"hooks": incomplete}]})
        result = self.run_validator(path)
        self.assertEqual(result.returncode, 1)
        for index in range(len(incomplete)):
            self.assertIn(f"❌ PostToolUse[0].hooks[{index}]:", result.stdout)
        self.assertIn("7 error(s) and 0 warning(s)", result.stdout)

    def test_prompt_hooks_warn_only_on_events_without_support(self):
        prompt = {"hooks": [{"type": "prompt", "prompt": "Check"}]}
        path = self.write_json("prompts.json", {"PostToolUse": [prompt], "SessionStart": [prompt]})
        result = self.run_validator(path)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("not supported on SessionStart", result.stdout)
        self.assertNotIn("not supported on PostToolUse", result.stdout)

    def test_stop_and_user_prompt_submit_without_matcher_accepted(self):
        config = self.write_json(
            "no-matcher.json",
            {
                "Stop": [
                    {
                        "hooks": [
                            {
                                "type": "command",
                                "command": "${CLAUDE_PLUGIN_ROOT}/scripts/on-stop.sh",
                                "timeout": 10,
                            }
                        ]
                    }
                ],
                "UserPromptSubmit": [
                    {
                        "hooks": [
                            {
                                "type": "prompt",
                                "prompt": "Check prompt clarity.",
                                "timeout": 15,
                            }
                        ]
                    }
                ],
            },
        )
        result = self.run_validator(config)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("Missing 'matcher'", result.stdout)
        self.assertIn("All checks passed!", result.stdout)

    def test_unusual_event_key_does_not_break_jq(self):
        unusual_event = 'Custom"Event [0]$x'
        config = self.write_json(
            "unusual-key.json",
            {
                unusual_event: [
                    {
                        "matcher": "*",
                        "hooks": [
                            {
                                "type": "command",
                                "command": "${CLAUDE_PLUGIN_ROOT}/scripts/check.sh",
                                "timeout": 10,
                            }
                        ],
                    }
                ]
            },
        )
        result = self.run_validator(config)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(f"Unknown event type: {unusual_event}", result.stdout)
        self.assertNotIn("jq: error", result.stderr)
        self.assertIn("All checks passed!", result.stdout)

    def test_invalid_json_exits_one(self):
        config = self.write_json("broken.json", '{"PreToolUse": [')
        result = self.run_validator(config)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("Invalid JSON syntax", result.stdout)

    def test_missing_hooks_array_reports_error_and_summary(self):
        config = self.write_json("missing-hooks.json", {"PreToolUse": [{"matcher": "Bash"}]})
        result = self.run_validator(config)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("PreToolUse[0]: Missing 'hooks' array", result.stdout)
        self.assertIn("Validation failed with 1 error(s) and 0 warning(s)", result.stdout)

    def test_linter_lints_both_bad_scripts(self):
        bad_one = self.write_script("bad1.sh", 'echo "missing shebang 1"\nexit 0\n')
        bad_two = self.write_script("bad2.sh", 'echo "missing shebang 2"\nexit 0\n')
        result = self.run_linter(bad_one, bad_two)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(f"Linting: {bad_one}", result.stdout)
        self.assertIn(f"Linting: {bad_two}", result.stdout)
        self.assertEqual(result.stdout.count("Missing shebang"), 2)
        self.assertIn("2 script(s) had errors", result.stdout)

    def test_linter_one_good_and_one_bad_exits_one_and_lints_both(self):
        good = self.write_script(
            "good.sh",
            (
                "#!/bin/bash\n"
                "set -euo pipefail\n"
                "cat >/dev/null\n"
                'printf "%s\\n" "${CLAUDE_PLUGIN_ROOT:-.}" >/dev/null\n'
                "exit 0\n"
            ),
            executable=True,
        )
        bad = self.write_script("bad.sh", 'echo "no shebang"\nexit 0\n')

        for order in [(good, bad), (bad, good)]:
            with self.subTest(order=[p.name for p in order]):
                result = self.run_linter(*order)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn(f"Linting: {good}", result.stdout)
                self.assertIn(f"Linting: {bad}", result.stdout)
                self.assertIn("No issues found", result.stdout)
                self.assertIn("Missing shebang", result.stdout)
                self.assertIn("1 script(s) had errors", result.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
