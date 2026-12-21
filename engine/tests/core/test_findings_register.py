"""Batch 4c: findings register carried across runs."""
import datetime as dt

import pytest

from caatmaster.core import findings_register as fr
from caatmaster.core.project_manager import Project


def F(col, n, ds="d1"):
    return {"dataset": "Journal", "datasetId": ds, "column": col, "count": n, "total": 100, "share": n / 100,
            "step": 1, "op": "x", "hasReport": False}


def test_sync_update_merge_cycle():
    p = Project(name="P")
    s = fr.sync(p, [F("dup_flag", 5), F("outlier_flag", 2)], run_label="r1", when="2027-01-01T10:00:00")
    assert len(s["new"]) == 2
    fr.update(p, "d1::dup_flag", "owner", "AP manager")
    fr.update(p, "d1::dup_flag", "due_date", "2027-01-15")
    fr.update(p, "d1::outlier_flag", "status", "Resolved")
    # Saving again on the same data doesn't reopen it.
    s = fr.sync(p, [F("dup_flag", 5), F("outlier_flag", 2)], run_label="r1b", when="2027-01-01T11:00:00")
    assert s["reopened"] == [] and p.findings_register["d1::outlier_flag"]["status"] == "Resolved"
    # Next run: duplicates still there (fewer), outliers raised again (a different count), a new one.
    s = fr.sync(p, [F("dup_flag", 3), F("outlier_flag", 1), F("gap_flag", 4)], run_label="r2", when="2027-02-01T10:00:00")
    assert s["reopened"] == ["d1::outlier_flag"] and s["new"] == ["d1::gap_flag"]
    e = p.findings_register["d1::outlier_flag"]
    assert e["status"] == "Open" and "Reopened" in e["notes"]
    assert [h["count"] for h in p.findings_register["d1::dup_flag"]["history"]] == [5, 5, 3]
    merged = fr.merge(p, [F("dup_flag", 3)], today=dt.date(2027, 2, 1))
    dup = merged[0]
    assert dup["owner"] == "AP manager" and dup["overdue"] is True
    gone = [m for m in merged if not m["raised"]]
    assert {m["column"] for m in gone} == {"outlier_flag", "gap_flag"}


def test_update_rejects_bad_values():
    p = Project(name="P")
    fr.sync(p, [F("dup_flag", 5)])
    with pytest.raises(ValueError, match="status"):
        fr.update(p, "d1::dup_flag", "status", "Done-ish")
    with pytest.raises(ValueError, match="isn't a date"):
        fr.update(p, "d1::dup_flag", "due_date", "next week")
    with pytest.raises(ValueError, match="can't be edited"):
        fr.update(p, "d1::dup_flag", "last_count", 0)


def test_register_survives_save_and_load(tmp_path):
    import polars as pl
    from caatmaster.core.caat_format import save_caat, load_caat
    from caatmaster.core.project_manager import Dataset
    p = Project(name="P")
    fr.sync(p, [F("dup_flag", 5)])
    fr.update(p, "d1::dup_flag", "response", "Will fix in March")
    path = tmp_path / "p.caat"
    save_caat(p, str(path))
    loaded = load_caat(str(path))
    q = loaded[0] if isinstance(loaded, tuple) else loaded
    assert q.findings_register["d1::dup_flag"]["response"] == "Will fix in March"


def test_loaded_project_steps_see_parameters(tmp_path):
    import polars as pl
    from caatmaster.core.caat_format import save_caat, load_caat
    from caatmaster.core.project_manager import Dataset
    from caatmaster.core.data_processor import TransformationPipeline
    p = Project(name="P")
    p.parameters["performance_materiality"] = 10.0
    df = pl.DataFrame({"a": [1.0, 50.0], "b": [1.0, 1.0]})
    d = Dataset(name="t", dataframe=df)
    d.transformation_pipeline = TransformationPipeline(df)
    p.add_dataset(d)
    d.transformation_pipeline.set_parameters(p.parameters)
    d.transformation_pipeline.add_step("analytical_expectation", {"actual_column": "a", "method": "prior_year",
                                                                  "comparison_columns": ["b"],
                                                                  "threshold_amount": "{{performance_materiality}}"})
    path = tmp_path / "p.caat"
    save_caat(p, str(path))
    q = load_caat(str(path))
    q = q[0] if isinstance(q, tuple) else q
    out = q.list_datasets()[0].get_current_dataframe()
    assert out["ap_exceeds_threshold"].to_list() == [False, True]

    from caatmaster.services.report_data import step_checks
    q2 = load_caat(str(path))
    q2 = q2[0] if isinstance(q2, tuple) else q2
    assert any(c["name"].startswith("Differences within threshold") for c in step_checks(q2.list_datasets()[0]))
