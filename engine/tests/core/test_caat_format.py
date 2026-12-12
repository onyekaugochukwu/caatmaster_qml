"""The .caat project format (format 2), format 1 upgrade, atomic saves,
workflow export and stable row keys."""
import json
import zipfile
from pathlib import Path

import polars as pl
import pytest

from caatmaster.core import caat_format
from caatmaster.core.caat_format import (
    CaatFormatError, load_caat, load_workflow, peek_caat_metadata, save_caat, save_workflow,
)
from caatmaster.core.data_processor import TransformationPipeline
from caatmaster.core.project_manager import Dataset, Project, file_fingerprint
from caatmaster.core.row_keys import row_keys, with_row_keys


def _ds(name, df, **kw):
    ds = Dataset(name=name, dataframe=df, **kw)
    ds.set_pipeline(TransformationPipeline(df))
    return ds


@pytest.fixture
def project(tmp_path):
    gl_file = tmp_path / "GL jan.csv"
    gl = pl.DataFrame({"name": ["a", "b", "c"], "amount": [1.25, 2.5, 3.75]})
    gl.write_csv(gl_file)

    p = Project(name="FY26 audit", client_name="Acme")
    p.parameters = {"materiality": 25000}

    src = _ds("GL Journal", gl, source_file_path=str(gl_file))
    src.fingerprint = file_fingerprint(str(gl_file), gl)
    src.transformation_pipeline.add_step("text_uppercase", {"column": "name", "output_col": "name_up"})
    src.rejected_rows = pl.DataFrame({"line": [7], "raw": ['x,"oops'], "reason": ["unclosed quote"]})
    p.add_dataset(src)

    summary = _ds("GL summary", pl.DataFrame({"total": [7.5]}),
                  source_dataset_ids=[src.id], source_operation="group_summary",
                  source_params={"group_by": [], "agg": "sum"})
    p.add_dataset(summary)

    ai = _ds("AI picks", gl.head(1), source_dataset_ids=[src.id], source_operation="ai_agent")
    p.add_dataset(ai)

    p.preserved_entries = {"runs/2026-12-01T10-00-00/manifest.json": b'{"status": "clean"}'}
    return p


def test_round_trip(project, tmp_path):
    path = tmp_path / "audit.caat"
    src_id = next(d.id for d in project.list_datasets() if d.name == "GL Journal")
    save_caat(project, str(path), author="tester", active_dataset_id=src_id)

    back = load_caat(str(path))
    assert back.name == "FY26 audit" and back.parameters == {"materiality": 25000}
    assert back.last_active_dataset_id == src_id
    by_name = {d.name: d for d in back.list_datasets()}
    assert set(by_name) == {"GL Journal", "GL summary", "AI picks"}

    for d in project.list_datasets():
        assert by_name[d.name].get_current_dataframe().equals(d.get_current_dataframe())

    gl = by_name["GL Journal"]
    assert gl.recipe_kind() == "input" and gl.input_slot == "GL_Journal"
    assert gl.fingerprint["sha256"] and gl.fingerprint["rows_loaded"] == 3
    assert gl.rejected_rows.height == 1
    assert "name_up" in gl.get_current_dataframe().columns

    summary = by_name["GL summary"]
    assert summary.recipe_kind() == "derived"
    assert summary.source_dataset_ids == [src_id]
    assert summary.source_params == {"group_by": [], "agg": "sum"}

    assert by_name["AI picks"].recipe_kind() == "snapshot"
    assert back.preserved_entries == project.preserved_entries


def test_layout(project, tmp_path):
    path = tmp_path / "audit.caat"
    save_caat(project, str(path))
    with zipfile.ZipFile(path) as zf:
        names = set(zf.namelist())
        manifest = json.loads(zf.read("manifest.json"))
        infos = {i.filename: i for i in zf.infolist()}
    ids = {d.name: d.id for d in project.list_datasets()}
    assert manifest["format_version"] == 2 and manifest["kind"] == "project"
    assert manifest["engine_version"]
    assert {"project.json", "graph.json", "ui_state.json", "inputs/GL_Journal.json",
            "data/GL_Journal.parquet", "data/GL_Journal.rejects.parquet",
            f"cache/{ids['GL summary']}.parquet", f"data/snapshots/{ids['AI picks']}.parquet",
            "runs/2026-12-01T10-00-00/manifest.json"} <= names
    # Parquet is already compressed, so it is stored as is.
    assert infos["data/GL_Journal.parquet"].compress_type == zipfile.ZIP_STORED
    assert peek_caat_metadata(str(path))["dataset_count"] == 3


def test_slot_survives_rename(project, tmp_path):
    path = tmp_path / "audit.caat"
    save_caat(project, str(path))
    back = load_caat(str(path))
    gl = next(d for d in back.list_datasets() if d.name == "GL Journal")
    gl.name = "General ledger"
    save_caat(back, str(path))
    again = load_caat(str(path))
    assert next(d for d in again.list_datasets() if d.name == "General ledger").input_slot == "GL_Journal"


def test_failed_save_keeps_previous_file(project, tmp_path, monkeypatch):
    path = tmp_path / "audit.caat"
    save_caat(project, str(path))
    before = path.read_bytes()

    calls = {"n": 0}
    real = pl.DataFrame.write_parquet

    def failing(self, *a, **kw):
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError("disk full")
        return real(self, *a, **kw)

    monkeypatch.setattr(pl.DataFrame, "write_parquet", failing)
    with pytest.raises(OSError):
        save_caat(project, str(path))
    assert path.read_bytes() == before
    assert [p.name for p in tmp_path.iterdir() if p.suffix == ".saving"] == []
    load_caat(str(path))


