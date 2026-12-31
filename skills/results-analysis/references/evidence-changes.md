# Which claims need another look after a rerun?

A new statistics table can replace an old one under the same name. Even when both
show a 3.8-point improvement, the means or test may have changed. Use this optional
offline check to find the claims linked to the changed file.

## Record a reviewed run

Save `evidence.json` at the project root. Use the project's
[Evidence IDs](../../research-ideation/references/research-contract.md#evidence-record)
and label claims so another reader can find them. This example tracks one comparison.

```json
{
  "version": 1,
  "evidence": {
    "ER-20260513-wer-01": [
      "metrics.csv", "analyze.py", "analysis-output/stats-appendix.md",
      "analysis-output/figures/figure-01-main-comparison.pdf"
    ]
  },
  "claims": {
    "Figure 1 caption, adapter vs frozen encoder": {
      "document": "analysis-output/figure-catalog.md",
      "uses": ["ER-20260513-wer-01"]
    }
  }
}
```

List all relevant files, including inputs, code, parameters, contrary results and
any figure being cited. Multiple claims can use one ID, and a claim can use several.
Every ID must be used. Use regular files under the map directory and forward slashes.
Avoid symlinks and colons. Use one spelling per file, including capitalization.
Do not list aliases or hard links to the same file, the map or the snapshot.

First check the actual run, method, units, values and claim wording. With permission
to write, record that version once. Run from the project root with Python 3.
The commands use the OpenCode V1 global install. With a project-scoped install, set `tool`
to `.opencode/skills/results-analysis/scripts/evidence_changes.py`. For a source checkout,
set `tool` to the same script under the checkout.

```sh
tool="${OPENCODE_CONFIG_DIR:-$HOME/.opencode}/skills/results-analysis/scripts/evidence_changes.py"
python3 -B "$tool" record evidence.json round-03.lock.json
```

Keep the snapshot and map together. The snapshot stores relative filenames, SHA-256
digests and a digest of the map. It contains no file contents. File names and claim
labels can still be sensitive. Keep these records local unless sharing is appropriate.

## Check before reuse

```sh
tool="${OPENCODE_CONFIG_DIR:-$HOME/.opencode}/skills/results-analysis/scripts/evidence_changes.py"
python3 -B "$tool" check evidence.json round-03.lock.json
```

Read the JSON result and exit code. Checking never writes files.

| Exit | Meaning | Action |
| --- | --- | --- |
| 0 | Recorded a new snapshot, or the declared files are unchanged | Continue the usual scientific review. |
| 1 | A tracked file changed, disappeared or could not be read | Review each listed claim against that source before reuse. |
| 2 | Recording or comparison failed, for example due to a changed map or invalid snapshot | Resolve the error or restore the matching records. Do not assume the claims are current. |

If only `metrics.csv` changes, the result names that path, `ER-20260513-wer-01`
and the Figure 1 caption. Editing a document flags **all** tracked claims in that
document, even for formatting changes. Labels refer to whole files, not line ranges.

Have a reviewer compare the affected claims to the original output and code. Resolve
contradictions or weaken the wording, then record a **new** snapshot for the reviewed
revision. Keep the previous one. Never create a baseline during a read-only audit.

The check assumes a trusted snapshot and files at rest. It cannot detect omitted
evidence, an initial mismatch, or changes outside the map. It does not execute
the analysis, assess scientific validity or attest that a review took place.
