# Layout and PDF review

- For new decks enable `optimize` unless the user requests fixed layouts. Choose `screen` for the venue (720 by default, 1080 or 2160). Preserve locked layouts, original evidence images and supplied artwork.
- Use the structured `paper` cover for journal clubs. Verify that the title takes at most two lines and the paper name, lead institution and venue with year fit on one line. Omit `keyLine` unless a single short sentence adds context. Shorten wording before reducing type. Check the source panel and subfigure. Leave `coverStyle` on `auto` for a light cover. Let the engine place wide panels below the title and portrait images beside it. For a requested layout see `$ENGINE/references/format.md` under Paper covers. Use `classic` for an explicitly requested dark paper cover. Check `cover-layout-fallback` in the report.
- For key equations, compare the editable `equation` object against the original, including subscripts, units, signs and all `formula.flow` continuations. Keep the original crop when OCR is uncertain.

### PDF workflow

1. Read the guide at `$ENGINE/references/upgrade.md`. Extract verified regions with `python3 "$ENGINE/scripts/source_pack.py"`, preserving each `source.json` beside its crops. Use adaptive extraction for fine lines. Add `--paper "$PDF" --optimize` to both JSON commands below.
2. Preserve an exact `slideCount` when requested. Otherwise omit it to allow detail pages. Use `--expand-figures` only with permission to exceed a plan's original count. Respect the maximum. Check the overview, labels, bitmap magnification, locators, crossings, source rows and columns. Report remaining issues even when the page count is fixed.
3. Supply `--source-pdf` alongside `--paper` only for a trusted local edition of the same paper. Inspect `alternateSource` for improved and unchanged tiles. Enlarging pixels cannot recover lost detail.
4. Use only local OCR on verified crops. Check `analysis.legend` and `direction.series` for direct labels, line styles and consistent colors. Set `seriesColors` for explicit mappings. If recognition is unavailable or ambiguous, keep explicit labels and disclose the limitation.
5. For supported shot-based accuracy plots, verify `tableRecovery` and any supplementary editable chart against both source tables and the unchanged original plot. Explain the equal category spacing and preserve the original numeric axis on the overview. Never invent values.

## Choose a design

- Pick one theme. Use `atlas` for clear daytime presentations, `folio` for a warm reading-room look or `orbit` for a dark venue and luminous imagery. An explicit RGB accent is supported. Apply the user’s provided theme or layout constraints where the engine can express them. If reproducing a supplied master exactly is necessary, disclose the limitation and use an available template-capable workflow.
- For a lecture hall or conference use `density: "talk"`, which keeps body and table text at 24 pt or larger. For standard viewing, `standard` sets an 18 pt body minimum. Titles, chart labels, citations and captions have independent budgets. Avoid filling a page just because space remains.
- Use a key figure, number, chart, comparison or table as visual evidence. Preserve original axes, legends, scale bars, labels and panel order. Never estimate data from a picture to create a chart. For charts use verified source values and include units and the measurement period. Record conversions in the notes.
- Use a strong photograph on the cover only when it supports the subject. Full-bleed placement is contrast-tested. Evidence photographs and scientific figures retain their full aspect ratio. Provide meaningful alt text and credits.
