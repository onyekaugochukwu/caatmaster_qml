# Running CaatMaster without anyone at the keyboard

A **workflow** (`.caatflow`) is a project's recipe without its data: the
input slots and their data contracts, parameters, every dataset's steps,
which outputs to write, the pass/fail rules and whether AI may be used.
`caatmaster run` fills the slots with this period's files and runs it.

```
caatmaster run vendor_payments/vendor_payments.caatflow \
    --input Payments=vendor_payments/data/payments_2026_12.csv \
    --input Vendors=vendor_payments/data/vendor_master.csv \
    --out runs/2026-12
```

| Exit code | Meaning | What an orchestrator should do |
|---|---|---|
| 0 | Clean: every input loaded under its contract; no findings over the limits | carry on |
| 1 | Findings: the run completed, findings exceed the workflow's limits | send to a reviewer |
| 2 | Failed: an input couldn't be read safely, a contract wasn't met, a step failed | stop; nothing downstream uses the output |

Every run writes `run.json` (even a failed one): engine and workflow
versions, each input's SHA-256 and record counts (in file, loaded,
rejected), contract checks, parameters, rows in and out of every step,
findings against their limits, and the outputs written. With the default
outputs it also writes the project (`.caat`), `report.html`,
`findings.xlsx` and a CSV of the rows behind each finding.

## Giving it the files

- `--input SLOT=FILE` for each slot, or
- environment variables `CAATMASTER_INPUT_<SLOT>=FILE`, or
- `--input-dir DIR`: each slot takes the newest file in `DIR` matching its
  pattern (for the example, `payments_2026_*.csv` and `vendor_master*.csv`).

Parameters: `--param approval_limit=30000000` or
`CAATMASTER_PARAM_approval_limit=30000000`.

AI: steps that call a language model run only when the workflow allows it
(or `--allow-ai`), using `CAATMASTER_AI_PROVIDER` and
`CAATMASTER_AI_API_KEY`, up to the workflow's call limit.

## The example: vendor payments, monthly

`vendor_payments/` has a workflow and three months of data:

| File | Result |
|---|---|
| `payments_2026_11.csv` | exit 0: 400 records, all loaded, nothing flagged |
| `payments_2026_12.csv` | exit 1: two payments made twice (4 rows), one paid to a bank account not on the vendor master |
| `payments_2026_12_bad_export.csv` | exit 2: the export was cut off mid-quote; "line 424: unclosed quote" |

`make_example.py` rebuilds the data and the workflow.

## Where to run it

| Where | Example |
|---|---|
| Windows Task Scheduler | [`orchestrators/windows/run_vendor_payments.cmd`](orchestrators/windows/run_vendor_payments.cmd) (uses the installed `caatmaster` command) |
| Airflow | [`orchestrators/airflow/caatmaster_vendor_payments.py`](orchestrators/airflow/caatmaster_vendor_payments.py) (clean → publish, findings → review, failed → task fails) |
| Dagster | [`orchestrators/dagster/caatmaster_assets.py`](orchestrators/dagster/caatmaster_assets.py) (an asset with "every record loaded" and "findings within limits" checks) |
| Kestra | [`orchestrators/kestra/caatmaster_vendor_payments.yml`](orchestrators/kestra/caatmaster_vendor_payments.yml) (runs the container) |
| Docker | `docker run --rm -v "$PWD:/work" ghcr.io/onyekaugochukwu/caatmaster run flow.caatflow --input-dir data --out out` |
| Python | `from caatmaster import run_workflow; result = run_workflow("flow.caatflow", inputs={...})` |

To make a workflow from a project: `caatmaster export-workflow project.caat`.
To check a single file before using it: `caatmaster inspect file.csv`.
