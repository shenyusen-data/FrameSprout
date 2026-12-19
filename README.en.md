# FrameSprout

Generate small CSV fixtures for a pandas project whose data cannot ship with the code. Follow the evidence back to a script line or a notebook cell, run an example against related tables, and keep a reviewed contract in Git.

[中文](README.md) · [Examples](examples) · [Test evidence](docs/TESTING.md) · [Optional Actions template](docs/framesprout.yml)

## 0.2.0 · Start with a GitHub URL

On Windows, launch the separately distributed `FrameSprout.exe`, paste a public repository URL and press Enter. Alternatively, install the runner once with `python -m pip install ".[runner]"` from this source directory. Then try

```sh
framesprout https://github.com/shenyusen-data/FrameSprout --open
```

The default mode downloads a bounded public snapshot and interprets supported pandas operations. It reads small existing CSVs in memory, synthesizes missing inputs, checks table outputs and reports unsupported statements. **Replay never executes the repository's Python or installs its dependencies.** A successful replay covers the supported tabular path only.

Use `framesprout repo --archive repo.zip` offline, `--entry folder/main.py` to select a file, `--ref v0.1.0` to pin a revision, or `--synthetic` to replace existing tables too. The desktop app stores reports under `~/FrameSprout/.framesprout/runs/`. The CLI uses `.framesprout/runs/` in the current working directory.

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

Install from the source root with `python -m pip install .` for analysis only, `python -m pip install ".[runner]"` for Python execution, or the notebook extra above for both scripts and notebooks. A local wheel also works with `python -m pip install "./framesprout-0.1.0-py3-none-any.whl[notebook]"` from its directory. Install any other reviewed project dependencies in the same environment.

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
