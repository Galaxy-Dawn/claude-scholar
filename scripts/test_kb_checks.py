"""Exercise KB diagnostics in a temporary project bound through the KB CLI."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


KB = Path(__file__).resolve().parents[1] / 'skills/obsidian-project-kb-core/scripts'


class KBTestCase(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.repo = Path(workspace.name) / 'repo'
        subprocess.run(['git', 'init', '--quiet', str(self.repo)], check=True)
        self.vault = Path(workspace.name) / 'vault'
        binding = self.run_cli('project_kb.py', 'bootstrap', '--vault-path', str(self.vault))
        self.root = Path(binding['project_root'])

    def run_cli(self, script, *args):
        return json.loads(subprocess.check_output(
            [sys.executable, '-B', str(KB / script), *args, '--cwd', str(self.repo)],
        ))


class CanvasCheckTest(KBTestCase):
    def write_canvas(self, relative, data):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), encoding='utf-8')

    def test_checks_nested_maps_registered_by_sync_but_not_archive(self):
        note = self.root / 'Knowledge/Trial.md'
        note.write_text('# Trial', encoding='utf-8')
        nested = 'Maps/Review/Round 1/results.canvas'
        self.write_canvas(nested, {'nodes': [
            {'type': 'file', 'file': note.relative_to(self.vault.resolve()).as_posix()},
            {'type': 'file', 'file': 'missing.md'},
            {'type': 'text', 'text': 'Notes'},
        ]})
        self.write_canvas('Maps/top.canvas', {'nodes': [{'type': 'file'}]})
        self.write_canvas('Archive/Maps/old.canvas', {'nodes': [{'type': 'file'}]})
        self.run_cli('project_kb.py', 'sync')
        self.assertIn(f'[[{nested}]]', (self.root / '_system/registry.md').read_text(encoding='utf-8'))

        result = self.run_cli('kb_canvas_check.py')
        self.assertEqual(result['issue_count'], 2)
        self.assertCountEqual(result['canvas_issues'], [
            {'file': nested, 'issue': 'missing-target: missing.md'},
            {'file': 'Maps/top.canvas', 'issue': 'file-node-missing-path'},
        ])
        report = Path(self.run_cli('kb_lint.py')['lint_report']).read_text(encoding='utf-8')
        self.assertIn(f'{nested} -> missing-target: missing.md', report)

    def test_malformed_containers_do_not_hide_later_missing_files(self):
        self.write_canvas('Maps/a.canvas', [])
        self.write_canvas('Maps/sub/b.canvas', {'nodes': None})
        self.write_canvas('Maps/sub/c.canvas', {'nodes': [None, {'type': 'file', 'file': 'gone.md'}]})
        result = self.run_cli('kb_canvas_check.py')
        self.assertEqual(result['canvas_issues'], [
            {'file': 'Maps/a.canvas', 'issue': 'invalid-canvas-structure'},
            {'file': 'Maps/sub/b.canvas', 'issue': 'invalid-canvas-structure'},
            {'file': 'Maps/sub/c.canvas', 'issue': 'invalid-node'},
            {'file': 'Maps/sub/c.canvas', 'issue': 'missing-target: gone.md'},
        ])


class RegistryCheckTest(KBTestCase):
    def setUp(self):
        super().setUp()
        self.registry = self.root / '_system/registry.md'
        for name in ('A', 'B'):
            (self.root / f'Sources/Papers/{name}.md').write_text(f'# {name}', encoding='utf-8')
        self.run_cli('project_kb.py', 'sync')
        self.text = self.registry.read_text(encoding='utf-8')

    def test_two_ids_for_one_path_fail_coverage_and_lint(self):
        link = '[[Sources/Papers/A]]'
        row = next(line for line in self.text.splitlines() if link in line)
        duplicate = row.replace('paper-001', 'paper-009')
        edited = self.text.replace(row, row + '\n' + duplicate)
        self.registry.write_text(edited, encoding='utf-8')

        check = self.run_cli('kb_registry_check.py')
        self.assertFalse(check['coverage_ok'])
        self.assertEqual(check['registered_count'], 2)
        self.assertEqual(check['duplicate_ids'], {})
        self.assertEqual(check['duplicate_paths'], {link: ['paper-001', 'paper-009']})
        lint = self.run_cli('kb_lint.py')
        self.assertEqual(lint['duplicate_registry_paths'], 1)
        report = Path(lint['lint_report']).read_text(encoding='utf-8')
        self.assertIn('| Duplicate registry paths | fail | 1 |', report)
        self.assertIn(f'{link} -> paper-001, paper-009', report)
        self.assertIn('Resolve duplicate IDs and paths', report)
        self.assertEqual(self.registry.read_text(encoding='utf-8'), edited)

    def test_lint_also_surfaces_duplicate_ids_for_distinct_paths(self):
        self.registry.write_text(self.text.replace('paper-002', 'paper-001'), encoding='utf-8')
        check = self.run_cli('kb_registry_check.py')
        self.assertFalse(check['coverage_ok'])
        self.assertEqual(check['duplicate_ids'], {'paper-001': ['[[Sources/Papers/A]]', '[[Sources/Papers/B]]']})
        lint = self.run_cli('kb_lint.py')
        report = Path(lint['lint_report']).read_text(encoding='utf-8')
        self.assertIn('| Duplicate registry IDs | fail | 1 |', report)
        self.assertIn('paper-001 -> [[Sources/Papers/A]], [[Sources/Papers/B]]', report)
        self.assertEqual(lint['duplicate_registry_ids'], 1)
        self.assertEqual(lint['duplicate_registry_paths'], 0)

    def test_archive_history_does_not_own_an_active_path_or_id(self):
        history = '| paper-001 | A | [[Sources/Papers/A]] | [[Archive/A]] | retired | 2025-01-01 |'
        self.registry.write_text(self.text.rstrip() + '\n' + history + '\n', encoding='utf-8')
        check = self.run_cli('kb_registry_check.py')
        self.assertTrue(check['coverage_ok'], check)
        self.assertEqual(check['registered_count'], 2)

    def test_missing_and_dangling_paths_remain_separate(self):
        (self.root / 'Sources/Papers/A.md').rename(self.root / 'Sources/Papers/C.md')
        check = self.run_cli('kb_registry_check.py')
        self.assertFalse(check['coverage_ok'])
        self.assertEqual(check['missing_registry_entries'], ['Sources/Papers/C.md'])
        self.assertEqual(check['dangling_registry_entries'], ['[[Sources/Papers/A]]'])


class IndexCheckTest(KBTestCase):
    def setUp(self):
        super().setUp()
        self.index = self.root / '02-Index.md'
        (self.root / 'Sources/Papers/Trial.md').write_text('# Trial', encoding='utf-8')
        (self.root / 'Maps/Trial.canvas').write_text('{"nodes":[]}', encoding='utf-8')
        self.run_cli('project_kb.py', 'sync')

    def test_complete_links_with_markdown_suffix_heading_and_alias(self):
        self.index.write_text('[[Sources/Papers/Trial.md#Trial|Paper]]\n[[Maps/Trial.canvas|Map]]\n', encoding='utf-8')
        self.assertEqual(self.run_cli('kb_index_check.py')['missing_index_entries'], [])
        self.assertEqual(self.run_cli('kb_lint.py')['missing_index_entries'], 0)

    def test_incomplete_link_cannot_claim_coverage_or_consume_the_next_link(self):
        for broken in ('[[Sources/Papers/Trial|Paper]', '[[Sources/Papers/Trial#Trial',
                       '[[Sources/Papers/Trial\n]]', '[[Sources/Papers/Trial|'):
            with self.subTest(broken=broken):
                self.index.write_text(broken + ' [[Maps/Trial.canvas]]\n', encoding='utf-8')
                result = self.run_cli('kb_index_check.py')
                self.assertEqual(result['missing_index_entries'], ['Sources/Papers/Trial'])

    def test_table_alias_covers_paper_but_markdown_cannot_cover_a_canvas(self):
        self.index.write_text(
            r'| [[Sources/Papers/Trial\|Paper]] | [[Maps/Trial.md]] | [[Maps/Trial.canvas.md]] |',
            encoding='utf-8',
        )
        self.assertEqual(self.run_cli('kb_index_check.py')['missing_index_entries'], ['Maps/Trial.canvas'])

    def test_synced_index_covers_both_targets(self):
        self.assertEqual(self.run_cli('kb_index_check.py')['missing_count'], 0)


if __name__ == '__main__':
    unittest.main(verbosity=2)
