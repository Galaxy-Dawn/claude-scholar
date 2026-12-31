"""Test p-value recomputation against reference values and realistic statistical reports."""

import importlib.util
import json
import math
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "skills/results-analysis/scripts/stat_recheck.py"

_spec = importlib.util.spec_from_file_location("stat_recheck", TOOL)
stat_recheck = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(stat_recheck)


EXAMPLE_APPENDIX_FIXTURE = """\
# Statistical Appendix

## Assumption Checks
- Shapiro-Wilk on paired differences: `p = 0.19`

## Inferential Tests

| Contrast | Test | Statistic | p | Effect size | Correction |
|---|---|---|---:|---:|---|
| Subject Adapter vs Frozen Encoder | paired t-test | `t(4) = -4.11` | 0.014 | Cohen's `d = 1.84` | Holm |
| Full fine-tuning vs Subject Adapter | paired t-test | `t(4) = -2.03` | 0.112 | Cohen's `d = 0.91` | Holm |
"""


class StatRecheckMathTest(unittest.TestCase):
    def test_reference_p_values_within_tolerance(self):
        cases = [
            ("t", 2.776, [4.0], 0.0500),
            ("t", 2.228, [10.0], 0.0500),
            ("t", 2.042, [30.0], 0.0500),
            ("F", 3.35, [2.0, 27.0], 0.0502),
            ("F", 4.96, [1.0, 10.0], 0.0500),
            ("chi2", 3.841, [1.0], 0.0500),
            ("chi2", 11.07, [5.0], 0.0500),
            ("z", 1.96, None, 0.0500),
            ("r", 0.361, [28.0], 0.0500),
        ]
        for test, stat, df, expected in cases:
            with self.subTest(test=test, stat=stat, df=df):
                got = stat_recheck.compute_p(test, stat, df)
                self.assertAlmostEqual(got, expected, delta=1e-4)

    def test_closed_form_identities(self):
        # Exact two-sided t(2): p = 1 - |t| / sqrt(t^2 + 2)
        for t_val in (0.5, 2.0, 4.30265):
            exact = 1.0 - abs(t_val) / math.sqrt(t_val * t_val + 2.0)
            self.assertAlmostEqual(stat_recheck.compute_p("t", t_val, [2.0]), exact, places=10)
        # Exact upper-tail F(2, d2): p = (1 + 2*F/d2)^(-d2/2)
        for f_val, d2 in ((1.5, 12.0), (3.35, 27.0), (5.0, 20.0)):
            exact = (1.0 + 2.0 * f_val / d2) ** (-d2 / 2.0)
            self.assertAlmostEqual(stat_recheck.compute_p("F", f_val, [2.0, d2]), exact, places=10)
        # Exact upper-tail chi2(2): p = exp(-x/2) and chi2(4): p = (1 + x/2)*exp(-x/2)
        for x in (1.0, 5.99146):
            self.assertAlmostEqual(stat_recheck.compute_p("chi2", x, [2.0]), math.exp(-x / 2.0), places=10)
            self.assertAlmostEqual(
                stat_recheck.compute_p("chi2", x, [4.0]),
                (1.0 + x / 2.0) * math.exp(-x / 2.0),
                places=10,
            )


