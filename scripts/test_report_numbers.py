"""Exercise report number tracing against temporary reports and source tables."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOL = Path(__file__).resolve().parents[1] / "skills/results-report/scripts/report_numbers.py"


class ReportNumbersTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def write(self, rel: str, content: str) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def snapshot(self) -> dict[str, bytes]:
        return {
            str(p.relative_to(self.root)): p.read_bytes()
            for p in sorted(self.root.rglob("*"))
            if p.is_file()
        }

    def invoke(self, *args: str, code: int = 0) -> subprocess.CompletedProcess:
        result = subprocess.run(
            [sys.executable, "-B", str(TOOL), "check", *args],
            cwd=self.root,
            capture_output=True,
            encoding="utf-8",
            timeout=10,
        )
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result

    def invoke_json(self, *args: str, code: int = 0) -> dict:
        result = self.invoke(*args, "--json", code=code)
        return json.loads(result.stdout)

    def test_traced_decimal_from_csv_and_directory_unchanged(self):
        src = self.write("metrics.csv", "model,wer,std\nFull,31.4,1.9\nAdapter,33.2,1.3\n")
        rep = self.write(
            "report.md",
            "Full: 31.4 ± 1.9 WER.\nAdapter: 33.2 ± 1.3 WER.\n",
        )
        before = self.snapshot()
        data = self.invoke_json(str(rep), "--source", str(src), code=0)
        self.assertEqual(data["status"], "all_traced")
        self.assertEqual(data["derived_values"], "not_checked")
        self.assertEqual(data["counts"], {"total": 4, "traced": 4, "scaled": 0, "untraced": 0})
        self.assertEqual(
            [(n["value"], n["status"], n["source"]) for n in data["numbers"]],
            [
                ("31.4", "traced", f"{src}:2,2"),
                ("1.9", "traced", f"{src}:2,3"),
                ("33.2", "traced", f"{src}:3,2"),
                ("1.3", "traced", f"{src}:3,3"),
            ],
        )
        text = self.invoke(str(rep), "--source", str(src), code=0)
        self.assertIn("Checked: 4 (traced: 4, scaled: 0, untraced: 0)", text.stdout)
        self.assertEqual(self.snapshot(), before)

    def test_rounding_half_up_and_half_even_and_precision_direction(self):
        src_down = self.write("down.csv", "val\n0.1124\n")
        rep_down = self.write("down.md", "Rounded: 0.11 and 0.112.\n")
        ok = self.invoke_json(str(rep_down), "--source", str(src_down), code=0)
        self.assertEqual(ok["counts"], {"total": 2, "traced": 2, "scaled": 0, "untraced": 0})

        src_tie = self.write("tie.csv", "val\n0.1125\n")
        rep_even = self.write("even.md", "Even tie: 0.112.\n")
        self.assertEqual(
            self.invoke_json(str(rep_even), "--source", str(src_tie), code=0)["status"],
            "all_traced",
        )
        rep_up = self.write("up.md", "Up tie: 0.113.\n")
        self.assertEqual(
            self.invoke_json(str(rep_up), "--source", str(src_tie), code=0)["status"],
            "all_traced",
        )
        rep_off = self.write("off.md", "Too far: 0.114.\n")
        self.assertEqual(
            self.invoke_json(str(rep_off), "--source", str(src_tie), code=1)["status"],
            "untraced",
        )

        src_coarse = self.write("coarse.csv", "val\n0.11\n5\n")
        rep_extra = self.write("extra.md", "Extra precision: 0.112 and 5.0.\n")
        untraced = self.invoke_json(str(rep_extra), "--source", str(src_coarse), code=1)
        self.assertEqual(untraced["status"], "untraced")
        self.assertEqual(
            [(n["line"], n["value"], n["status"], n["source"]) for n in untraced["numbers"]],
            [(1, "0.112", "untraced", None), (1, "5.0", "untraced", None)],
        )

    def test_scaled_percent_and_direct_precedence(self):
        proportions = self.write("proportions.tsv", "name\trate\na\t0.314\nb\t0.3144\n")
        rep_pct = self.write("pct.md", "A reached 31.4%.\n")
        scaled_up = self.invoke_json(str(rep_pct), "--source", str(proportions), code=1)
        self.assertEqual(scaled_up["counts"], {"total": 1, "traced": 0, "scaled": 1, "untraced": 0})
        self.assertEqual(
            [(n["value"], n["status"], n["source"]) for n in scaled_up["numbers"]],
            [("31.4%", "scaled", f"{proportions}:2,2 (x100)")],
        )

        percents = self.write("percents.tsv", "name\trate\nc\t31.45\n")
        rep_ratio = self.write("ratio.md", "Ratio was 0.31.\n")
        scaled_down = self.invoke_json(str(rep_ratio), "--source", str(percents), code=1)
        self.assertEqual(scaled_down["counts"], {"total": 1, "traced": 0, "scaled": 1, "untraced": 0})
        self.assertEqual(
            [(n["value"], n["status"], n["source"]) for n in scaled_down["numbers"]],
            [("0.31", "scaled", f"{percents}:2,2 (/100)")],
        )

        # Direct match takes precedence over scaled match when both exist in sources.
        exact = self.write("exact.csv", "val\n31.4\n")
        both = self.invoke_json(
            str(rep_pct), "--source", str(proportions), "--source", str(exact), code=0
        )
        self.assertEqual(both["numbers"][0]["status"], "traced")
        self.assertEqual(both["numbers"][0]["source"], f"{exact}:2,1")

    def test_skips_front_matter_dates_versions_refs_citations_and_fences(self):
        src = self.write("table.csv", "k,v\nx,31.4\n")
        rep = self.write(
            "report.md",
            "---\n"
            "title: Report\n"
            "score: 99.9\n"
            "---\n"
            "Date: 2026-01-14 and 14 Jan 2026; tool v1.2.3 and 1.2.3.\n"
            "See Figure 3, Table 2.1, Sec. 4.2, and Eq. (3); baseline (Smith et al., 2021).\n"
            "```python\n"
            "threshold = 0.999\n"
            "```\n"
            "~~~text\n"
            "0.888\n"
            "~~~\n"
            "---\n"
            "Observed 31.4% today.\n",
        )
        data = self.invoke_json(str(rep), "--source", str(src), "--integers", code=0)
        self.assertEqual(data["status"], "all_traced")
        self.assertEqual([n["line"] for n in data["numbers"]], [14])
        self.assertEqual(data["numbers"][0]["value"], "31.4%")

    def test_latex_math_uncertainty_sign_and_layout_args(self):
        src = self.write("stats.csv", "metric,val\nwer,31.4\nstd,-1.9\ntstat,-4.11\n")
        tex = self.write(
            "paper.tex",
            "\\vspace{2.5em}\n"
            "\\includegraphics[width=0.85\\textwidth]{figures/fig-1.2.pdf}\n"
            "\\label{sec:3.1}\n"
            "% comment 9.99\n"
            "Mean WER is $31.4 \\pm 1.9$ and 31.4\\% with $t(4) = -4.11$.\n"
            "\\textbf{31.4}\n",
        )
        data = self.invoke_json(str(tex), "--source", str(src), code=0)
        self.assertEqual(data["status"], "all_traced")
        self.assertEqual(
            [(n["line"], n["value"], n["status"]) for n in data["numbers"]],
            [
                (5, "31.4", "traced"),
                (5, "1.9", "traced"),
                (5, "31.4%", "traced"),
                (5, "-4.11", "traced"),
                (6, "31.4", "traced"),
            ],
        )
        # Sign matters outside ± uncertainty values.
        wrong_sign = self.write("sign.md", "t(4) = 4.11\n")
        bad = self.invoke_json(str(wrong_sign), "--source", str(src), code=1)
        self.assertEqual(bad["numbers"][0]["status"], "untraced")

    def test_unicode_minus_and_thousands_separator(self):
        src = self.write("table.csv", 'name,val\nloss,"-4.11"\nn,"1,234.5"\n')
        rep = self.write("report.md", "Change was −4.11 on 1,234.5 samples.\n")
        data = self.invoke_json(str(rep), "--source", str(src), code=0)
        self.assertEqual(data["status"], "all_traced")
        self.assertEqual(
            [(n["value"], n["source"]) for n in data["numbers"]],
            [("-4.11", f"{src}:2,2"), ("1234.5", f"{src}:3,2")],
        )

    def test_json_pointer_markdown_and_txt_source_locations(self):
        js = self.write(
            "results.json",
            json.dumps({
                "metrics/a": [{"wer~1": 33.2, "p": "0.014", "ok": True}],
                "note": "ignore v1.2.3",
            }),
        )
        md = self.write("appendix.md", "# Appendix\n\nMean WER: 37.0 ± 2.1\n")
        txt = self.write("notes.txt", "Epoch 8: loss 0.456.\n")
        rep = self.write(
            "report.md",
            "Adapter: 33.2, p = 0.014.\nFrozen: 37.0 ± 2.1.\nLoss: 0.456.\n",
        )
        data = self.invoke_json(
            str(rep), "--source", str(js), "--source", str(md), "--source", str(txt), code=0
        )
        self.assertEqual(data["counts"], {"total": 5, "traced": 5, "scaled": 0, "untraced": 0})
        self.assertEqual(
            [(n["value"], n["source"]) for n in data["numbers"]],
            [
                ("33.2", f"{js}:/metrics~1a/0/wer~01"),
                ("0.014", f"{js}:/metrics~1a/0/p"),
                ("37.0", f"{md}:3"),
                ("2.1", f"{md}:3"),
                ("0.456", f"{txt}:1"),
            ],
        )

    def test_integers_flag_off_vs_on_and_range_not_negative(self):
        src = self.write("seeds.csv", "n,val\n5,10.0\n")
        rep = self.write("report.md", "Across 5 seeds over rounds 1-2, score was 10.\n")
        off = self.invoke_json(str(rep), "--source", str(src), code=0)
        self.assertEqual(off["counts"], {"total": 0, "traced": 0, "scaled": 0, "untraced": 0})

        on = self.invoke_json(str(rep), "--source", str(src), "--integers", code=1)
        self.assertEqual(
            [(n["value"], n["status"]) for n in on["numbers"]],
            [
                ("5", "traced"),
                ("1", "untraced"),
                ("2", "untraced"),
                ("10", "traced"),
            ],
        )

        # Integer percentage against decimal proportion scales when --integers is enabled.
        rate = self.write("rate.csv", "r\n0.05\n")
        rep_pct = self.write("int_pct.md", "Gain was 5%.\n")
        self.assertEqual(self.invoke_json(str(rep_pct), "--source", str(rate), code=0)["counts"]["total"], 0)
        on_pct = self.invoke_json(str(rep_pct), "--source", str(rate), "--integers", code=1)
        self.assertEqual(on_pct["numbers"][0]["status"], "scaled")

    def test_empty_report_and_long_line_trimming(self):
        src = self.write("table.csv", "k,v\nx,1.5\n")
        empty = self.write("empty.md", "")
        data = self.invoke_json(str(empty), "--source", str(src), code=0)
        self.assertEqual(data["status"], "all_traced")
        self.assertEqual(data["numbers"], [])

        long_line = self.write("long.md", "Untraced 9.9 " + ("x" * 160) + "\n")
        before = self.snapshot()
        text = self.invoke(str(long_line), "--source", str(src), code=1)
        detail_line = [ln for ln in text.stdout.splitlines() if "line 1:" in ln][0]
        snippet = detail_line.split(" | ", 1)[1]
        self.assertLessEqual(len(snippet), 120)
        self.assertTrue(snippet.endswith("..."))
        self.assertEqual(self.snapshot(), before)

    def test_errors_exit_2_for_missing_corrupt_and_unsupported_files(self):
        src = self.write("table.csv", "k,v\nx,1.5\n")
        rep = self.write("report.md", "Value 1.5.\n")
        missing = self.invoke_json(str(rep), "--source", str(self.root / "missing.csv"), code=2)
        self.assertEqual(missing["status"], "error")
        self.assertIn("missing.csv", missing["error"])

        bad_json = self.write("bad.json", "{not valid json")
        err_json = self.invoke_json(str(rep), "--source", str(bad_json), code=2)
        self.assertEqual(err_json["status"], "error")

        bad_ext = self.write("table.xlsx", "binary")
        err_ext = self.invoke_json(str(rep), "--source", str(bad_ext), code=2)
        self.assertEqual(err_ext["status"], "error")

        bad_rep = self.write("report.pdf", "pdf")
        err_rep = self.invoke_json(str(bad_rep), "--source", str(src), code=2)
        self.assertEqual(err_rep["status"], "error")

        # Text mode error goes to stderr and exits 2.
        err_txt = self.invoke(str(rep), "--source", str(self.root / "missing.csv"), code=2)
        self.assertIn("Error:", err_txt.stderr)


if __name__ == "__main__":
    unittest.main()
