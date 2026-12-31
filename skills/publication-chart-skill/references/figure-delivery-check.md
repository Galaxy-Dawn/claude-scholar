# Optional figure delivery check

Before delivering a figure, re-check the final exported files after the last edit
rather than an earlier report. Use this optional offline script to catch common
export and caption defects without rendering software or third-party packages.

## What it checks

Run `figure_delivery_check.py` on one or more exported copies of the same figure
(`.svg`, `.png`, `.pdf`) and, optionally, its caption (`.txt`, `.md`, or `.tex`).
The script never writes files.

```sh
tool="${CLAUDE_PLUGIN_ROOT:-$HOME/.claude}/skills/publication-chart-skill/scripts/figure_delivery_check.py"
python3 -B "$tool" check fig1.svg fig1.pdf fig1.png \
  --caption fig1_caption.tex --require-format svg,pdf,png --width-mm 178
```

Add `--newer-than plot.py data.csv` to flag exports older than the plotting script
or data, and `--json` for machine-readable output:

```json
{
  "status": "clean",
  "findings": [],
  "skipped": [
    {
      "file": "fig1.pdf",
      "check": "pdf-layout",
      "reason": "PDF text layout is not checked with the standard library; export an SVG copy of the same figure for the layout check"
    }
  ],
  "files": [
    {"path": "fig1.svg", "format": "svg", "bytes": 24512, "canvas_width_pt": 504.0, "canvas_height_pt": 360.0, "text_count": 48, "panels": ["a", "b", "c", "d"]}
  ],
  "visual_review": "not_performed"
}
```

Checks performed:

- **SVG layout:** parses `viewBox` or `width`/`height`, `transform` chains (`translate`, `scale`, `matrix`, `rotate`), inherited font styles, and `<tspan>` runs; flags `clipped-text`, info-level `near-edge`, `overlap` (>20% of the smaller box), `small-font` (with `--width-mm`), and `panel-mismatch` against `--caption` (when both sets are non-empty). Path-only SVGs (`<path>` with no `<text>`) record `no-text` as skipped.
- **PNG resolution:** verifies PNG signature, `IHDR`, CRCs, and `pHYs` DPI; flags `low-dpi` and (with `--width-mm`) `low-resolution`. Missing `pHYs` without `--width-mm` records DPI as skipped.
- **PDF structure:** verifies `%PDF-` header, `%%EOF` trailer, `/Type /Page` count, and first `/MediaBox`. Layout checks are always reported as skipped.
- **All files & caption:** checks `missing-file`, `empty-file`, `missing-format` (including sibling files with the same stem), `stale-output` against `--newer-than`, and `caption-placeholder` (`TODO`, `TBD`, `XX`/`XXX`, `??`, `[citation needed]`, `Lorem ipsum`, `<...>` slots; ignores `.tex` `%` comments, `1, 2, …, 10`, and normal `?` questions).

## Thresholds and exit codes

Defaults: `--min-dpi 300`, `--min-font-pt 5`, `--margin-pt 1`.

| Exit | Meaning |
| --- | --- |
| 0 | Clean (skipped checks and info-level `near-edge` notes may still be listed) |
| 1 | One or more warning findings (`clipped-text`, `overlap`, `small-font`, `panel-mismatch`, `caption-placeholder`, `low-dpi`, `low-resolution`, `missing-format`, `stale-output`) |
| 2 | Usage error, missing/empty file, unreadable input, or invalid/truncated file (including a PDF missing `%PDF-` or `%%EOF`) |

## Limits and visual review

This script does not render images and always records `"visual_review": "not_performed"`:

- SVG text widths are heuristic estimates from character-class advance factors,
  and overlap uses axis-aligned bounding boxes (steeply rotated labels placed
  close together can report `overlap` even when diagonal strings do not touch).
- PDF text layout is not checked; export an SVG copy alongside the PDF.
- It cannot judge whether the chart is accurate, readable, color-safe, or
  well-proportioned. Always inspect the rendered figure visually before delivery.

For Matplotlib SVGs, keep text selectable rather than converted to paths:

```python
import matplotlib as mpl
mpl.rcParams["svg.fonttype"] = "none"
```
