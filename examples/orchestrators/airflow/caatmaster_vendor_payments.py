"""Airflow: run the vendor payments workflow every month.

Needs `pip install caatmaster` (or the GitHub release wheel) on the workers.
To run in a container instead, swap the PythonOperator for a
KubernetesPodOperator or DockerOperator with image
ghcr.io/onyekaugochukwu/caatmaster and the same `caatmaster run` arguments;
the exit codes mean the same thing.

The run's three outcomes are kept apart, so a failed import is never
mistaken for "findings":
    exit 0  clean                  -> the DAG continues to `publish`
    exit 1  findings over limits   -> `request_review` (a person signs off)
    exit 2  failed                 -> the task fails; nothing downstream runs
"""
from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

from airflow import DAG
from airflow.exceptions import AirflowFailException
from airflow.operators.empty import EmptyOperator
from airflow.operators.python import BranchPythonOperator, PythonOperator

WORKFLOW = os.environ.get("CAATMASTER_WORKFLOW", "/opt/caatmaster/workflows/vendor_payments.caatflow")
DROP = Path(os.environ.get("CAATMASTER_INPUT_DIR", "/data/finance/drop"))   # where the month's exports land
RUNS = Path(os.environ.get("CAATMASTER_RUNS", "/data/finance/caatmaster-runs"))


def run_caatmaster(ds_nodash: str, **context):
    from caatmaster import run_workflow
    period = ds_nodash[:6]                                  # e.g. 202612
    result = run_workflow(
        WORKFLOW,
        inputs={"Payments": str(DROP / f"payments_{period[:4]}_{period[4:]}.csv"),
                "Vendors": str(DROP / "vendor_master.csv")},
        params={"approval_limit": 25_000_000},
        out_dir=RUNS / period,
        log=print,
    )
    m = result.manifest
    if result.exit_code == 2:
        raise AirflowFailException(f"CaatMaster run failed: {m['run']['message']} (see {result.out_dir}/run.json)")
    # Small, useful facts for the UI; the full manifest stays in run.json.
    return {"exit_code": result.exit_code, "out_dir": str(result.out_dir),
            "inputs": {k: v.get("statement") for k, v in m["inputs"].items()},
            "findings_over_limit": [f for f in m["findings"] if f["over_limit"]]}


def choose_next(ti, **context):
    res = ti.xcom_pull(task_ids="run_caatmaster")
    return "request_review" if res["exit_code"] == 1 else "publish"


with DAG(
    dag_id="caatmaster_vendor_payments",
    start_date=datetime(2026, 1, 1),
    schedule="0 6 3 * *",          # 06:00 on the 3rd of each month
    catchup=False,
    tags=["audit", "caatmaster"],
) as dag:
    run = PythonOperator(task_id="run_caatmaster", python_callable=run_caatmaster)
    branch = BranchPythonOperator(task_id="clean_or_findings", python_callable=choose_next)
    review = EmptyOperator(task_id="request_review")   # e.g. email the reviewer the report link
    publish = EmptyOperator(task_id="publish")
    run >> branch >> [review, publish]