class StatRecheckCLITest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def write_file(self, name, content):
        path = self.root / name
        path.write_text(content, encoding="utf-8")
        return path

    def run_check(self, target, code=0, *extra):
        result = subprocess.run(
            [sys.executable, "-B", str(TOOL), "check", str(target), *extra],
            cwd=self.root,
            capture_output=True,
            encoding="utf-8",
            timeout=10,
        )
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result

    def test_example_appendix_fixture(self):
        appendix = self.write_file("stats-appendix.md", EXAMPLE_APPENDIX_FIXTURE)
        before_bytes = appendix.read_bytes()

        res = self.run_check(appendix, 1, "--json")
        payload = json.loads(res.stdout)
        self.assertEqual(payload["status"], "inconsistent")
        self.assertFalse(payload["assumptions_checked"])
        self.assertEqual(
            payload["counts"],
            {
                "total": 3,
                "checked": 2,
                "consistent": 1,
                "inconsistent": 1,
                "decision_changed": 0,
                "not_checked": 1,
            },
        )
        by_line = {item["line"]: item for item in payload["results"]}
        self.assertEqual(by_line[4]["status"], "not_checked")
        self.assertEqual(by_line[4]["reason"], "missing_statistic")
        self.assertEqual(by_line[10]["status"], "inconsistent")
        self.assertAlmostEqual(by_line[10]["recomputed_p"], 0.01473, delta=1e-4)
        self.assertEqual(by_line[11]["status"], "consistent")
        self.assertAlmostEqual(by_line[11]["recomputed_p"], 0.11221, delta=1e-4)

        # Default text output reports line numbers, ranges, statuses, and summary counts.
        text_res = self.run_check(appendix, 1)
        self.assertIn("line 10:", text_res.stdout)
        self.assertIn("inconsistent", text_res.stdout)
        self.assertIn("line 11:", text_res.stdout)
        self.assertIn("consistent", text_res.stdout)
        self.assertIn("summary: checked=2 consistent=1 inconsistent=1 decision_changed=0 not_checked=1", text_res.stdout)
        self.assertEqual(appendix.read_bytes(), before_bytes)
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["stats-appendix.md"])

    def test_all_inline_distributions_and_separators(self):
        doc = self.write_file(
            "inline.md",
            "\n".join([
                "t(4) = 2.776, p = 0.05",
                "F(2, 27) = 3.35, p = 0.050",
                "χ²(1) = 3.841, p = 0.05",
                "chi2(5) = 11.07, p = 0.05",
                "X2(5) = 11.07, p = 0.05",
                "χ2(5) = 11.07, p = 0.05",
                "r(28) = 0.361, p = 0.05",
                "z = 1.96, p = 0.05",
                "T(4): 2.776; P: 0.05",
                "z: 1.96; p: 0.05",
            ]) + "\n",
        )
        payload = json.loads(self.run_check(doc, 0, "--json").stdout)
        self.assertEqual(payload["status"], "consistent")
        self.assertEqual(payload["counts"]["checked"], 10)
        self.assertEqual(payload["counts"]["consistent"], 10)

    def test_inequalities_scientific_notation_and_unicode_minus(self):
        doc = self.write_file(
            "formats.md",
            "\n".join([
                "t(30) = 5.0, p < .001",
                "t(30) = 5.0, p = .00002",
                "t(30) = 4.4, p=1.2e-4",
                "t(30) = 4.4, p = 1.2 × 10^-4",
                "t(30) = 4.4, p = 1.2 × 10⁻⁴",
                "t(30) = 4.4, p = 1.2 \\times 10^{-4}",
                "t(30) = 2.5, p ≤ 0.05",
                "t(30) = 2.5, p < 0.05",
                "t(30) = 1.0, p > 0.05",
                "t(30) = 1.0, p ≥ 0.05",
                "t(4) = −2.03, p = 0.112",
                "z = −1.96, p = 0.05",
                "r(28) = −0.361, p = 0.05",
            ]) + "\n",
        )
        payload = json.loads(self.run_check(doc, 0, "--json").stdout)
        self.assertEqual(payload["status"], "consistent")
        self.assertEqual(payload["counts"]["checked"], 13)
        self.assertEqual(payload["counts"]["consistent"], 13)

    def test_welch_fractional_df(self):
        doc = self.write_file(
            "welch.md",
            "\n".join([
                "Welch's t(7.43) = -2.365, p = 0.048",
                "Welch's F(3, 18.5) = 3.16, p = 0.049",
            ]) + "\n",
        )
        payload = json.loads(self.run_check(doc, 0, "--json").stdout)
        self.assertEqual(payload["counts"]["checked"], 2)
        self.assertEqual(payload["counts"]["consistent"], 2)
        self.assertAlmostEqual(payload["results"][0]["df"][0], 7.43)

    def test_decision_changed_and_alpha_option(self):
        doc = self.write_file(
            "decisions.md",
            "\n".join([
                "t(30) = 1.5, p = 0.04",
                "t(30) = 2.5, p = 0.08",
                "t(30) = 1.5, p < 0.05",
                "t(30) = 1.5, p ≤ 0.01",
                "t(30) = 1.5, p ≤ 0.005",
                "t(30) = 3.0, p > 0.05",
                "t(30) = 3.0, p ≥ 0.10",
                "t(30) = 2.04, p = 0.049",
            ]) + "\n",
        )
        # Line 8: t(30)=2.04 gives recomputed p in [0.0497, 0.0509] straddling 0.05 -> inconsistent, not decision_changed.
        payload = json.loads(self.run_check(doc, 1, "--json").stdout)
        statuses = {item["line"]: item["status"] for item in payload["results"]}
        self.assertEqual(
            statuses,
            {
                1: "decision_changed",
                2: "decision_changed",
                3: "decision_changed",
                4: "decision_changed",
                5: "decision_changed",
                6: "decision_changed",
                7: "decision_changed",
                8: "inconsistent",
            },
        )
        self.assertEqual(payload["counts"]["decision_changed"], 7)
        self.assertEqual(payload["counts"]["inconsistent"], 1)

        # With --alpha 0.01, p=0.04, p<0.05 and p<=0.01 do not guarantee p<0.01, whereas p<=0.005 does.
        alpha_payload = json.loads(self.run_check(doc, 1, "--alpha", "0.01", "--json").stdout)
        alpha_statuses = {item["line"]: item["status"] for item in alpha_payload["results"]}
        self.assertEqual(alpha_statuses[1], "inconsistent")
        self.assertEqual(alpha_statuses[3], "inconsistent")
        self.assertEqual(alpha_statuses[4], "inconsistent")
        self.assertEqual(alpha_statuses[5], "decision_changed")

        # With --alpha 0.08, line 1 (p=0.04 vs recomputed ~0.144) crosses alpha and becomes decision_changed.
        alpha08_payload = json.loads(self.run_check(doc, 1, "--alpha", "0.08", "--json").stdout)
        alpha08_statuses = {item["line"]: item["status"] for item in alpha08_payload["results"]}
        self.assertEqual(alpha08_statuses[1], "decision_changed")

    def test_multiple_results_on_one_line(self):
        doc = self.write_file(
            "multi.md",
            "Group A: t(4) = -2.03, p = 0.112; Group B: t(4) = -4.11, p = 0.014; Group C: t(4) = -2.03\n",
        )
        payload = json.loads(self.run_check(doc, 1, "--json").stdout)
        self.assertEqual(
            [item["status"] for item in payload["results"]],
            ["consistent", "inconsistent", "not_checked"],
        )

    def test_markdown_table_layouts(self):
        doc = self.write_file(
            "tables.md",
            "\n".join([
                "| Contrast | t(4) | p-value |",
                "|---|---:|---:|",
                "| Consistent | −2.03 | 0.112 |",
                "| Mismatch | −4.11 | 0.014 |",
                "",
                "| Contrast | df | t | p value |",
                "|---|---:|---:|---:|",
                "| Welch | 7.43 | -2.365 | 0.048 |",
                "",
                "| Effect | df1 | df2 | F | P |",
                "|---|---:|---:|---:|---:|",
                "| Model | 2 | 27 | 3.35 | 0.050 |",
                "",
                "| Contrast | p | Statistic |",
                "|---|---:|---|",
                "| Strong | < .001 | `t(30) = 5.0` |",
            ]) + "\n",
        )
        payload = json.loads(self.run_check(doc, 1, "--json").stdout)
        statuses = {item["line"]: item["status"] for item in payload["results"]}
        self.assertEqual(
            statuses,
            {
                3: "consistent",
                4: "inconsistent",
                8: "consistent",
                12: "consistent",
                16: "consistent",
            },
        )

    def test_not_checked_entries_and_fenced_code_skipped(self):
        doc = self.write_file(
            "partial.md",
            "\n".join([
                "t(4) = -2.03",
                "t(0) = 2.0, p = 0.05",
                "- Shapiro-Wilk on paired differences: `p = 0.19`",
                "```python",
                "z = 1.96, p = 0.0001",
                "```",
                "| Contrast | t | p |",
                "|---|---:|---:|",
                "| Missing df | -2.03 | 0.112 |",
            ]) + "\n",
        )
        payload = json.loads(self.run_check(doc, 0, "--json").stdout)
        self.assertEqual(payload["status"], "consistent")
        self.assertEqual(payload["counts"]["checked"], 0)
        self.assertEqual(payload["counts"]["not_checked"], 4)
        by_line = {item["line"]: item for item in payload["results"]}
        self.assertEqual(by_line[1]["reason"], "missing_p")
        self.assertEqual(by_line[2]["reason"], "invalid_df")
        self.assertEqual(by_line[3]["reason"], "missing_statistic")
        self.assertEqual(by_line[9]["reason"], "missing_df")
        self.assertNotIn(5, by_line)

    def test_zero_statistic_interval_and_utf8_bom(self):
        doc = self.write_file(
            "zero.md",
            "\ufeff| Contrast | t(10) | p |\n|---|---:|---:|\n| Zero diff | 0.0 | 0.99 |\n",
        )
        payload = json.loads(self.run_check(doc, 0, "--json").stdout)
        self.assertEqual(payload["status"], "consistent")
        self.assertEqual(payload["counts"]["consistent"], 1)
        self.assertAlmostEqual(payload["results"][0]["recomputed_p_range"][1], 1.0, places=6)

    def test_one_tailed_halves_t_z_r_only(self):
        doc = self.write_file(
            "tails.md",
            "\n".join([
                "t(30) = 1.70, p = 0.049",
                "z = 1.65, p = 0.049",
                "r(28) = 0.31, p = 0.049",
                "F(1, 10) = 3.29, p = 0.049",
                "chi2(1) = 2.706, p = 0.049",
            ]) + "\n",
        )
        two_tailed = json.loads(self.run_check(doc, 1, "--json").stdout)
        self.assertEqual(two_tailed["counts"]["decision_changed"], 5)

        one_tailed = json.loads(self.run_check(doc, 1, "--one-tailed", "--json").stdout)
        statuses = {item["line"]: item["status"] for item in one_tailed["results"]}
        self.assertEqual(
            statuses,
            {
                1: "consistent",
                2: "consistent",
                3: "consistent",
                4: "decision_changed",
                5: "decision_changed",
            },
        )

    def test_no_statistics_exits_zero(self):
        doc = self.write_file("plain.md", "# Notes\n\nMean WER was 31.4 vs 37.0 across 5 seeds.\n")
        payload = json.loads(self.run_check(doc, 0, "--json").stdout)
        self.assertEqual(payload["status"], "consistent")
        self.assertEqual(payload["results"], [])
        self.assertEqual(payload["counts"]["total"], 0)
        self.assertFalse(payload["assumptions_checked"])

    def test_nonexistent_file_and_invalid_args_exit_two(self):
        missing = self.root / "does-not-exist.md"
        res_json = self.run_check(missing, 2, "--json")
        err_payload = json.loads(res_json.stdout)
        self.assertEqual(err_payload["status"], "error")
        self.assertIn("error", err_payload)
        self.assertFalse(err_payload["assumptions_checked"])

        res_text = self.run_check(missing, 2)
        self.assertIn("error:", res_text.stderr)

        # Directory path is rejected with exit 2.
        self.run_check(self.root, 2)

        # Invalid --alpha values are rejected with exit 2.
        valid_doc = self.write_file("ok.md", "z = 1.96, p = 0.05\n")
        for bad_alpha in ("0", "1", "-0.05", "nan", "inf"):
            with self.subTest(alpha=bad_alpha):
                self.run_check(valid_doc, 2, "--alpha", bad_alpha)


if __name__ == "__main__":
    unittest.main()
