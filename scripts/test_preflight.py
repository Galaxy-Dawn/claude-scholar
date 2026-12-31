import io
import json
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import codex_hook_emulation  # noqa: E402


BLOCK_COMMANDS = [
    # Core catastrophic rm spellings and targets (mirrors PR #169)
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
    r"\rm -rf /",
    r"sudo \rm -rf /etc",
    "$(rm -rf /)",
    "rm -rf build \\\n  /etc/passwd",
    "rm -rf / # clean up",
    # Additional Codex preflight cases: trailing flags, multiline, system dirs, --no-preserve-root, dd/mkfs/fork bomb
    "rm -rf / --verbose",
    "rm -rf /\necho ok",
    "echo ok\nrm -rf /",
    "echo ok\nrm -rf /etc",
    "rm -r /usr",
    "rm -r /bin",
    "rm -r /sbin",
    "rm --no-preserve-root /",
    "rm -rf --no-preserve-root /",
    "dd if=/dev/zero of=/dev/sda",
    "echo ok\ndd if=/dev/zero of=/dev/sda",
    "mkfs.ext4 /dev/sda1",
    "echo ok\nmkfs.ext4 /dev/sda1",
    ":(){ :|:& };:",
    "echo ok\n:(){ :|:& };:",
    ":(){\n  :|:&\n};:",
]

CONFIRM_COMMANDS = [
    # Risky rm spellings and targets (mirrors PR #169)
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
    r"\rm -rf build",
    "rm -rf build # leaves / alone",
    "rm -rf build > /etc/motd",
    "rm -rf ~",
    # Forced git push, git clean, git reset, chmod, SQL, sensitive paths
    "git push -f origin main",
    "git push --force origin main",
    "git push origin main -f",
    "git push origin main --force",
    "git push -uf origin main",
    "git push --force-with-lease --force origin main",
    "echo ok\ngit push -f origin main",
    "git clean -fd",
    "git clean -f",
    "git clean -df",
    "git clean -d -f",
    "git clean -fdx",
    "git clean --force",
    "git reset --hard HEAD~1",
    "chmod 777 script.sh",
    "DROP TABLE users",
    "DROP DATABASE prod",
    "DROP SCHEMA public",
    "TRUNCATE TABLE sessions",
    "DELETE FROM users",
    "psql <<SQL\nDELETE\nFROM users;\nSQL",
    "ALTER TABLE users DROP COLUMN email",
    'psql -c "TRUNCATE users"',
    "cat /etc/hosts",
    "cat .env",
]

ALLOW_COMMANDS = [
    # Ordinary rm, package removal, and names ending in rm (mirrors PR #169)
    "rm notes.txt",
    "npm rm lodash",
    "rm -- -rf /",
    "xterm -fg white",
    "alarm -r 10",
    "perform -rf /",
    "my-rm -r build",
    # Harmless shell, git, and non-SQL drop/truncate commands
    "ls",
    "git push origin main",
    "git push --force-with-lease origin main",
    "git push --force-with-lease=main origin main",
    "git push origin feat-fix",
    "git clean -n",
    "git clean -nd",
    "git clean -n -d",
    "git clean --dry-run",
    "grep -rn truncate src/",
    "cat docs/drop.md",
    "echo drop",
    "echo truncate",
    "git commit -m 'drop python 3.8'",
]


class PreflightTest(unittest.TestCase):
    def run_preflight(self, *args):
        buf = io.StringIO()
        with patch("sys.argv", ["codex_hook_emulation.py", "preflight", *args]), redirect_stdout(buf):
            rc = codex_hook_emulation.main()
        return rc, buf.getvalue()

    def test_blocks_catastrophic_commands(self):
        for command in BLOCK_COMMANDS:
            with self.subTest(command=command):
                decision, reasons = codex_hook_emulation.classify_command(command)
                self.assertEqual(decision, "block", f"{command!r} -> {decision} ({reasons})")
                self.assertTrue(
                    any(r.startswith("blocked pattern: ") for r in reasons),
                    f"missing blocked pattern reason: {reasons}",
                )
                for reason in reasons:
                    if reason.startswith("blocked pattern: "):
                        self.assertNotIn(r"\b", reason)
                        self.assertNotIn(r"\s", reason)

    def test_confirms_risky_commands(self):
        for command in CONFIRM_COMMANDS:
            with self.subTest(command=command):
                decision, reasons = codex_hook_emulation.classify_command(command)
                self.assertEqual(decision, "confirm", f"{command!r} -> {decision} ({reasons})")

    def test_allows_harmless_commands(self):
        for command in ALLOW_COMMANDS:
            with self.subTest(command=command):
                decision, reasons = codex_hook_emulation.classify_command(command)
                self.assertEqual(decision, "allow", f"{command!r} -> {decision} ({reasons})")
                self.assertEqual(reasons, ["no dangerous pattern detected"])

    def test_cli_exit_codes_and_json_shape(self):
        for command, expected_rc, expected_decision in [
            ("ls", 0, "allow"),
            ("git push -f origin main", 3, "confirm"),
            ("rm -fr /", 2, "block"),
        ]:
            with self.subTest(command=command):
                rc, output = self.run_preflight("--json", command)
                self.assertEqual(rc, expected_rc)
                payload = json.loads(output)
                self.assertEqual(set(payload.keys()), {"command", "decision", "reasons"})
                self.assertEqual(payload["command"], command)
                self.assertEqual(payload["decision"], expected_decision)
                self.assertIsInstance(payload["reasons"], list)
                self.assertTrue(payload["reasons"])

        rc, output = self.run_preflight("rm -fr /")
        self.assertEqual(rc, 2)
        self.assertIn("- Decision: block", output)
        self.assertIn("blocked pattern: ", output)


if __name__ == "__main__":
    unittest.main()
