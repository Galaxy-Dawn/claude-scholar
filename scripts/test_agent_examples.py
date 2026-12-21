"""Check the agent authoring examples and validator. Requires PyYAML and Bash."""
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml


SKILL = Path(__file__).resolve().parents[1] / "skills/agent-identifier"
VALIDATOR = SKILL / "scripts/validate-agent.sh"


class AgentExamplesTest(unittest.TestCase):
    def test_documented_frontmatter(self):
        examples = re.compile(r"^```markdown\n---\n(.*?)\n---$", re.M | re.S)
        count = 0
        for path in SKILL.rglob("*.md"):
            for header in examples.findall(path.read_text(encoding="utf-8")):
                count += 1
                with self.subTest(path=path, name=header.splitlines()[0]):
                    agent = yaml.safe_load(header)
                    for field in ("name", "description", "model", "color"):
                        self.assertIsInstance(agent[field], str)
                    self.assertIn("<example>", agent["description"])
        self.assertGreater(count, 0)

    def validate(self, description):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test-agent.md"
            path.write_text(
                f"---\nname: test-agent\ndescription: {description}\n"
                "model: inherit\ncolor: blue\n---\n"
                "You are a reviewer. Output your findings and process.\n"
                "---\nname: not-a-field\n---\n",
                encoding="utf-8",
            )
            return subprocess.run(
                ["bash", str(VALIDATOR), str(path)], encoding="utf-8", capture_output=True,
            )

    def test_block_description_and_optional_tools(self):
        result = self.validate("|-\n  Use this agent when testing. Examples:\n\n  <example>\n  user: test\n  </example>")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("All checks passed", result.stdout)

    def test_warning_is_not_an_error(self):
        result = self.validate("Use this agent when testing.")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("Validation passed with 1 warning", result.stdout)

    def test_unindented_examples(self):
        result = self.validate("Use this agent when testing. Examples:\n\n<example>\nuser: test\n</example>")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Indent example blocks", result.stdout)

    def test_empty_block_description(self):
        result = self.validate("|-")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Missing required field: description", result.stdout)


if __name__ == "__main__":
    unittest.main()
