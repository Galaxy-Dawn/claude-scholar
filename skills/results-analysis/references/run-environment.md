# Record and compare a Python run environment

A rerun weeks later can shift a headline metric even when code and data look unchanged.
A stale `requirements.txt` rarely matches the active environment, and `pip freeze` is
unavailable in some `uv` or `conda` setups. Use this optional offline script to write
a structured environment snapshot and diff two runs.

## Record an experiment run

Run the script with the **experiment's Python interpreter** (for example,
`.venv/bin/python` or `conda run -n <env> python`), not an unrelated system `python3`.

```sh
tool="${CLAUDE_PLUGIN_ROOT:-$HOME/.claude}/skills/results-analysis/scripts/run_environment.py"
.venv/bin/python -B "$tool" record analysis-output/env-round-03.json \
  --env CUDA_VISIBLE_DEVICES --env PYTHONHASHSEED \
  --command "python train.py --config configs/main.yaml"
```

The snapshot is written atomically once and refuses to overwrite an existing file (use
a new filename per run). It records `schema`, UTC `recorded_at`, `python` (version and
implementation), `platform` (system, release, machine), PEP 503-normalized `packages`
from `importlib.metadata.distributions()` (multiple distinct versions on `sys.path`
are kept as a sorted list), `git` (`commit`, `dirty`, `branch`) when inside a git work
tree, `env` only for names passed via `--env` (unset becomes `null`), and optional
`command`. Hostnames, user names, home or absolute paths, remote URLs, and unlisted
environment variables are never written; do not pass secrets or personal values to
`--env`.

## Compare two environments

```sh
python3 -B "$tool" diff analysis-output/env-round-03.json analysis-output/env-round-04.json
python3 -B "$tool" diff analysis-output/env-round-03.json analysis-output/env-round-04.json --json
```

| Exit | Meaning |
| --- | --- |
| 0 | Snapshot recorded (`record`), or compared environments are identical (`diff`). |
| 1 | Environments differ in packages, Python, platform, git commit/dirty state, or named `env` vars. |
| 2 | Error: existing output, write failure, unreadable/invalid JSON, or schema mismatch. |

`diff` ignores `recorded_at`, `command`, and `git.branch` when checking equality; those
fields stay in the snapshot for provenance.

## Track environment snapshots in `evidence.json`

List each write-once snapshot alongside code and outputs in `evidence.json` so
[evidence_changes.py](evidence-changes.md) flags affected claims after a rerun:

```json
{
  "version": 1,
  "evidence": {
    "ER-20260513-wer-01": [
      "metrics.csv", "analyze.py", "analysis-output/env-round-03.json",
      "analysis-output/stats-appendix.md"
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

On a rerun, record `env-round-04.json` and compare the two snapshots directly. When
you update `evidence.json` to point to the new snapshot, `evidence_changes.py check`
flags the changed map against the previous lock file (exit 2) so linked claims are
reviewed before recording a new lock file. The two scripts remain decoupled and do not
import each other.

## Limits

This script does **not** capture GPU hardware or driver versions, CUDA/cuDNN or system
libraries (unless passed via `--env`), non-Python runtimes, external services, or
input dataset versions. Editable local installs record only their metadata version
(use `git` commit and `dirty` for local code edits). Equal environment snapshots do
not guarantee equal numerical results.
