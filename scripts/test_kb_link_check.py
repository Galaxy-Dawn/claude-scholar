"""Check wikilink validation for embeds and table aliases in a temporary, bound research project."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/obsidian-project-kb-core/scripts"
KB = SCRIPTS / "project_kb.py"
LINK_CHECK = SCRIPTS / "kb_link_check.py"


class LinkCheckTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve()
        self.repo = root / "study"
        vault = root / "vault"
        vault.mkdir()
        self.repo.mkdir()
        detected = subprocess.check_output(
            [sys.executable, "-B", str(KB), "detect", "--cwd", str(self.repo)],
        )
        self.assertEqual(Path(json.loads(detected)["repo_root"]), self.repo)
        subprocess.run(
            [sys.executable, "-B", str(KB), "bootstrap", "--cwd", str(self.repo),
             "--vault-path", str(vault), "--project-name", "Link Review"],
            check=True, stdout=subprocess.DEVNULL,
        )
        self.project = vault / "Research/link-review"
        self.write("Sources/Papers/Foo.md", "# Foo\n")

    def write(self, rel, content):
        path = self.project / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    def broken_links(self, body):
        self.write("Knowledge/links.md", body)
        output = subprocess.check_output(
            [sys.executable, "-B", str(LINK_CHECK), "--cwd", str(self.repo)], text=True,
        )
        return [item["target"] for item in json.loads(output)["broken_links"]]

    def test_existing_attachments_and_table_aliases_resolve(self):
        self.write("Results/figures/loss-curve.png", "png")
        self.write("Sources/Docs/spec.pdf", "pdf")
        body = (
            "![[loss-curve.png|300]]\n"
            "![[spec.pdf#page=3]]\n"
            "![[Results/figures/loss-curve.png]]\n\n"
            "| Paper | Figure |\n"
            "|---|---|\n"
            "| [[Sources/Papers/Foo\\|Foo]] | ![[loss-curve.png\\|300]] |\n"
            "| [[Foo#Method\\|Method]] | [[Sources/Docs/spec.pdf#page=3\\|Spec]] |\n"
        )
        self.assertEqual(self.broken_links(body), [])

    def test_wrong_attachment_directory_cannot_match_a_unique_filename(self):
        self.write("Results/figures/chart.png", "png")
        body = "![[chart.png]] ![[Results/figures/chart.png]] ![[Missing/figures/chart.png]]"
        self.assertEqual(self.broken_links(body), ["Missing/figures/chart.png"])

    def test_duplicate_attachment_names_require_a_path(self):
        self.write("Results/figures/run.png", "png")
        self.write("Sources/Docs/run.png", "png")
        body = "![[run.png]]\n![[Results/figures/run.png]]\n![[Sources/Docs/run.png]]\n"
        self.assertEqual(self.broken_links(body), ["run.png"])

    def test_markdown_suffix_does_not_hide_an_attachment(self):
        self.write("Results/figures/run.png", "png")
        self.write("Sources/Docs/run.png.md", "# About the figure")
        self.assertEqual(self.broken_links("![[run.png]]\n[[Sources/Docs/run.png.md]]"), [])

    def test_explicit_note_suffix_does_not_match_an_attachment(self):
        self.write("Results/plot.png", "png")
        body = r"[[Results/plot.png.md#Caption\|Notes]] [[plot.png.canvas]]"
        self.assertEqual(self.broken_links(body), ["Results/plot.png", "plot.png"])

    def test_duplicate_attachments_do_not_hide_a_unique_explicit_note(self):
        self.write("Results/chart.png", "png")
        self.write("Sources/Docs/chart.png", "png")
        self.write("Knowledge/chart.png.md", "# Chart\n")
        self.assertEqual(self.broken_links("[[chart.png.md|Notes]]"), [])

    def test_backslash_without_an_alias_is_not_stripped(self):
        self.assertEqual(self.broken_links("[[Foo\\]]"), ["Foo\\"])

    def test_attachment_basename_uses_wikilink_separators_on_every_platform(self):
        self.write("Results/figures/chart.png", "png")
        body = r"![[chart.png\|300]] ![[chart.png\]] ![[missing\chart.png]]"
        self.assertEqual(self.broken_links(body), ["chart.png\\", r"missing\chart.png"])

    def test_missing_attachments_are_not_matched_to_notes_of_the_same_name(self):
        self.write("Sources/Papers/spec.md", "# Spec paper\n")
        self.write("Results/figures/loss-curve.md", "# Loss curve discussion\n")
        body = (
            "![[spec.pdf#page=3]]\n"
            "![[loss-curve.png|300]]\n"
            "| [[Sources/Papers/Gone\\|Gone]] |\n"
        )
        self.assertEqual(self.broken_links(body), ["spec.pdf", "loss-curve.png", "Sources/Papers/Gone"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
