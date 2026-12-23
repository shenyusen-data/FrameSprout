# FrameSprout

Generate small CSV fixtures for a pandas project whose data cannot ship with the code, turn supported calculations into reproducible examples, surface numerical differences for review, and retest approved small outputs after code changes.

[中文](README.md) · [Examples](examples) · [Local regression guide](docs/REGRESSION.md) · [Test evidence](docs/TESTING.md) · [Optional value-test Actions template](docs/regression.yml)

## 0.4.x · From missing data to numerical regression

This working tree is **unreleased v0.4.2 development**. [v0.4.0](https://github.com/shenyusen-data/FrameSprout/releases/tag/v0.4.0) is the stable download; [v0.4.1](https://github.com/shenyusen-data/FrameSprout/releases/tag/v0.4.1) is a public prerelease and does not contain these changes. The Windows EXE provides repository mode only. Install the Python CLI from this checkout to use record/pin/verify; use the runner extra for scripts or the notebook extra for notebooks, plus the program's own dependencies. For release assets, compare SHA-256 against the checksum list on the matching release; GitHub-generated Source code links are not the uploaded source archive.

Start with one public GitHub URL. FrameSprout discovers pandas scripts and notebooks, infers missing CSV inputs, generates related synthetic tables and performs bounded replay without executing repository Python. It can also compare complete small outputs and pre-chart grouped metrics across synthetic input perturbations, entries sharing the same canonical table, and an explicitly selected or automatically located older revision. Findings stay marked “for review” and include reduced input evidence when a difference reproduces reliably.

On Windows, download [FrameSprout.exe](https://github.com/shenyusen-data/FrameSprout/releases/download/v0.4.0/FrameSprout.exe) from the [v0.4.0 release](https://github.com/shenyusen-data/FrameSprout/releases/tag/v0.4.0), launch it, paste a public repository URL and press Enter. The Windows build is unsigned. Alternatively, install the runner once with `python -m pip install ".[runner]"` from this source directory. Then try

```sh
framesprout https://github.com/ISHANT-KB/vehicle-sales-analysis --open
```

The command prints a local report path and can open `.framesprout/runs/.../report.html`. The default mode downloads a bounded public snapshot and interprets supported operations. It reads small existing CSVs in memory, synthesizes missing inputs, checks table outputs and reports unsupported statements. **Replay never executes the repository's Python or installs its dependencies.** A successful replay covers only supported calculations, never the whole application or the real research result.

The v0.4 report separates three kinds of synthetic comparison:

- **Same-entry perturbations** cover duplicate records, nulls, unmatched join keys, filter boundaries and nearby values. A lead is saved only when a relevant operation and a full-output difference appear, reruns agree, and the same symptom reproduces after reducing to one or two rows.
- **Shared-input entries** compare aligned value counts or grouped aggregates when two supported entries read the same canonical snapshot CSV.
- **Version comparison** can use `--base-archive`, `--base-ref`, or a bounded lookup of the latest calculation change through official read-only GitHub endpoints. Comment-only, documentation and presentation-only changes are skipped. Both versions receive the same synthetic inputs.

These leads are evidence for a human to inspect, not proof of a bug or of behavior on real data. Comparison budgets are 30 seconds and 360 probes per run. Model training, arbitrary libraries and unsupported post-chart work are outside this numerical replay. Use `--no-history` for offline snapshots or when history lookup is unnecessary. Existing snapshot options such as `--archive`, `--entry`, `--ref` and `--synthetic` remain available.

### Trusted local value tests

Remote replay never runs unfamiliar code. For code you wrote or fully reviewed, explicitly add `--trusted` to run it in a fresh working copy. This copy is **not a security sandbox** and retains host and network access. A typical local workflow is:

```sh
framesprout record main.py --trusted
# inspect the generated report.html and complete candidate.json
framesprout pin .framesprout/runs/RUN_ID
framesprout verify --trusted
```

`record` generates reproducible synthetic control and perturbation cases, runs each twice in independent copies, and refuses unstable candidates. `pin` validates the candidate, source and input hashes, then creates a self-contained `framesprout.cases.json`; it never overwrites an existing suite. `verify` checks input fingerprints and schema drift, executes each saved input twice, and compares complete small outputs. Exit code 0 means all values match, 1 means a clear structural or numerical difference, and 2 means unverified due to missing dependencies, timeouts, instability, invalid input fingerprints, a source mismatch between the start and end of execution, or unsupported output. Changes to source since recording are allowed; the report contains baseline and current source fingerprints. These are diagnostic checks, not tamper protection. A pass does not certify source identity or make unreviewed code safe to run.

Use `--samples reviewed-dir` to record reviewed synthetic CSV inputs instead of generated ones. Use repeatable `--key` to name grouping columns, `--ordered` when row order matters such as rankings, and `--atol` for a finite absolute numeric tolerance. The default requires exact values and ignores row order for unordered aggregates. Explicitly list local helper modules with repeatable `--include`; FrameSprout does not install project dependencies. Output budgets are 2,000 rows, 10,000 cells and 384,000 JSON bytes per table. In 0.4.1, CSV output fields are compared as text (including leading zeros and missing-value spellings), while numeric tolerances apply to numeric table values. Empty outputs can be legitimate. Review older suites before upgrading, especially CSV and included-helper outputs; never silently replace a reviewed baseline. See the [regression guide](docs/REGRESSION.md) for Chinese instructions and the [optional read-only Actions template](docs/regression.yml), which is not enabled in this repository. Standard GitHub-hosted public runners are typically free, while private overage, storage or larger runners may cost money.

Version 0.3 replay features remain: parent-relative paths inside the archive, virtual notebook upload names, inferred domain examples, string splitting, indexing, concatenation, grouping and one-hot encoding. The runner includes scikit-learn for bounded synthetic-only train/test split and one random forest fit. Synthetic predictions test pipeline mechanics and provide no evidence of predictive accuracy.

For actual execution from a remote repository, the CLI additionally requires `--trusted`, `--entry` and `--ref` with a reviewed full 40-character commit ID. This stages one entry with synthetic inputs. It has host access. Never enable it on unfamiliar code. See the [repository guide](docs/REPOSITORY.md) for limits, exit codes and examples.

## Try a local example

Use a virtual environment with Python 3.11 or newer. Start in the extracted source directory. Review [the example](examples/shop/main.py) before executing it.

```sh
python -m pip install ".[notebook]"
cd examples/shop
framesprout check main.py --trusted
```

The example ships without either input table. FrameSprout identifies `users.csv` and `orders.csv`, gives both tables matching `user_id` values, generates amounts on both sides of `amount > 100`, and checks the printed group totals. At the default seed, 22 of 30 orders qualify and the printed Series has three rows. The review flags the inferred owner of `city`, which only appears after the merge.

Open `report.html` at the path printed by the CLI. It includes field evidence, previews, individual filter counts and runtime checks. **These are synthetic fixtures. A pass establishes only that the example met the selected assertions. It cannot reproduce the original findings.**

## Use in a repository

Install from the source root with `python -m pip install .` for analysis only, `python -m pip install ".[runner]"` for Python execution, or the notebook extra above for both scripts and notebooks. To install a downloaded wheel with all runtime extras, run `python -m pip install "./framesprout-0.4.x-py3-none-any.whl[runner,notebook]"` after replacing `0.4.x` with the matching release or local candidate file. Install any other reviewed project dependencies in the same environment.

From the working directory normally used by the entry, choose a stage.

| Command | Effect |
| --- | --- |
| `framesprout scan main.py` | Parse the entry and collect a proposed schema, evidence and review questions. |
| `framesprout generate main.py --rows 30 --seed 42` | Also create reproducible CSVs under the run directory. |
| `framesprout check main.py --trusted` | Generate, stage and execute one reviewed entry, track reads and merges, then verify the selected outputs. |
| `framesprout check --trusted --frozen` | Require the approved contract in this working directory. Schema drift stops execution and creates `schema.diff`. |

`scan` and `generate` never import or run the target. A trusted run copies the entry, explicitly included Python helpers and generated fixtures into a fresh working directory. No project CSVs are copied. **This is not a security sandbox. Trusted code still has host and network access.** Use static stages for unfamiliar repositories. The default timeout is 120 seconds. Repeat `--include path/helper.py` as needed. Helper code is staged for execution and is outside the static analysis.

Each run creates a unique `.framesprout/runs/` directory. Ignore `.framesprout/` in Git. It contains local source copies and may contain private identifiers, literals and files produced by trusted code. Review before sharing. The CLI does not call models, send code or install packages during checks. Saved reports omit raw project stdout and stderr.

### Review and freeze

1. Review the provisional assumptions and `contract.proposed.json` after a successful check.
2. Run the exact `framesprout accept` command printed for that run. It only creates a new `framesprout.json`. It rejects changes to the proposal or the checked entry and helpers since the run.
3. Track the reviewed contract in Git. Future checks use it automatically. Use `--frozen` in CI to require its presence.
4. Use an explicit entry and `--draft` to explore changes independently. Rerun with any original hints, helpers and settings needed. Review and merge changes into the tracked file yourself.

Use `--json` for machine-readable results. Exit codes are 0 for success at the selected stage, 1 for drift or failed execution/assertions, and 2 for unresolved questions or invalid requests.

### Answer a question

In [examples/workshops](examples/workshops), `framesprout scan attendance.ipynb` intentionally stops at an implicit merge. Inspect [reviewed.json](examples/workshops/reviewed.json) and run

```sh
framesprout check attendance.ipynb --hints reviewed.json --trusted
```

The hints confirm a key and example categories, and require `summary` to contain at least two rows and the columns `track` and `total_hours`. In [examples/warehouse](examples/warehouse), `framesprout check report.py --trusted` demonstrates parsing dates, renaming a field, deriving totals and verifying `dispatch.csv`.

A reviewed JSON file may contain any of the following sections.

```json
{
  "paths": {"lookup.py:3": "parts.csv"},
  "columns": {"parts.csv": {"quantity": {"type": "integer", "values": [1, 4, 9]}}},
  "joins": [{"left": "parts.csv", "right": "orders.csv", "on": ["part_id"]}],
  "expect": [{"variable": "summary", "min_rows": 1, "columns": ["total"]}]
}
```

Use `paths` only at a reported dynamic read location. The hint stages a file and leaves the program unchanged. Use `joins` for implicit merges only. Types are `integer`, `number`, `boolean`, `string` and `date`. Date fields can include `format`. Each assertion targets a global DataFrame or Series, `@display` for the latest captured display, or `file` for a UTF-8 comma-separated CSV with headers. Explicit `expect` rules replace default output selection.

The optional AI handoff consists of `AI-REVIEW.md` and `review.request.json`. Inspect the packet first, especially internal file and field names. If appropriate, give it to an AI tool you already use. Save only reviewed declarative JSON and explicitly pass `--hints`. The CLI never applies model output automatically.

## Scope and development

The analyzer targets relative CSV paths, common pandas selections, literal comparisons, conjunctions, simple group operations, merges and date parsing. It uses a bounded AST walk, with no general control-flow or inter-module analysis. Unknown transforms may be missed. Separate branches can impose contradictory predicates. A witness is conditional on a compatible candidate set. Counts refer to each generated input condition in isolation. Output assertions and runtime merge counts are reported separately. Use explicit expectations for the meaningful result, especially if the default would check an intermediate variable.

The optional [CI template](docs/framesprout.yml) assumes a reviewed FrameSprout source tree in `tools/framesprout/` and an approved contract at the downstream repository root. Review dependencies and access controls before enabling it. Its execution is limited to `main`. Do not use trusted execution on external contributions.

Run from the source root to develop and test.

```sh
python -m pip install ".[notebook,test]"
python -m pytest -q
python -m ruff check src tests
python -m ruff format --check src tests
```
