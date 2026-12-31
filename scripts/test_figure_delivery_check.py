"""Exercise figure delivery checks against synthetic SVG, PNG, PDF, and caption fixtures."""

from __future__ import annotations

import json
import os
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

TOOL = (
    Path(__file__).resolve().parents[1]
    / "skills/publication-chart-skill/scripts/figure_delivery_check.py"
)


def png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def make_png(width: int, height: int, dpi: int | None = None) -> bytes:
    sig = b"\x89PNG\r\n\x1a\n"
    ihdr = png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
    phys = b""
    if dpi is not None:
        ppm = round(dpi / 0.0254)
        phys = png_chunk(b"pHYs", struct.pack(">IIB", ppm, ppm, 1))
    raw_scanlines = b"".join(b"\x00" + b"\xff\xff\xff" * width for _ in range(height))
    idat = png_chunk(b"IDAT", zlib.compress(raw_scanlines))
    iend = png_chunk(b"IEND", b"")
    return sig + ihdr + phys + idat + iend


def make_minimal_pdf(media_box: str = "0 0 504 360") -> bytes:
    return (
        "%PDF-1.4\n"
        "1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
        "2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n"
        f"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [{media_box}] >>\nendobj\n"
        "xref\n0 4\n0000000000 65535 f \n"
        "trailer\n<< /Size 4 /Root 1 0 R >>\nstartxref\n0\n%%EOF\n"
    ).encode("ascii")


def make_four_panel_svg(extra_defs: str = "") -> str:
    return f"""<?xml version="1.0" encoding="utf-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="504pt" height="360pt" viewBox="0 0 504 360">
  <defs>
    <clipPath id="clip-ignored">
      <text x="-50" y="-50" style="font-size: 8px">ignored clip text</text>
    </clipPath>
    <mask id="mask-ignored">
      <text x="20" y="20" style="font-size: 8px">ignored mask text</text>
    </mask>
    {extra_defs}
  </defs>
  <g id="panel-a">
    <text x="20" y="24" style="font-weight: 700; font-size: 10px">a</text>
    <text x="80" y="120" style="font-size: 8px; text-anchor: middle">Baseline</text>
  </g>
  <g id="panel-b">
    <text x="270" y="24" style="font-weight: bold; font-size: 10px">(b)</text>
    <text x="330" y="120" style="font-size: 8px; text-anchor: middle">Adapter</text>
  </g>
  <g id="panel-c">
    <text x="20" y="204" style="font-weight: 700; font-size: 10px">c.</text>
    <text x="80" y="300" style="font-size: 8px; text-anchor: middle">LoRA</text>
  </g>
  <g id="panel-d">
    <text x="270" y="204" style="font: 700 10px 'DejaVu Sans', sans-serif">d)</text>
    <text x="330" y="300" style="font-size: 8px; text-anchor: middle">Full FT</text>
  </g>
</svg>
"""


