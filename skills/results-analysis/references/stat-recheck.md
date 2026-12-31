# Recheck reported p-values

A results table or statistical appendix can report a test statistic, degrees of
freedom and p-value that disagree because of a typo, a stale copy from another
contrast or a rounding error. When the gap crosses the significance threshold,
it can change a claim. Use this optional offline check to recompute p-values
from reported statistics and degrees of freedom before reusing a results file.

Inspired by the p-value recomputation check in
[statcheck](https://github.com/MicheleNuijten/statcheck); this script is an
original Python standard-library implementation.

## Run the check

Run from the project root with Python 3 (no third-party packages required).
For a source checkout, set `tool` to the script under the checkout.

```sh
tool="${CLAUDE_PLUGIN_ROOT:-$HOME/.claude}/skills/results-analysis/scripts/stat_recheck.py"
python3 -B "$tool" check analysis-output/stats-appendix.md
```

Optional flags:
- `--alpha 0.05`: significance threshold used for `decision_changed` (default `0.05`).
- `--one-tailed`: halve recomputed p-values for `t`, `z` and `r` statistics only (`F` and chi-square remain upper-tail).
- `--json`: emit machine-readable JSON with per-item details, counts and `"assumptions_checked": false`.

Checking is read-only and never writes files.

## Supported inputs

The check recognizes case-insensitive inline statistics (with `=` or `:`,
optional spaces and Unicode minus `−`):
- `t(df) = x` (including fractional Welch degrees of freedom),
- `F(d1, d2) = x`,
- `χ²(df) = x`, `chi2(df) = x`, `X2(df) = x`, `χ2(df) = x`,
- `r(df) = x`,
- `z = x`.

It pairs each statistic with a p-value on the same line (`p = 0.014`,
`p < .001`, `p ≤ 0.05`, `p > 0.05`, `p = .03`, `p = 1.2e-4`,
`p = 1.2 × 10^-4`), or in a Markdown table with the `p` column of the same row
(header cell `p`, `p-value` or `p value`, case-insensitive; statistic inline or
in a typed column such as `t`, `t(4)`, `F(2, 27)`, `statistic`).

Each reported statistic's last displayed decimal defines a rounding interval
`[x - h, x + h]`, from which the script computes a recomputed p-value range
using the regularized incomplete beta function (`t`, `F`, `r`), the upper
regularized incomplete gamma function (`chi2`) and `math.erfc` (`z`). A
reported `p = v` is `consistent` when `[v - hp, v + hp]` overlaps the
recomputed range; `p < v`, `p ≤ v`, `p > v` and `p ≥ v` are checked against the
corresponding bound. When the reported and recomputed intervals fall on
different sides of `--alpha`, the status is `decision_changed`. Lines or rows
with a statistic but no p-value (or a p-value with no supported statistic) are
reported as `not_checked`.

| Exit | Meaning | Action |
| --- | --- | --- |
| 0 | No inconsistent or decision-changing results (including no statistics found) | Continue the usual scientific review. |
| 1 | At least one `inconsistent` or `decision_changed` result | Inspect the flagged line against the original analysis output before reusing it. |
| 2 | Usage error, invalid `--alpha` or unreadable file | Fix the command or input path and re-run. |

## Limits

This script checks arithmetic consistency only (`assumptions_checked: false`).
It does not verify whether a test is appropriate for the data, whether
assumptions hold, or whether the numbers came from real code execution.
- **No exact or non-parametric tests:** exact Wilcoxon, permutation, bootstrap,
  Shapiro-Wilk and Mann-Whitney U tests are not recomputed and appear as
  `not_checked`.
- **No multiple-comparison adjustments:** the script compares against
  unadjusted p-values. If the `p` column contains corrected values (such as
  Holm or Bonferroni adjusted p-values), they will be flagged as `inconsistent`.
- **No raw-data verification:** a consistent p-value does not prove the
  reported statistic itself is correct, and entries without a supported
  statistic and degrees of freedom cannot be checked.
