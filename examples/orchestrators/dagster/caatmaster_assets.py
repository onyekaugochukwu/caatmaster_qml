"""Dagster: the monthly vendor payments run as an asset, with checks.

Needs `pip install caatmaster dagster`. Load with
`dagster dev -f caatmaster_assets.py`.

The asset materialises the run folder; its metadata carries the
completeness of every input and the findings. Two asset checks make the
audit-relevant facts visible in the Dagster UI:
  - every_record_loaded: fails if any input had rejected rows
  - findings_within_limits: warns when findings exceed the workflow's limits
A failed run (exit 2) fails the asset itself, so nothing downstream uses it.
"""
from __future__ import annotations

import os
from pathlib import Path

from dagster import (AssetCheckResult, AssetCheckSeverity, Definitions, Failure, MetadataValue, Output,
                     asset, asset_check)

WORKFLOW = os.environ.get("CAATMASTER_WORKFLOW", "/opt/caatmaster/workflows/vendor_payments.caatflow")
DROP = Path(os.environ.get("CAATMASTER_INPUT_DIR", "/data/finance/drop"))
RUNS = Path(os.environ.get("CAATMASTER_RUNS", "/data/finance/caatmaster-runs"))


@asset(description="CaatMaster vendor payments run for the latest month")
def vendor_payments_run(context):
    from caatmaster import run_workflow
    result = run_workflow(WORKFLOW, input_dir=DROP, out_dir=RUNS / context.run_id[:8], log=context.log.info)
    m = result.manifest
    if result.exit_code == 2:
        raise Failure(description=m["run"]["message"],
                      metadata={"run.json": MetadataValue.path(str(result.out_dir / "run.json"))})
    meta = {
        "status": m["run"]["status"],
        "run.json": MetadataValue.path(str(result.out_dir / "run.json")),
        "report": MetadataValue.path(str(result.out_dir / m["outputs"].get("report", ""))),
        "findings over limit": sum(1 for f in m["findings"] if f["over_limit"]),
    }
    for slot, i in m["inputs"].items():
        meta[f"{slot} completeness"] = i.get("statement", "")
        meta[f"{slot} sha256"] = i.get("sha256", "")
    return Output(m, metadata=meta)


@asset_check(asset=vendor_payments_run, blocking=True)
def every_record_loaded(vendor_payments_run):
    rejected = {s: i.get("rows_rejected", 0) for s, i in vendor_payments_run["inputs"].items()}
    return AssetCheckResult(passed=not any(rejected.values()), metadata={"rejected rows": str(rejected)})


@asset_check(asset=vendor_payments_run)
def findings_within_limits(vendor_payments_run):
    over = [f for f in vendor_payments_run["findings"] if f["over_limit"]]
    return AssetCheckResult(
        passed=not over, severity=AssetCheckSeverity.WARN,
        metadata={"over limit": "; ".join(f"{f['finding']} in {f['dataset']}: {f['count']}" for f in over) or "none"})


defs = Definitions(assets=[vendor_payments_run], asset_checks=[every_record_loaded, findings_within_limits])
