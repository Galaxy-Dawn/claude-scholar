"""Exercise the literature canvas and Markdown map in a temporary, bound research project."""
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
        self.repo.mkdir()
        detected = subprocess.check_output(
            [sys.executable, "-B", str(KB), "detect", "--cwd", str(self.repo)],
        )
        self.assertEqual(Path(json.loads(detected)["repo_root"]), self.repo)
        subprocess.run(
            [sys.executable, "-B", str(KB), "bootstrap", "--cwd", str(self.repo),
             "--vault-path", str(self.vault), "--project-name", "Canvas Review"],
            check=True, stdout=subprocess.DEVNULL,
        )
        self.project = self.vault / "Research/canvas-review"
        self.paper = self.project / "Sources/Papers/example.md"
        self.paper.write_text("# Example paper\n", encoding="utf-8")
        self.default = self.project / "Maps/literature.canvas"

    def build(self):
        subprocess.run(
            [sys.executable, "-B", str(BUILDER), "--cwd", str(self.repo)],
            check=True, stdout=subprocess.DEVNULL,
        )
        return json.loads(self.default.read_text(encoding="utf-8"))

    def assert_edge(self, canvas, source, target, label):
        ids = {node["file"]: node["id"] for node in canvas["nodes"] if node["type"] == "file"}
        start = source.relative_to(self.vault).as_posix()
        end = target.relative_to(self.vault).as_posix()
        self.assertIn(start, ids)
        self.assertIn(end, ids)
        self.assertIn(
            (ids[start], ids[end], label),
            [(e["fromNode"], e["toNode"], e["label"]) for e in canvas["edges"]],
        )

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
        canvas = self.build()
        self.assertIn("Speech Transfer", [n.get("label") for n in canvas["nodes"]])
        self.assert_edge(canvas, follow_up, self.paper, "complements")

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
        canvas = self.build()
        files = [n["file"] for n in canvas["nodes"] if n["type"] == "file"]
        self.assertIn(survey.relative_to(self.vault).as_posix(), files)
        self.assertFalse(any("/Knowledge/empty-" in f or f.endswith("/private.md") for f in files))

    def test_knowledge_note_can_link_to_a_paper_through_frontmatter_alone(self):
        note = self.project / "Knowledge/overview.md"
        note.write_text('---\nlinked_papers:\n  - "Sources/Papers/example.md"\n---\n# Overview\n', encoding="utf-8")
        self.assert_edge(self.build(), note, self.paper, "summarizes")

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
        canvas = self.build()
        groups = {node["label"]: node for node in canvas["nodes"] if node["type"] == "group"}
        first = groups["Geometry and representation"]
        self.assertIn("Speech Transfer", groups)
        self.assertGreaterEqual(groups["Speech Transfer"]["y"], first["y"] + first["height"])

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


if __name__ == "__main__":
    unittest.main(verbosity=2)
