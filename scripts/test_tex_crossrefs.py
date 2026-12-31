"""Exercise LaTeX cross-reference, float and graphic checks on temporary fixtures."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOL = Path(__file__).resolve().parents[1] / "skills/paper-self-review/scripts/tex_crossrefs.py"


def snapshot_tree(root):
    entries = {}
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root).as_posix()
        if path.is_dir():
            entries[rel] = ("dir", None)
        else:
            entries[rel] = ("file", path.read_bytes())
    return entries


class TexCrossrefsTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.project = self.base / "paper"
        self.project.mkdir()

    def write(self, rel_path, content):
        target = self.project / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            target.write_bytes(content)
        else:
            target.write_text(content, encoding="utf-8")
        return target

    def invoke(self, main_rel="main.tex", code=0, extra_args=(), as_json=False):
        cmd = [sys.executable, "-B", str(TOOL), "check", str(self.project / main_rel)]
        if as_json:
            cmd.append("--json")
        cmd.extend(extra_args)
        result = subprocess.run(
            cmd,
            cwd=self.base,
            capture_output=True,
            encoding="utf-8",
            timeout=10,
        )
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        if as_json:
            payload = json.loads(result.stdout)
            self.assertIs(payload["citations_checked"], False)
            self.assertIs(payload["compiled"], False)
            return payload, result
        return result.stdout, result

    def test_clean_project_with_input_include_and_subfile(self):
        self.write(
            "main.tex",
            "\\documentclass{article}\n"
            "\\begin{document}\n"
            "See \\ref{sec:intro}, \\cref{fig:arch,tab:main} and \\crefrange{eq:a}{eq:b}.\n"
            "\\input{sections/intro}\n"
            "\\include{sections/results}\n"
            "\\subfile{sections/appendix}\n"
            "\\end{document}\n",
        )
        self.write(
            "sections/intro.tex",
            "\\section{Intro}\\label{sec:intro}\n"
            "\\begin{figure}[t]\n"
            "  \\includegraphics[width=0.8\\linewidth]{figs/arch}\n"
            "  \\caption{Architecture}\\label{fig:arch}\n"
            "\\end{figure}\n",
        )
        self.write(
            "sections/results.tex",
            "\\begin{equation}\\label{eq:a} x = 1 \\end{equation}\n"
            "\\begin{equation}\\label{eq:b} y = 2 \\end{equation}\n"
            "\\begin{table}[t]\n"
            "  \\caption{Main numbers}\\label{tab:main}\n"
            "\\end{table}\n",
        )
        self.write("sections/appendix.tex", "Appendix details.\n")
        self.write("figs/arch.pdf", b"%PDF-1.4\n")

        before = snapshot_tree(self.project)
        payload, _ = self.invoke(code=0, as_json=True)
        self.assertEqual(payload["status"], "clean")
        self.assertEqual(payload["findings"], [])
        self.assertEqual(
            payload["files"],
            ["main.tex", "sections/intro.tex", "sections/results.tex", "sections/appendix.tex"],
        )
        self.assertEqual(snapshot_tree(self.project), before)

    def test_renamed_label_reports_undefined_ref_with_file_and_line(self):
        self.write(
            "main.tex",
            "\\begin{document}\n"
            "\\input{sections/intro}\n"
            "\\input{sections/method}\n"
            "\\end{document}\n",
        )
        self.write(
            "sections/intro.tex",
            "Line 1.\n"
            "As shown in Figure~\\ref{fig:main} and \\eqref{eq:loss}.\n",
        )
        self.write(
            "sections/method.tex",
            "\\begin{figure}\n"
            "  \\includegraphics{example-image-a}\n"
            "  \\caption{Renamed figure}\\label{fig:overview}\n"
            "\\end{figure}\n"
            "\\begin{equation}\\label{eq:loss} L = 0 \\end{equation}\n",
        )

        payload, _ = self.invoke(code=1, as_json=True)
        self.assertEqual(payload["status"], "findings")
        by_kind = {(f["kind"], f.get("key")): f for f in payload["findings"]}
        self.assertEqual(
            set(by_kind.keys()),
            {
                ("undefined-ref", "fig:main"),
                ("unreferenced-float", "fig:overview"),
            },
        )
        finding = by_kind[("undefined-ref", "fig:main")]
        self.assertEqual(finding["file"], "sections/intro.tex")
        self.assertEqual(finding["line"], 2)
        self.assertEqual(finding["key"], "fig:main")

        text_out, _ = self.invoke(code=1)
        self.assertIn("undefined-ref (1):", text_out)
        self.assertIn("sections/intro.tex:2:", text_out)
        self.assertIn("fig:main", text_out)

    def test_duplicate_label_across_two_files_lists_all_locations(self):
        self.write(
            "main.tex",
            "\\begin{document}\n"
            "\\label{sec:setup}\n"
            "\\ref{sec:setup}\n"
            "\\input{sections/extra}\n"
            "\\end{document}\n",
        )
        self.write(
            "sections/extra.tex",
            "Intro.\n"
            "More.\n"
            "\\section{Again}\\label{sec:setup}\n",
        )

        payload, _ = self.invoke(code=1, as_json=True)
        self.assertEqual(len(payload["findings"]), 1)
        finding = payload["findings"][0]
        self.assertEqual(finding["kind"], "duplicate-label")
        self.assertEqual(finding["key"], "sec:setup")
        self.assertEqual(
            finding["locations"],
            [
                {"file": "main.tex", "line": 2},
                {"file": "sections/extra.tex", "line": 3},
            ],
        )

    def test_float_checks_missing_caption_label_and_unreferenced_table(self):
        self.write(
            "main.tex",
            "\\begin{document}\n"
            "\\begin{table}[t]\n"
            "  \\begin{tabular}{ll}a & b\\end{tabular}\n"
            "  \\label{tab:no-cap}\n"
            "\\end{table}\n"
            "See \\ref{tab:no-cap}.\n"
            "\\begin{figure}[t]\n"
            "  \\includegraphics{example-image}\n"
            "  \\caption{Missing label}\n"
            "\\end{figure}\n"
            "\\begin{table*}[t]\n"
            "  \\caption{Never referenced}\\label{tab:orphan}\n"
            "\\end{table*}\n"
            "\\end{document}\n",
        )

        payload, _ = self.invoke(code=1, as_json=True)
        by_kind = {(f["kind"], f.get("key", f.get("environment"))): f for f in payload["findings"]}
        self.assertEqual(
            set(by_kind.keys()),
            {
                ("missing-caption", "table"),
                ("missing-label", "figure"),
                ("unreferenced-float", "tab:orphan"),
            },
        )
        self.assertEqual(by_kind[("missing-caption", "table")]["line"], 2)
        self.assertEqual(by_kind[("missing-label", "figure")]["line"], 7)
        self.assertEqual(by_kind[("unreferenced-float", "tab:orphan")]["line"], 12)

    def test_cref_comma_list_and_optional_args_count_both_keys(self):
        self.write(
            "main.tex",
            "\\begin{document}\n"
            "See \\cref[Figure][Table]{fig:a, tab:b} and \\Cref*[sec]{sec:intro}.\n"
            "\\begin{figure}\\includegraphics{example-image-a}\\caption{A}\\label{fig:a}\\end{figure}\n"
            "\\begin{table}\\caption{B}\\label{tab:b}\\end{table}\n"
            "\\section{Intro}\\label{sec:intro}\n"
            "\\end{document}\n",
        )

        payload, _ = self.invoke(code=0, as_json=True)
        self.assertEqual(payload["status"], "clean")
        self.assertEqual(payload["findings"], [])

    def test_cref_detects_missing_key_among_comma_list(self):
        self.write(
            "main.tex",
            "\\begin{document}\n"
            "See \\cref{fig:a, tab:missing}.\n"
            "\\begin{figure}\\includegraphics{example-image-a}\\caption{A}\\label{fig:a}\\end{figure}\n"
            "\\end{document}\n",
        )

        payload, _ = self.invoke(code=1, as_json=True)
        self.assertEqual(len(payload["findings"]), 1)
        self.assertEqual(payload["findings"][0]["kind"], "undefined-ref")
        self.assertEqual(payload["findings"][0]["key"], "tab:missing")
        self.assertEqual(payload["findings"][0]["line"], 2)

    def test_comments_escaped_percent_iffalse_and_verbatim_ignored(self):
        self.write(
            "main.tex",
            "\\begin{document}\n"
            "% \\ref{gone-comment}\n"
            "Accuracy is 100\\% (see \\ref{fig:ok}).\n"
            "Break before comment\\\\% \\ref{gone-after-break}\n"
            "\\verb|\\ref{gone-verb}| and \\verb|%| \\ref{fig:ok}\n"
            "\\begin{verbatim}\n"
            "\\ref{gone-verbatim}\n"
            "\\label{gone-label}\n"
            "\\includegraphics{gone-verb.pdf}\n"
            "\\end{verbatim}\n"
            "\\begin{lstlisting}[language=Python]\n"
            "\\ref{gone-lst}\n"
            "\\end{lstlisting}\n"
            "\\begin{minted}{tex}\n"
            "\\ref{gone-minted}\n"
            "\\end{minted}\n"
            "\\begin{comment}\n"
            "\\ref{gone-env-comment}\n"
            "\\end{comment}\n"
            "\\iffalse\n"
            "% \\fi\n"
            "\\ref{gone-iffalse}\n"
            "\\fi\n"
            "\\def\\figref#1{Figure~\\ref{#1}}\n"
            "\\newcommand{\\myref}[1]{\\cref{#1}}\n"
            "\\begin{figure}\n"
            "  \\includegraphics{example-image-a}\n"
            "  \\caption{Valid}\\label{fig:ok}\n"
            "\\end{figure}\n"
            "\\end{document}\n",
        )

        payload, _ = self.invoke(code=0, as_json=True)
        self.assertEqual(payload["status"], "clean")
        self.assertEqual(payload["findings"], [])

    def test_graphics_graphicspath_extensions_ignore_patterns(self):
        self.write("figs/found_no_ext.pdf", b"%PDF\n")
        self.write("assets/found_gp.png", b"\x89PNG\n")
        self.write("assets/draft-tmp.eps", b"%!PS\n")
        self.write(
            "main.tex",
            "\\documentclass{article}\n"
            "\\graphicspath{{assets/}}\n"
            "\\begin{document}\n"
            "\\begin{figure}\n"
            "  \\includegraphics[width=\\linewidth]{figs/found_no_ext}\n"
            "  \\includegraphics{found_gp}\n"
            "  \\includegraphics{example-image-a}\n"
            "  \\includegraphics{draft-tmp}\n"
            "  \\includegraphics[width=0.5\\textwidth]{figs/missing_one.pdf}\n"
            "  \\caption{Plots}\\label{fig:plots}\n"
            "\\end{figure}\n"
            "See \\ref{fig:plots}.\n"
            "\\end{document}\n",
        )

        payload, _ = self.invoke(code=1, as_json=True)
        self.assertEqual(len(payload["findings"]), 1)
        self.assertEqual(payload["findings"][0]["kind"], "missing-graphic")
        self.assertEqual(payload["findings"][0]["path"], "figs/missing_one.pdf")
        self.assertEqual(payload["findings"][0]["line"], 9)

        ignored_payload, _ = self.invoke(
            code=0,
            extra_args=("--ignore-graphics", "figs/missing_*", "unused-*"),
            as_json=True,
        )
        self.assertEqual(ignored_payload["status"], "clean")

    def test_subfigure_rules(self):
        self.write(
            "main.tex",
            "\\begin{document}\n"
            "\\begin{figure}\n"
            "  \\begin{subfigure}{0.45\\linewidth}\n"
            "    \\includegraphics{example-image-a}\n"
            "    \\caption{Left}\\label{fig:ok-left}\n"
            "  \\end{subfigure}\n"
            "  \\caption{Parent referenced}\\label{fig:ok}\n"
            "\\end{figure}\n"
            "See \\ref{fig:ok}.\n"
            "\\begin{figure}\n"
            "  \\begin{subfigure}{0.45\\linewidth}\n"
            "    \\includegraphics{example-image-b}\n"
            "    \\caption{Only sublabel}\\label{fig:nolbl-sub}\n"
            "  \\end{subfigure}\n"
            "  \\caption{Parent has no label}\n"
            "\\end{figure}\n"
            "See \\ref{fig:nolbl-sub}.\n"
            "\\begin{figure}\n"
            "  \\begin{subfigure}{0.45\\linewidth}\n"
            "    \\includegraphics{example-image-a}\n"
            "    \\caption{Sub panel}\\label{fig:parent-orphan-sub}\n"
            "  \\end{subfigure}\n"
            "  \\caption{Parent label unreferenced}\\label{fig:parent-orphan}\n"
            "\\end{figure}\n"
            "See \\ref{fig:parent-orphan-sub}.\n"
            "\\end{document}\n",
        )

        payload, _ = self.invoke(code=1, as_json=True)
        summary = [
            (f["kind"], f.get("environment"), f.get("key"))
            for f in payload["findings"]
        ]
        self.assertEqual(
            summary,
            [
                ("missing-label", "figure", None),
                ("unreferenced-float", "figure", "fig:parent-orphan"),
            ],
        )

    def test_input_outside_directory_is_rejected(self):
        outside = self.base / "secret.tex"
        outside.write_text("\\label{sec:secret}\n", encoding="utf-8")
        self.write(
            "main.tex",
            "\\begin{document}\n\\input{../secret}\n\\end{document}\n",
        )

        payload, _ = self.invoke(code=2, as_json=True)
        self.assertEqual(payload["status"], "error")
        self.assertIn("outside main directory", payload["error"].lower())

        text_out, res = self.invoke(code=2)
        self.assertEqual(text_out, "")
        self.assertIn("outside main directory", res.stderr.lower())

    @unittest.skipIf(os.name == "nt", "Creating symlinks may require extra privileges")
    def test_symlink_include_outside_directory_is_rejected(self):
        outside = self.base / "secret.tex"
        outside.write_text("\\label{sec:secret}\n", encoding="utf-8")
        link = self.project / "escape.tex"
        link.symlink_to(outside)
        self.write(
            "main.tex",
            "\\begin{document}\n\\input{escape}\n\\end{document}\n",
        )

        payload, _ = self.invoke(code=2, as_json=True)
        self.assertEqual(payload["status"], "error")
        self.assertIn("outside main directory", payload["error"].lower())

    def test_include_cycle_is_rejected(self):
        self.write(
            "main.tex",
            "\\begin{document}\n\\input{sections/a}\n\\end{document}\n",
        )
        self.write("sections/a.tex", "\\input{sections/b}\n")
        self.write("sections/b.tex", "\\input{main}\n")

        payload, _ = self.invoke(code=2, as_json=True)
        self.assertEqual(payload["status"], "error")
        self.assertIn("cycle", payload["error"].lower())

    def test_nonexistent_main_and_unchanged_directory(self):
        before = snapshot_tree(self.project)
        payload, _ = self.invoke(main_rel="does_not_exist.tex", code=2, as_json=True)
        self.assertEqual(payload["status"], "error")
        self.assertTrue(payload["error"].strip())
        self.assertEqual(snapshot_tree(self.project), before)

        self.write(
            "main.tex",
            "\\begin{document}\n"
            "\\ref{fig:missing}\n"
            "\\begin{figure}\n"
            "  \\includegraphics{figs/missing.pdf}\n"
            "  \\caption{C}\\label{fig:orphan}\n"
            "\\end{figure}\n"
            "\\end{document}\n",
        )
        before_finding = snapshot_tree(self.project)
        payload, _ = self.invoke(code=1, as_json=True)
        self.assertEqual(payload["status"], "findings")
        self.assertGreaterEqual(len(payload["findings"]), 3)
        self.assertEqual(snapshot_tree(self.project), before_finding)

    def test_unreadable_main_file_returns_exit_2(self):
        main = self.write("main.tex", "\\begin{document}\\end{document}\n")
        self.addCleanup(main.chmod, main.stat().st_mode)
        main.chmod(0)
        if os.access(main, os.R_OK):
            self.skipTest("This process can still read files with mode 000")

        payload, _ = self.invoke(code=2, as_json=True)
        self.assertEqual(payload["status"], "error")

    def test_all_ref_commands_wrapfigure_and_subfigure_caption_isolation(self):
        self.write(
            "main.tex",
            "\\begin{document}\n"
            "Refs: \\pageref{sec:a} \\autoref{sec:a} \\nameref{sec:a} \\labelcref{sec:a}.\n"
            "Range: \\crefrange[from][to]{fig:1}{fig:2}.\n"
            "\\section{A}\\label{sec:a}\n"
            "\\begin{wrapfigure}{r}{0.4\\linewidth}\n"
            "  \\begin{subfigure}{\\linewidth}\n"
            "    \\includegraphics{example-image-a}\n"
            "    \\caption{Inner only}\\label{fig:1}\n"
            "  \\end{subfigure}\n"
            "  \\label{fig:wrap}\n"
            "\\end{wrapfigure}\n"
            "\\begin{figure*}[t]\n"
            "  \\includegraphics{figs/p1.svg}\n"
            "  \\caption{Starred}\\label{fig:2}\n"
            "\\end{figure*}\n"
            "\\input{notes}\n"
            "\\end{document}\n",
        )
        # Directory 'notes' coexists with 'notes.tex', matching LaTeX resolution.
        (self.project / "notes").mkdir()
        self.write("notes.tex", "% extra notes\n")
        self.write("figs/p1.svg", b"<svg/>\n")

        payload, _ = self.invoke(code=1, as_json=True)
        summary = [
            (f["kind"], f.get("environment"), f.get("key"))
            for f in payload["findings"]
        ]
        self.assertEqual(
            summary,
            [
                ("missing-caption", "wrapfigure", None),
                ("unreferenced-float", "wrapfigure", "fig:wrap"),
            ],
        )

    def test_missing_input_target_and_directory_input_return_exit_2(self):
        (self.project / "onlydir").mkdir()
        self.write(
            "main.tex",
            "\\begin{document}\n\\input{onlydir}\n\\end{document}\n",
        )
        payload, _ = self.invoke(code=2, as_json=True)
        self.assertEqual(payload["status"], "error")

        self.write(
            "main.tex",
            "\\begin{document}\n\\input{sections/nope}\n\\end{document}\n",
        )
        payload, _ = self.invoke(code=2, as_json=True)
        self.assertEqual(payload["status"], "error")


if __name__ == "__main__":
    unittest.main()