def snapshot_dir(root: Path) -> dict[str, bytes]:
    return {
        str(p.relative_to(root)): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


class FigureDeliveryCheckTest(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def write_file(self, name: str, content: str | bytes) -> Path:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8")
        return path

    def run_check(self, *args: str, expected_code: int | None = 0) -> tuple[subprocess.CompletedProcess[str], dict | None]:
        is_json = "--json" in args
        proc = subprocess.run(
            [sys.executable, "-B", str(TOOL), "check", *args],
            cwd=self.root,
            capture_output=True,
            encoding="utf-8",
            timeout=15,
        )
        if expected_code is not None:
            self.assertEqual(proc.returncode, expected_code, proc.stdout + proc.stderr)
        parsed = json.loads(proc.stdout) if is_json and proc.stdout.strip() else None
        if parsed is not None:
            for key in ("status", "findings", "skipped", "files", "visual_review"):
                self.assertIn(key, parsed)
            self.assertEqual(parsed["visual_review"], "not_performed")
            for finding in parsed["findings"]:
                for fkey in ("file", "check", "detail"):
                    self.assertIn(fkey, finding)
            for skipped in parsed["skipped"]:
                for skey in ("file", "check", "reason"):
                    self.assertIn(skey, skipped)
        return proc, parsed

    def test_good_four_panel_svg_with_matching_caption_and_no_writes(self) -> None:
        self.write_file("fig1.svg", make_four_panel_svg())
        self.write_file(
            "caption.md",
            "Panels (a)–(d) show dev accuracy. Specifically, (a) Baseline, "
            "(b) Adapter, (c) LoRA, and (d) Full FT are compared.\n",
        )
        before = snapshot_dir(self.root)

        proc, data = self.run_check(
            "fig1.svg", "--caption", "caption.md", "--width-mm", "180", "--json", expected_code=0
        )
        assert data is not None
        self.assertEqual(data["status"], "clean")
        self.assertEqual(data["findings"], [])
        self.assertEqual(data["skipped"], [])
        self.assertEqual(data["files"][0]["panels"], ["a", "b", "c", "d"])

        # Human-readable output has the three sections and leaves directory untouched.
        human, _ = self.run_check("fig1.svg", "--caption", "caption.md", expected_code=0)
        self.assertIn("Findings (0):", human.stdout)
        self.assertIn("Skipped checks (0):", human.stdout)
        self.assertIn("Files read (1):", human.stdout)
        self.assertEqual(snapshot_dir(self.root), before)

    def test_clipped_panel_label_past_left_edge(self) -> None:
        svg = """<svg xmlns="http://www.w3.org/2000/svg" width="200pt" height="120pt" viewBox="0 0 200 120">
          <text x="-10" y="20" style="font-weight: bold; font-size: 10px">a</text>
          <text x="40" y="60" style="font-size: 8px">Accuracy</text>
        </svg>"""
        self.write_file("clipped.svg", svg)
        _, data = self.run_check("clipped.svg", "--json", expected_code=1)
        assert data is not None
        self.assertEqual(data["status"], "findings")
        checks = [f["check"] for f in data["findings"]]
        self.assertIn("clipped-text", checks)
        self.assertTrue(any("left" in f["detail"] for f in data["findings"]))

    def test_text_anchor_end_near_right_edge_handled_correctly(self) -> None:
        inside = """<svg xmlns="http://www.w3.org/2000/svg" width="200pt" height="100pt" viewBox="0 0 200 100">
          <text x="196" y="30" style="font-size: 8px; text-anchor: end">Baseline Model</text>
        </svg>"""
        self.write_file("anchor_ok.svg", inside)
        _, data_ok = self.run_check("anchor_ok.svg", "--json", expected_code=0)
        assert data_ok is not None
        self.assertEqual(data_ok["findings"], [])

        outside = """<svg xmlns="http://www.w3.org/2000/svg" width="200pt" height="100pt" viewBox="0 0 200 100">
          <text x="196" y="30" style="font-size: 8px; text-anchor: start">Baseline Model</text>
        </svg>"""
        self.write_file("anchor_bad.svg", outside)
        _, data_bad = self.run_check("anchor_bad.svg", "--json", expected_code=1)
        assert data_bad is not None
        self.assertEqual([f["check"] for f in data_bad["findings"]], ["clipped-text"])

    def test_near_edge_is_info_only_and_exits_clean(self) -> None:
        svg = """<svg xmlns="http://www.w3.org/2000/svg" width="200pt" height="100pt" viewBox="0 0 200 100">
          <text x="0.4" y="30" style="font-size: 8px">Close</text>
        </svg>"""
        self.write_file("edge.svg", svg)
        _, data = self.run_check("edge.svg", "--margin-pt", "2", "--json", expected_code=0)
        assert data is not None
        self.assertEqual(data["status"], "clean")
        self.assertEqual([f["check"] for f in data["findings"]], ["near-edge"])
        self.assertEqual(data["findings"][0]["severity"], "info")

    def test_rotated_y_axis_label_inside_clean_and_crossing_top_flagged(self) -> None:
        clean_rot = """<svg xmlns="http://www.w3.org/2000/svg" width="200pt" height="200pt" viewBox="0 0 200 200">
          <g transform="translate(20 100) rotate(-90)">
            <text x="0" y="0" style="font-size: 8px; text-anchor: middle">Accuracy (%)</text>
          </g>
        </svg>"""
        self.write_file("rot_ok.svg", clean_rot)
        _, data_ok = self.run_check("rot_ok.svg", "--json", expected_code=0)
        assert data_ok is not None
        self.assertEqual(data_ok["findings"], [])

        bad_rot = """<svg xmlns="http://www.w3.org/2000/svg" width="200pt" height="60pt" viewBox="0 0 200 60">
          <g transform="translate(20 20) rotate(-90)">
            <text x="0" y="0" style="font-size: 8px; text-anchor: middle">Very Long Rotated Axis Label</text>
          </g>
        </svg>"""
        self.write_file("rot_bad.svg", bad_rot)
        _, data_bad = self.run_check("rot_bad.svg", "--json", expected_code=1)
        assert data_bad is not None
        self.assertEqual([f["check"] for f in data_bad["findings"]], ["clipped-text"])
        self.assertIn("top", data_bad["findings"][0]["detail"])

    def test_overlapping_labels_flagged_and_whitespace_skipped(self) -> None:
        svg = """<svg xmlns="http://www.w3.org/2000/svg" width="200pt" height="100pt" viewBox="0 0 200 100">
          <text x="20" y="40" style="font-size: 10px">Baseline (frozen)</text>
          <text x="35" y="40" style="font-size: 10px">Adapter (rank 8)</text>
          <text x="25" y="40" style="font-size: 10px">   </text>
        </svg>"""
        self.write_file("overlap.svg", svg)
        _, data = self.run_check("overlap.svg", "--json", expected_code=1)
        assert data is not None
        self.assertEqual([f["check"] for f in data["findings"]], ["overlap"])

    def test_small_font_with_width_mm(self) -> None:
        svg = """<svg xmlns="http://www.w3.org/2000/svg" width="500pt" height="200pt" viewBox="0 0 500 200">
          <text x="20" y="40" style="font-size: 4px">Tiny label</text>
          <text x="20" y="80" style="font-size: 8px">Normal label</text>
        </svg>"""
        self.write_file("fonts.svg", svg)
        # Scaling 500pt (~176.4mm) down to 100mm multiplies font size by ~0.567: 4->2.27 (<5), 8->4.54 (<5).
        _, data = self.run_check("fonts.svg", "--width-mm", "100", "--min-font-pt", "5", "--json", expected_code=1)
        assert data is not None
        small = [f for f in data["findings"] if f["check"] == "small-font"]
        self.assertEqual(len(small), 2)

    def test_panel_mismatch_caption_four_vs_svg_three(self) -> None:
        svg = """<svg xmlns="http://www.w3.org/2000/svg" width="300pt" height="200pt" viewBox="0 0 300 200">
          <text x="20" y="24" style="font-weight: bold; font-size: 10px">a</text>
          <text x="120" y="24" style="font-weight: bold; font-size: 10px">b</text>
          <text x="220" y="24" style="font-weight: bold; font-size: 10px">c</text>
        </svg>"""
        self.write_file("three.svg", svg)
        self.write_file("cap.txt", "Results across panels (a)–(d) show steady gains.\n")
        _, data = self.run_check("three.svg", "--caption", "cap.txt", "--json", expected_code=1)
        assert data is not None
        mismatches = [f for f in data["findings"] if f["check"] == "panel-mismatch"]
        self.assertEqual(len(mismatches), 1)
        self.assertIn("a, b, c, d", mismatches[0]["detail"])
        self.assertIn("a, b, c", mismatches[0]["detail"])

    def test_caption_placeholder_detected(self) -> None:
        self.write_file("fig.svg", make_four_panel_svg())
        placeholders = [
            "Accuracy on TODO dataset for (a)–(d).",
            "Results are TBD for (a)–(d).",
            "Gain reaches XX percent for (a)–(d).",
            "Does this scale ?? for (a)–(d).",
            "Prior work [citation needed] in (a)–(d).",
            "Lorem ipsum dolor sit amet for (a)–(d).",
            "Metric <insert value> for (a)–(d).",
            "Accuracy over n = <N> participants for (a)–(d).",
        ]
        for idx, text in enumerate(placeholders):
            with self.subTest(text=text):
                cap = self.write_file(f"bad_{idx}.txt", text)
                _, data = self.run_check("fig.svg", "--caption", str(cap), "--json", expected_code=1)
                assert data is not None
                self.assertIn("caption-placeholder", [f["check"] for f in data["findings"]])

    def test_caption_clean_with_sample_size_ellipsis_roman_and_question(self) -> None:
        self.write_file("fig.svg", make_four_panel_svg())
        cap = self.write_file(
            "clean_cap.txt",
            "Panels (a)–(d) report accuracy across folds (n = 12), iterations 1, 2, …, 10, "
            "case (i) and (ii), step (1), reference [a], p < 0.05 with m > 2, "
            "a<b and c>d, a < b and c > d, H<sub>2</sub>O, <b>bold</b>, and <i>p</i> < 0.01. "
            "Does full fine-tuning improve accuracy?\n",
        )
        _, data = self.run_check("fig.svg", "--caption", str(cap), "--json", expected_code=0)
        assert data is not None
        self.assertEqual(data["findings"], [])

    def test_caption_panel_reference_variants(self) -> None:
        self.write_file("fig.svg", make_four_panel_svg())
        variants = [
            "Results for (a-c) and (d).",
            "Results for (a, b), **c**, and d).",
            r"Results for \textbf{a}, Panel b, and panels c and d.",
        ]
        for idx, text in enumerate(variants):
            with self.subTest(text=text):
                cap = self.write_file(f"var_{idx}.txt", text)
                _, data = self.run_check("fig.svg", "--caption", str(cap), "--json", expected_code=0)
                assert data is not None
                self.assertEqual(data["findings"], [])

    def test_tex_caption_ignores_commented_panel(self) -> None:
        self.write_file("fig.svg", make_four_panel_svg())
        tex = self.write_file(
            "cap.tex",
            r"""\begin{figure}
% (e) old panel removed in revision
\caption{Comparison across panels (a)--(d) with 95\% confidence intervals.} % TODO old note
\label{fig:main}
\end{figure}
""",
        )
        _, data = self.run_check("fig.svg", "--caption", str(tex), "--json", expected_code=0)
        assert data is not None
        self.assertEqual(data["findings"], [])

    def test_svg_with_only_paths_reports_skipped_no_text_and_exits_zero(self) -> None:
        paths = "\n".join(f'<path d="M {i*5} 10 L {i*5+3} 20" stroke="#000"/>' for i in range(12))
        svg = f'<svg xmlns="http://www.w3.org/2000/svg" width="200pt" height="100pt" viewBox="0 0 200 100">{paths}</svg>'
        self.write_file("outlined.svg", svg)
        _, data = self.run_check("outlined.svg", "--json", expected_code=0)
        assert data is not None
        self.assertEqual(data["status"], "clean")
        self.assertEqual(data["findings"], [])
        self.assertEqual(len(data["skipped"]), 1)
        self.assertEqual(data["skipped"][0]["check"], "no-text")
        self.assertIn("svg.fonttype", data["skipped"][0]["reason"])

    def test_png_low_dpi_and_valid_300_dpi(self) -> None:
        low = self.write_file("low.png", make_png(72, 72, dpi=72))
        _, data_low = self.run_check(str(low), "--min-dpi", "300", "--json", expected_code=1)
        assert data_low is not None
        self.assertEqual([f["check"] for f in data_low["findings"]], ["low-dpi"])

        good = self.write_file("good300.png", make_png(100, 100, dpi=300))
        _, data_good = self.run_check(str(good), "--min-dpi", "300", "--json", expected_code=0)
        assert data_good is not None
        self.assertEqual(data_good["findings"], [])
        self.assertEqual(data_good["skipped"], [])

    def test_png_low_resolution_with_width_mm(self) -> None:
        small_px = self.write_file("narrow.png", make_png(600, 400, dpi=300))
        _, data = self.run_check(str(small_px), "--width-mm", "180", "--min-dpi", "300", "--json", expected_code=1)
        assert data is not None
        self.assertIn("low-resolution", [f["check"] for f in data["findings"]])

    def test_png_without_phys_reports_skipped(self) -> None:
        no_phys = self.write_file("nodpi.png", make_png(100, 100, dpi=None))
        _, data = self.run_check(str(no_phys), "--json", expected_code=0)
        assert data is not None
        self.assertEqual(data["status"], "clean")
        self.assertEqual(len(data["skipped"]), 1)
        self.assertEqual(data["skipped"][0]["reason"], "DPI not recorded")

    def test_require_format_missing_and_sibling_present(self) -> None:
        self.write_file("fig1.png", make_png(100, 100, dpi=300))
        _, data = self.run_check("fig1.png", "--require-format", "svg,pdf", "--json", expected_code=1)
        assert data is not None
        missing = [f for f in data["findings"] if f["check"] == "missing-format"]
        self.assertEqual(len(missing), 2)

        # Adding sibling fig1.pdf on disk satisfies pdf while svg remains missing.
        self.write_file("fig1.pdf", make_minimal_pdf())
        _, data_one = self.run_check("fig1.png", "--require-format", "svg,pdf", "--json", expected_code=1)
        assert data_one is not None
        missing_one = [f for f in data_one["findings"] if f["check"] == "missing-format"]
        self.assertEqual(len(missing_one), 1)
        self.assertIn(".svg", missing_one[0]["detail"])

        # Adding sibling fig1.svg on disk satisfies both even when only fig1.png is passed.
        self.write_file("fig1.svg", make_four_panel_svg())
        _, data_ok = self.run_check("fig1.png", "--require-format", "svg,pdf", "--json", expected_code=0)
        assert data_ok is not None
        self.assertEqual(data_ok["findings"], [])

    def test_stale_output_flagged_against_newer_than(self) -> None:
        fig = self.write_file("fig.svg", make_four_panel_svg())
        script = self.write_file("plot.py", "# plot script\n")
        os.utime(fig, (1_700_000_000, 1_700_000_000))
        os.utime(script, (1_700_001_000, 1_700_001_000))
        _, data = self.run_check("fig.svg", "--newer-than", "plot.py", "--json", expected_code=1)
        assert data is not None
        self.assertEqual([f["check"] for f in data["findings"]], ["stale-output"])

        # Matching timestamps pass cleanly.
        os.utime(fig, (1_700_002_000, 1_700_002_000))
        _, data_ok = self.run_check("fig.svg", "--newer-than", "plot.py", "--json", expected_code=0)
        assert data_ok is not None
        self.assertEqual(data_ok["findings"], [])

    def test_truncated_pdf_without_eof_exits_two(self) -> None:
        truncated = make_minimal_pdf().replace(b"%%EOF\n", b"")
        bad_pdf = self.write_file("truncated.pdf", truncated)
        _, data = self.run_check(str(bad_pdf), "--json", expected_code=2)
        assert data is not None
        self.assertEqual(data["status"], "error")
        self.assertEqual([f["check"] for f in data["findings"]], ["truncated-pdf"])

    def test_minimal_valid_pdf_counts_one_page_and_skips_layout(self) -> None:
        pdf = self.write_file("valid.pdf", make_minimal_pdf("0 0 504 360"))
        _, data = self.run_check(str(pdf), "--json", expected_code=0)
        assert data is not None
        self.assertEqual(data["status"], "clean")
        self.assertEqual(data["files"][0]["pages"], 1)
        self.assertEqual(data["files"][0]["media_box"], [0.0, 0.0, 504.0, 360.0])
        self.assertEqual(len(data["skipped"]), 1)
        self.assertEqual(data["skipped"][0]["check"], "pdf-layout")

    def test_nonexistent_and_empty_files_exit_two(self) -> None:
        _, data_missing = self.run_check("does_not_exist.svg", "--json", expected_code=2)
        assert data_missing is not None
        self.assertEqual(data_missing["status"], "error")
        self.assertEqual([f["check"] for f in data_missing["findings"]], ["missing-file"])

        self.write_file("empty.svg", b"")
        _, data_empty = self.run_check("empty.svg", "--json", expected_code=2)
        assert data_empty is not None
        self.assertEqual(data_empty["status"], "error")
        self.assertEqual([f["check"] for f in data_empty["findings"]], ["empty-file"])

    def test_positioned_tspans_and_matrix_transform(self) -> None:
        svg = """<svg xmlns="http://www.w3.org/2000/svg" width="200pt" height="100pt" viewBox="0 0 200 100">
          <g transform="translate(150 30) matrix(1 0 0 1 10 0)">
            <text style="font-size: 8px">
              <tspan x="0" y="0" style="font-size: 8px">10</tspan>
              <tspan x="12" y="-4" style="font-size: 5.6px">-4</tspan>
            </text>
          </g>
        </svg>"""
        self.write_file("math.svg", svg)
        _, data = self.run_check("math.svg", "--width-mm", "100", "--json", expected_code=0)
        assert data is not None
        self.assertEqual(data["findings"], [])

    def test_svg_viewbox_only_and_mm_units(self) -> None:
        # viewBox only (no width/height): user units default to px (0.75 pt).
        vb_only = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 200">
          <text x="20" y="40" style="font-size: 12px">ViewBox Only</text>
        </svg>"""
        self.write_file("vb.svg", vb_only)
        _, data_vb = self.run_check("vb.svg", "--json", expected_code=0)
        assert data_vb is not None
        self.assertEqual(data_vb["files"][0]["canvas_width_pt"], 300.0)
        self.assertEqual(data_vb["files"][0]["canvas_height_pt"], 150.0)

        # Physical mm width/height without viewBox.
        mm_svg = """<svg xmlns="http://www.w3.org/2000/svg" width="100mm" height="50mm">
          <text x="20" y="40" font-size="10pt">Physical mm</text>
        </svg>"""
        self.write_file("mm.svg", mm_svg)
        _, data_mm = self.run_check("mm.svg", "--json", expected_code=0)
        assert data_mm is not None
        self.assertAlmostEqual(data_mm["files"][0]["canvas_width_pt"], 100.0 * 72.0 / 25.4, places=1)

    def test_invalid_inputs_and_caption_word_boundary(self) -> None:
        self.write_file("corrupt.png", b"not a png file")
        self.run_check("corrupt.png", "--json", expected_code=2)

        self.write_file("corrupt.svg", "<svg><broken")
        self.run_check("corrupt.svg", "--json", expected_code=2)

        self.write_file("good.png", make_png(100, 100, dpi=300))
        self.run_check("good.png", "--caption", "missing_caption.txt", "--json", expected_code=2)
        self.run_check("good.png", "--newer-than", "missing_script.py", "--json", expected_code=2)
        self.run_check("good.png", "--min-dpi", "0", "--json", expected_code=2)

        # "Panel accuracy" must NOT be parsed as "Panel a".
        self.write_file("one_panel.svg", """<svg xmlns="http://www.w3.org/2000/svg" width="200pt" height="100pt" viewBox="0 0 200 100">
          <text x="20" y="30" style="font-weight: bold; font-size: 10px">a</text>
        </svg>""")
        cap = self.write_file("prose.txt", "Panel accuracy is plotted here without panel letters.\n")
        _, data = self.run_check("one_panel.svg", "--caption", str(cap), "--json", expected_code=0)
        assert data is not None
        self.assertEqual(data["findings"], [])


if __name__ == "__main__":
    unittest.main()