def _write_v1(path: Path):
    src_df = pl.DataFrame({"x": [1, 2, 3]})
    joined_df = pl.DataFrame({"x": [1], "y": ["a"]})
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("manifest.json", json.dumps({"format_version": 1, "app_version": "1.0.0", "project_id": "p1"}))
        zf.writestr("project.json", json.dumps({"id": "p1", "name": "Old project", "parameters": {"m": 1}}))
        for ds_id, name, df, op in (("d1", "Vendors", src_df, None), ("d2", "Vendors joined", joined_df, "join")):
            buf = path.parent / f"{ds_id}.parquet"
            df.write_parquet(buf)
            zf.write(buf, f"datasets/{ds_id}/source.parquet")
            meta = {"id": ds_id, "name": name, "metadata": {}, "pipeline": {"steps": [], "column_tracking": {}},
                    "source_file_path": "C:/Users/someone/vendors.csv" if op is None else None,
                    "source_dataset_ids": ["d1"] if op else [], "source_operation": op}
            zf.writestr(f"datasets/{ds_id}/steps.json", json.dumps(meta))
        zf.writestr("relationships.json", json.dumps({"joins": [], "appends": []}))
        zf.writestr("ui_state.json", json.dumps({"last_active_dataset_id": "d2"}))


def test_format_1_upgrades(tmp_path):
    old = tmp_path / "old.caat"
    _write_v1(old)
    project = load_caat(str(old))
    assert project.loaded_format_version == 1
    vendors, joined = project.get_dataset("d1"), project.get_dataset("d2")
    assert vendors.recipe_kind() == "input" and vendors.input_slot == "Vendors"
    assert vendors.source_file_path == "C:/Users/someone/vendors.csv"
    # Format 1 never recorded how a derived dataset was made.
    assert joined.recipe_kind() == "snapshot" and joined.source_dataset_ids == ["d1"]
    assert project.last_active_dataset_id == "d2"

    new = tmp_path / "new.caat"
    save_caat(project, str(new))
    again = load_caat(str(new))
    assert again.loaded_format_version == 2
    assert again.get_dataset("d2").recipe_kind() == "snapshot"
    assert again.get_dataset("d2").get_current_dataframe().equals(joined.get_current_dataframe())


def test_rejects_newer_format_and_workflows(tmp_path):
    newer = tmp_path / "newer.caat"
    with zipfile.ZipFile(newer, "w") as zf:
        zf.writestr("manifest.json", json.dumps({"format_version": 99}))
        zf.writestr("project.json", json.dumps({"name": "x"}))
    with pytest.raises(CaatFormatError, match="newer version"):
        load_caat(str(newer))

    not_zip = tmp_path / "broken.caat"
    not_zip.write_text("hello")
    with pytest.raises(CaatFormatError):
        load_caat(str(not_zip))


def test_workflow_export(project, tmp_path):
    flow = tmp_path / "GL monthly.caatflow"
    save_workflow(project, str(flow), author="tester")
    text = flow.read_text()
    doc = load_workflow(str(flow))
    assert doc["manifest"]["kind"] == "workflow"
    assert doc["project"]["parameters"] == {"materiality": 25000}
    assert set(doc["inputs"]) == {"GL_Journal"}
    gl = doc["inputs"]["GL_Journal"]
    assert gl["expected_columns"] == {"name": "String", "amount": "Float64"}
    assert gl["source"] == {"file_name": "GL jan.csv", "sheet": None}
    # No data and no machine-specific paths in a workflow.
    assert str(tmp_path) not in text and "sha256" not in text
    kinds = {n["name"]: n["kind"] for n in doc["graph"]["datasets"]}
    assert kinds == {"GL Journal": "input", "GL summary": "derived", "AI picks": "snapshot"}

    with pytest.raises(CaatFormatError, match="not a workflow"):
        path = tmp_path / "x.caatflow"
        path.write_text(json.dumps({"manifest": {"kind": "project"}}))
        load_workflow(str(path))


def test_row_keys_are_stable():
    df = pl.DataFrame({"id": [1, 2, 1, 3], "memo": ["a", None, "a", ""]})
    keys = row_keys(df).to_list()
    assert keys[2] == keys[0] + "#1"            # repeat of row 0
    assert len(set(keys)) == 4
    assert all(len(k.split("#")[0]) == 16 for k in keys)
    assert row_keys(df).to_list() == keys       # deterministic

    # Reordering keeps each row's key; null and "" are different values.
    reordered = df[[3, 1, 0, 2]]
    assert row_keys(reordered).to_list() == [keys[3], keys[1], keys[0], keys[2]]
    null_vs_empty = row_keys(pl.DataFrame({"memo": [None, ""]})).to_list()
    assert null_vs_empty[0] != null_vs_empty[1]

    only_id = row_keys(df, ["id"]).to_list()
    assert only_id[0] != only_id[2] and only_id[2].endswith("#1")
    assert with_row_keys(df).columns[0] == "row_key"
    with pytest.raises(KeyError):
        row_keys(df, ["nope"])
