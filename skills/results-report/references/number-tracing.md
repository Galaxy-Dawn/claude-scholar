# Which report numbers do not appear in the source tables?

Carrying a metric from an earlier experiment round into a new report is easy to miss
when the surrounding prose reads cleanly. Use this optional read-only check to flag
report numbers that cannot be traced back to the source tables or appendix they came from.

## Run the check

Run from the project root with Python 3 (standard library only, no files written).
For a source checkout, set `tool` to the same script under the checkout.

```sh
tool="${CLAUDE_PLUGIN_ROOT:-$HOME/.claude}/skills/results-report/scripts/report_numbers.py"
python3 -B "$tool" check Results/Reports/report.md \
  --source analysis-output/stats-appendix.md \
  --source analysis-output/metrics.csv
```

Repeat `--source FILE` to check against multiple tables or files:

- Report formats: `.md`, `.tex`, `.txt`.
- Source formats: `.csv`, `.tsv` (locations as `file:row,col`, 1-based with header row = 1),
  `.json` (numeric leaves and numeric strings, locations as RFC 6901 JSON pointers),
  and `.md` / `.txt` (locations as `file:line`).

Add `--integers` when integer counts (such as seed counts or dataset sizes) should also
be traced; by default only decimals and decimal percentages are checked. Add `--json`
for machine-readable output with per-number status (`traced`, `scaled`, `untraced`),
matching source location, summary counts, and `"derived_values": "not_checked"`.

| Exit | Meaning | Action |
| --- | --- | --- |
| 0 | Every checked number traced (or no numbers to check) | Continue normal scientific review of the report. |
| 1 | At least one checked number is `untraced` or `scaled` | Inspect each listed line against the source tables before finalizing. |
| 2 | Usage error, unreadable/missing file, invalid JSON, or unsupported extension | Fix the path or input format and rerun; do not treat the report as verified. |

## What is skipped and how matching works

The checker skips non-metric text in reports so formatting metadata does not create noise:

- YAML front matter (`---` block at the top of the file) and fenced code blocks (` ``` ` / `~~~`),
- dates (such as `2026-01-14` and `14 Jan 2026`) and version strings (such as `v1.2.3` and `1.2.3`),
- figure, table, section, appendix, and equation references (`Figure 3`, `Table 2.1`, `Sec. 4.2`, `Eq. (3)`),
- author-year citations (`(Smith et al., 2021)`, `Smith et al. (2021)`),
- LaTeX layout commands with numeric or dimension arguments (`\vspace{2.5em}`, `\includegraphics[width=0.85\textwidth]{...}`) and LaTeX comments.

Remaining decimals, decimal percentages (`31.4%`, `31.4\%`), thousands-separated values
(`1,234.5`), and `±` / `\pm` pairs (checked as two separate numbers) are compared against
all source values using `decimal.Decimal`:

- A value is `traced` when some source value rounded to the report value's decimal places
  equals it (`ROUND_HALF_UP` or `ROUND_HALF_EVEN`).
- A source value with **fewer** decimal places than the report value does not match
  (for example, source `0.11` does not trace report `0.112`, whereas source `0.1124` traces `0.11`).
- Sign matters for all numbers except the uncertainty value immediately following `±` or `\pm`.
- A value is `scaled` when it only matches after multiplying or dividing a source value by `100`
  (for example, source `0.314` against report `31.4%`). Confirm the intended unit scale.

## What it does not check

- **Derived values**: differences, percentage changes, ratios, and summaries computed in prose
  are not derived automatically and are flagged as `untraced` by design. If a derived number
  should be traceable, record it explicitly in `stats-appendix.md` or a source table.
- **Semantic alignment**: matching checks numeric value and precision only. It cannot tell
  whether a traced number is attached to the wrong model, metric, split, or contrast, or whether
  a coincidental value from another row is being reused incorrectly.
- **Statistical validity**: the script does not recompute p-values, check test assumptions, or
  verify that the source files themselves are up to date.
