"""Exercise evidence change reports against a temporary research project."""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOL = Path(__file__).resolve().parents[1] / "skills/results-analysis/scripts/evidence_changes.py"
WER = "ER-20260513-wer-01"
TIME = "ER-20260513-time-01"
SUMMARY = "metrics/summary.csv"


class EvidenceChangesTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve() / "study"
        (self.root / "metrics").mkdir(parents=True)
        self.mapping = self.root / "map.json"
        self.lock = self.root / "lock.json"
        self.data = {
            "version": 1,
            "evidence": {WER: [SUMMARY, "analysis.py"], TIME: ["timing.csv", "analysis.py"]},
            "claims": {
                "Main finding": {"document": "report.md", "uses": [WER]},
                "Speed": {"document": "appendix.md", "uses": [TIME]},
                "Tradeoff": {"document": "report.md", "uses": [WER, TIME]},
            },
        }
        self.mapping.write_text(json.dumps(self.data), encoding="utf-8")
        self.files = [SUMMARY, "analysis.py", "timing.csv", "report.md", "appendix.md"]
        for path in self.files:
            (self.root / path).write_bytes(b"before\n")

    def invoke(self, action, code=0, **kwargs):
        result = subprocess.run(
            [sys.executable, "-B", str(TOOL), action, str(self.mapping), str(self.lock)],
            cwd=self.root.parent, capture_output=True, encoding="utf-8", timeout=10, **kwargs,
        )
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        response = json.loads(result.stdout)
        if code == 2:
            self.assertEqual(response["status"], "error")
            self.assertIsInstance(response["error"], str)
            self.assertTrue(response["error"].strip())
        else:
            self.assertEqual(response["scientific_validity"], "not_assessed")
            if action == "check":
                self.assertEqual(response["status"], "changed" if code else "unchanged")
        return response

    def test_record_digests_and_check_ignore_unlisted_files(self):
        self.invoke("record")
        original = self.lock.read_bytes()
        baseline = json.loads(original)
        self.assertEqual(baseline["version"], 1)
        self.assertRegex(baseline["map_sha256"], r"^[0-9a-f]{64}$")
        self.assertEqual(baseline["files"], {
            path: hashlib.sha256((self.root / path).read_bytes()).hexdigest() for path in self.files
        })
        (self.root / "notes.md").write_bytes(b"unrelated")
        self.invoke("check")
        self.assertEqual(self.lock.read_bytes(), original)

    def test_same_size_and_timestamp_change_only_affects_dependent_claims(self):
        path = self.root / SUMMARY
        self.invoke("record")
        original = self.lock.read_bytes()
        stat = path.stat()
        path.write_bytes(b"edited\n")
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        change, = self.invoke("check", 1)["changes"]
        self.assertEqual((change["path"], change["reason"]), (SUMMARY, "modified"))
        self.assertEqual(change["evidence"], [WER])
        self.assertCountEqual(change["claims"], ["Main finding", "Tradeoff"])
        self.invoke("record", 2)
        self.assertEqual(self.lock.read_bytes(), original)

    def test_multiple_changes_include_shared_inputs_and_missing_files(self):
        self.invoke("record")
        (self.root / "analysis.py").write_bytes(b"changed")
        (self.root / "timing.csv").unlink()
        changes = self.invoke("check", 1)["changes"]
        self.assertCountEqual([c["path"] for c in changes], ["analysis.py", "timing.csv"])
        by_path = {c["path"]: c for c in changes}
        shared = by_path["analysis.py"]
        self.assertEqual(shared["reason"], "modified")
        self.assertCountEqual(shared["evidence"], [WER, TIME])
        self.assertCountEqual(shared["claims"], self.data["claims"])
        missing = by_path["timing.csv"]
        self.assertEqual(missing["reason"], "missing")
        self.assertEqual(missing["evidence"], [TIME])
        self.assertCountEqual(missing["claims"], ["Speed", "Tradeoff"])

    def test_document_edits_are_scoped_to_that_document(self):
        self.invoke("record")
        (self.root / "report.md").write_bytes(b"new wording")
        change, = self.invoke("check", 1)["changes"]
        self.assertEqual((change["path"], change["reason"]), ("report.md", "modified"))
        self.assertEqual(change["evidence"], [])
        self.assertCountEqual(change["claims"], ["Main finding", "Tradeoff"])

    def test_replaced_file_does_not_hide_other_changes(self):
        self.invoke("record")
        (self.root / SUMMARY).write_bytes(b"edited")
        path = self.root / "timing.csv"
        path.unlink()
        path.mkdir()
        changes = {c["path"]: c for c in self.invoke("check", 1)["changes"]}
        self.assertEqual(changes[SUMMARY]["reason"], "modified")
        self.assertEqual(changes["timing.csv"]["reason"], "unreadable")
        self.assertCountEqual(changes["timing.csv"]["claims"], ["Speed", "Tradeoff"])

    def test_unreadable_input_is_reported_separately_from_missing(self):
        self.invoke("record")
        path = self.root / SUMMARY
        self.addCleanup(path.chmod, path.stat().st_mode)
        path.chmod(0)
        if os.access(path, os.R_OK):
            self.skipTest("This process can still read files with mode 000")
        change, = self.invoke("check", 1)["changes"]
        self.assertEqual((change["path"], change["reason"]), (SUMMARY, "unreadable"))

    def test_missing_corrupt_or_mismatched_baseline(self):
        self.invoke("check", 2)
        self.assertFalse(self.lock.exists())
        self.invoke("record")
        original = self.lock.read_bytes()
        baseline = json.loads(original)
        baseline["files"][SUMMARY] = "bad digest"
        corrupt = json.dumps(baseline)
        del baseline["files"][SUMMARY]
        for text in ["{", "{}", corrupt, json.dumps(baseline)]:
            with self.subTest(text=text):
                self.lock.write_text(text, encoding="utf-8")
                self.invoke("check", 2)
        self.lock.write_bytes(original)
        self.data["claims"]["Main finding"]["uses"] = [TIME]
        self.mapping.write_text(json.dumps(self.data), encoding="utf-8")
        self.invoke("check", 2)
        self.assertEqual(self.lock.read_bytes(), original)

    def test_invalid_maps_do_not_create_a_baseline(self):
        valid = json.dumps(self.data)
        invalid = ['{"version": 1, ' + valid[1:], json.dumps(dict(self.data, claims={}))]
        for uses in [[], [WER, WER], ["ER-20260513-unknown-01"]]:
            self.data["claims"]["Main finding"]["uses"] = uses
            invalid.append(json.dumps(self.data))
        for text in invalid:
            with self.subTest(text=text):
                self.mapping.write_text(text, encoding="utf-8")
                self.invoke("record", 2)
                self.assertFalse(self.lock.exists())

    def test_inputs_must_be_regular_files_inside_project(self):
        (self.root.parent / "outside").write_bytes(b"outside")
        for path in ["../outside", str(self.root / SUMMARY), "metrics", "missing.csv", "map.json"]:
            with self.subTest(path=path):
                self.data["evidence"][WER][0] = path
                self.mapping.write_text(json.dumps(self.data), encoding="utf-8")
                self.invoke("record", 2)
                self.assertFalse(self.lock.exists())

    def test_aliases_cannot_track_the_map_or_double_count_a_file(self):
        alias = self.root / "MAP.JSON"
        if not alias.exists():
            os.link(self.mapping, alias)
        self.data["evidence"][WER][0] = alias.name
        self.mapping.write_text(json.dumps(self.data), encoding="utf-8")
        self.invoke("record", 2)
        self.assertFalse(self.lock.exists())

        os.link(self.root / SUMMARY, self.root / "copy.csv")
        self.data["evidence"][WER] = [SUMMARY, "copy.csv"]
        self.mapping.write_text(json.dumps(self.data), encoding="utf-8")
        self.invoke("record", 2)
        self.assertFalse(self.lock.exists())

    @unittest.skipUnless(os.name == "posix", "Requires file size limits")
    def test_failed_write_leaves_the_snapshot_path_available(self):
        import resource

        def limit_file_size():
            resource.setrlimit(resource.RLIMIT_FSIZE, (50, 50))

        self.invoke("record", 2, preexec_fn=limit_file_size)
        self.assertFalse(self.lock.exists())
        self.invoke("record")
        self.invoke("check")

    def test_distinct_inputs_linked_after_recording_keep_both_impacts(self):
        self.invoke("record")
        first, second = self.root / SUMMARY, self.root / "timing.csv"
        first.write_bytes(b"rerun")
        second.unlink()
        os.link(first, second)
        changes = self.invoke("check", 1)["changes"]
        self.assertCountEqual([c["path"] for c in changes], [SUMMARY, "timing.csv"])

    @unittest.skipIf(os.name == "nt", "Creating symlinks may require extra privileges")
    def test_symlink_to_an_existing_project_file_is_rejected(self):
        self.invoke("record")
        path = self.root / SUMMARY
        path.unlink()
        path.symlink_to(self.root / "timing.csv")
        change, = self.invoke("check", 1)["changes"]
        self.assertEqual((change["path"], change["reason"]), (SUMMARY, "unreadable"))
        self.lock.unlink()
        self.invoke("record", 2)
        self.assertFalse(self.lock.exists())


if __name__ == "__main__":
    unittest.main()
