"""Exercise the documented canvas commands in a temporary, bound research project."""
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SKILLS = Path(__file__).resolve().parents[1] / "skills"
LITERATURE = SKILLS / "obsidian-literature-workflow"
BUILDER = LITERATURE / "scripts/build_literature_canvas.py"
KB = SKILLS / "obsidian-project-kb-core/scripts/project_kb.py"


class CanvasOutputTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve()
        self.repo = root / "study"
        self.vault = root / "vault"
        self.vault.mkdir()
        subprocess.run(["git", "init", "--quiet", str(self.repo)], check=True)
        subprocess.run(
            [sys.executable, "-B", str(KB), "bootstrap", "--cwd", str(self.repo),
             "--vault-path", str(self.vault), "--project-name", "Canvas Review"],
            check=True, stdout=subprocess.DEVNULL,
        )
        self.project = self.vault / "Research/canvas-review"
        self.paper = self.project / "Sources/Papers/example.md"
        self.paper.write_text("# Example paper\n", encoding="utf-8")
        self.default = self.project / "Maps/literature.canvas"
        self.presentation = self.project / "Maps/literature-main.canvas"

    def build(self, *options):
        output = subprocess.check_output(
            [sys.executable, "-B", str(BUILDER), "--cwd", str(self.repo), *options], text=True,
        )
        return Path(json.loads(output)["output"])

    def assert_paper_on_canvas(self, path, paper):
        canvas = json.loads(path.read_text(encoding="utf-8"))
        files = [node["file"] for node in canvas["nodes"] if node["type"] == "file"]
        self.assertIn(paper.relative_to(self.vault).as_posix(), files)

    def move_node_by_hand(self, path):
        canvas = json.loads(path.read_text(encoding="utf-8"))
        canvas["nodes"][0]["x"] += 100
        path.write_text(json.dumps(canvas), encoding="utf-8")
        return path.read_bytes()

    def test_default_creates_only_the_working_canvas(self):
        self.assertEqual(self.build(), self.default)
        self.build()
        self.assertEqual(list(self.project.rglob("*.canvas")), [self.default])
        self.assert_paper_on_canvas(self.default, self.paper)

    def test_markdown_map_keeps_distinct_papers_and_concepts_with_the_same_ascii_slug(self):
        self.paper.with_name("探索.md").write_text(
            "---\nconcepts:\n  - 规划\n  - 检索\nrelated_papers:\n  - Sources/Papers/协作\n---\n",
            encoding="utf-8",
        )
        self.paper.with_name("协作.md").write_text("---\nconcepts:\n  - 规划\n---\n", encoding="utf-8")
        script = LITERATURE / "scripts/build_literature_graph.py"
        subprocess.run(
            [sys.executable, "-B", str(script), "--cwd", str(self.repo)],
            check=True, stdout=subprocess.DEVNULL,
        )
        graph = (self.project / "Knowledge/Literature-Map.md").read_text(encoding="utf-8")
        edges = re.findall(r"(\w+) -->\|related\| (\w+)", graph)
        self.assertEqual(len(edges), 1)
        self.assertNotEqual(*edges[0])
        concepts = re.findall(r"-->\|concept\| (\w+)", graph)
        self.assertEqual(len(concepts), 3)
        self.assertEqual(len(set(concepts)), 2)

    def test_explicit_output_writes_a_copy_and_preserves_the_working_canvas(self):
        self.build()
        edited = self.move_node_by_hand(self.default)
        self.assertEqual(self.build("--output", "Maps/literature-main.canvas"), self.presentation)
        self.assert_paper_on_canvas(self.presentation, self.paper)
        self.assertEqual(self.default.read_bytes(), edited)

    def test_default_refresh_preserves_the_edited_presentation(self):
        self.build("--output", "Maps/literature-main.canvas")
        edited = self.move_node_by_hand(self.presentation)
        new_paper = self.paper.with_name("follow-up.md")
        new_paper.write_text("# Follow-up paper\n", encoding="utf-8")
        self.build()
        self.assert_paper_on_canvas(self.default, new_paper)
        self.assertEqual(self.presentation.read_bytes(), edited)

    def test_documented_paper_schema_keeps_custom_subfields_and_relationships(self):
        self.paper.write_text(
            "---\nsubfield: geometry-and-representation\n---\n# Example paper\n", encoding="utf-8",
        )
        follow_up = self.paper.with_name("follow-up.md")
        follow_up.write_text(
            "---\nsubfield: speech-transfer\npaper_relationships:\n"
            '  - "Sources/Papers/example::complements"\n---\n# Follow-up paper\n',
            encoding="utf-8",
        )
        self.build()
        self.assert_paper_on_canvas(self.default, self.paper)
        self.assert_paper_on_canvas(self.default, follow_up)
        canvas = json.loads(self.default.read_text(encoding="utf-8"))
        self.assertIn("Speech Transfer", [n.get("label") for n in canvas["nodes"]])
        ids = {Path(node["file"]).name: node["id"] for node in canvas["nodes"] if node["type"] == "file"}
        self.assertIn(
            (ids["follow-up.md"], ids["example.md"], "complements"),
            [(e["fromNode"], e["toNode"], e["label"]) for e in canvas["edges"]],
        )

    def test_empty_or_hidden_links_do_not_displace_a_survey(self):
        knowledge = self.project / "Knowledge"
        for i in range(18):
            (knowledge / f"empty-{i}.md").write_text("---\nlinked_papers: []\n---\n", encoding="utf-8")
        (knowledge / "private.md").write_text(
            "---\ncanvas_visibility: hidden\nlinked_papers:\n  - Sources/Papers/example\n---\n",
            encoding="utf-8",
        )
        survey = knowledge / "zz-survey.md"
        survey.write_text("# Survey\n", encoding="utf-8")
        canvas = json.loads(self.build().read_text(encoding="utf-8"))
        files = [n["file"] for n in canvas["nodes"] if n["type"] == "file"]
        self.assertIn(survey.relative_to(self.vault).as_posix(), files)
        self.assertFalse(any("/Knowledge/empty-" in f or f.endswith("/private.md") for f in files))

    def test_knowledge_note_can_link_to_a_paper_through_frontmatter_alone(self):
        note = self.project / "Knowledge/overview.md"
        note.write_text('---\nlinked_papers:\n  - "Sources/Papers/example.md"\n---\n# Overview\n', encoding="utf-8")
        self.build()
        canvas = json.loads(self.default.read_text(encoding="utf-8"))
        ids = {Path(node["file"]).name: node["id"] for node in canvas["nodes"] if node["type"] == "file"}
        self.assertIn(note.name, ids)
        self.assertIn(
            (ids[note.name], ids[self.paper.name], "summarizes"),
            [(e["fromNode"], e["toNode"], e["label"]) for e in canvas["edges"]],
        )

    def test_explicit_knowledge_keeps_reverse_paper_links(self):
        self.paper.write_text("---\nlinked_knowledge:\n  - Knowledge/Chosen\n---\n", encoding="utf-8")
        folder = self.project / "Knowledge"
        links = "---\nlinked_papers:\n  - Sources/Papers/example.md\n---\n"
        (folder / "Chosen.md").write_text(links, encoding="utf-8")
        (folder / "Overview.md").write_text(links.replace("Sources/", ""), encoding="utf-8")
        (folder / "Hidden-Survey.md").write_text(
            links.replace("linked_papers:", "canvas_visibility: hidden\nlinked_papers:"), encoding="utf-8",
        )
        (folder / "Other.md").write_text(links.replace("example", "missing"), encoding="utf-8")
        self.build()
        canvas = json.loads(self.default.read_text(encoding="utf-8"))
        files = [node for node in canvas["nodes"] if node["type"] == "file"]
        self.assertCountEqual([Path(node["file"]).name for node in files], ["Chosen.md", "Overview.md", "example.md"])
        self.assertEqual(sum(e["label"] == "summarizes" for e in canvas["edges"]), 2)

    def test_new_subfields_start_below_the_tallest_group_in_the_previous_row(self):
        for i, field in enumerate(["geometry-and-representation"] * 5 + ["speech-transfer"]):
            self.paper.with_name(f"paper-{i}.md").write_text(f"---\nsubfield: {field}\n---\n", encoding="utf-8")
        self.build()
        canvas = json.loads(self.default.read_text(encoding="utf-8"))
        groups = {node["label"]: node for node in canvas["nodes"] if node["type"] == "group"}
        first = groups["Geometry and representation"]
        self.assertGreaterEqual(groups["Speech Transfer"]["y"], first["y"] + first["height"])


class CanvasGuidanceTest(unittest.TestCase):
    def test_literature_and_zotero_point_to_the_same_opt_in_rule(self):
        guide = LITERATURE / "references/CANVAS-WORKFLOW.md"
        _, heading, rest = guide.read_text(encoding="utf-8").partition("## Display rule\n")
        self.assertTrue(heading, "The display-rule links must lead to an existing heading")
        rule = rest.split("\n## ", 1)[0]
        self.assertRegex(rule, r"\bexplicit(?:ly)? (?:user )?request\w*\b")
        for entry in (LITERATURE / "SKILL.md", SKILLS / "zotero-obsidian-bridge/references/WORKFLOW.md"):
            with self.subTest(entry=entry):
                links = re.findall(r"\[[^\]]+\]\(([^)]+)#display-rule\)", entry.read_text(encoding="utf-8"))
                self.assertIn(guide, [(entry.parent / link).resolve() for link in links])


if __name__ == "__main__":
    unittest.main(verbosity=2)
