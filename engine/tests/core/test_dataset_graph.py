"""Derived datasets recompute from their parents: refresh order, all-or-
nothing updates, staleness, snapshots, and rebuilding on load."""
import polars as pl
import pytest

from caatmaster.core import dataset_graph as g
from caatmaster.core.caat_format import load_caat, save_caat
from caatmaster.core.data_processor import TransformationPipeline
from caatmaster.core.project_manager import Dataset, Project, file_fingerprint
from caatmaster.core.safe_import import safe_read
from caatmaster.services.operation_forms import run


def _input(p, name, path):
    r = safe_read(str(path))
    ds = Dataset(name=name, dataframe=r.frame, source_file_path=str(path))
    ds.fingerprint = file_fingerprint(str(path), r.frame)
    ds.import_report = r.report.to_dict()
    ds.set_pipeline(TransformationPipeline(r.frame))
    p.add_dataset(ds)
    return ds


def _derived(p, name, parents, op, params, output=None):
    """Make a derived dataset the way the app does: run the recipe now."""
    def frame_of(name_):
        return next(d for d in p.list_datasets() if d.name == name_).get_current_dataframe()
    first = p.datasets[parents[0]].get_current_dataframe()
    if op == "duplicate":
        df = first
    elif op == "sql_query":
        df = g.run_recipe(p, Dataset(name=name, source_dataset_ids=parents, source_operation=op, source_params=params),
                          lambda i: p.datasets[i].get_current_dataframe())
    else:
        out, extra = run(op, {k: v for k, v in params.items() if k != g.DATASET_REFS}, first, dataset_frame=frame_of)
        df = dict((str(n), d) for n, d in extra)[output] if output is not None else out
    ds = Dataset(name=name, dataframe=df, source_dataset_ids=parents, source_operation=op,
                 source_params=params, source_output=output)
    ds.set_pipeline(TransformationPipeline(df))
    p.add_dataset(ds)
    g.mark_built(p, ds)
    return ds


@pytest.fixture
def graph(tmp_path):
    gl_path = tmp_path / "gl.csv"
    gl_path.write_text("je,vendor,region,amount\n1,V1,North,100\n2,V2,South,250\n3,V1,North,75\n4,V3,East,40\n")
    vend_path = tmp_path / "vendors.csv"
    vend_path.write_text("vendor,vendor_name\nV1,Acme\nV2,Bolt\nV3,Crane\n")
    p = Project(name="graph")
    gl = _input(p, "GL", gl_path)
    gl.transformation_pipeline.add_step("filter_rows", {"column": "amount", "operator": ">", "value": "50"})
    vendors = _input(p, "Vendors", vend_path)
    joined = _derived(p, "GL with names", [gl.id, vendors.id], "join_datasets",
                      {"right_dataset": "Vendors", "left_key": "vendor", "right_key": "vendor", "join_type": "left",
                       g.DATASET_REFS: {"Vendors": vendors.id}})
    summary = _derived(p, "By vendor", [joined.id], "group_summary",
                       {"group_columns": ["vendor_name"], "value_column": "amount", "aggregations": ["sum"]})
    summary.transformation_pipeline.add_step("sql_query", {"query": "SELECT * FROM df ORDER BY vendor_name"})
    big = _derived(p, "Big ones", [joined.id], "sql_query",
                   {"query": "SELECT je, amount FROM gl_with_names WHERE amount > 90 ORDER BY je",
                    "tables": {"gl_with_names": joined.id}})
    north = _derived(p, "GL_North", [gl.id], "split_sheet", {"column": "region"}, output="North")
    copy = _derived(p, "GL copy", [gl.id], "duplicate", {})
    return p, gl_path, vend_path


def _names(p):
    return {d.name: d for d in p.list_datasets()}


def test_topological_order_and_depth(graph):
    p, *_ = graph
    order = [d.name for d in g.topological_order(p)]
    assert order.index("GL") < order.index("GL with names") < order.index("By vendor")
    assert order.index("Vendors") < order.index("GL with names") < order.index("Big ones")
    depth = {p.datasets[i].name: d for i, d in g.depth_map(p).items()}
    assert depth == {"GL": 0, "Vendors": 0, "GL with names": 1, "By vendor": 2, "Big ones": 2,
                     "GL_North": 1, "GL copy": 1}
    assert {d.name for d in g.stale_datasets(p)} == set()


def test_refresh_rebuilds_everything_downstream(graph):
    p, gl_path, _ = graph
    gl_path.write_text("je,vendor,region,amount\n1,V1,North,100\n2,V2,South,250\n3,V1,North,75\n"
                       "4,V3,East,40\n5,V3,North,500\n")
    res = g.refresh(p, [_names(p)["GL"].id])
    assert res.ok, res.error
    by = {i.name: i for i in res.items}
    assert by["GL"].action == "reread"
    assert {n for n, i in by.items() if i.action == "recomputed"} == {"GL with names", "By vendor", "Big ones",
                                                                       "GL_North", "GL copy"}
    n = _names(p)
    assert n["GL"].get_current_dataframe()["je"].to_list() == [1, 2, 3, 5]
    assert n["GL with names"].get_current_dataframe().sort("je")["vendor_name"].to_list() == ["Acme", "Bolt", "Acme", "Crane"]
    s = n["By vendor"].get_current_dataframe()
    assert dict(zip(s["vendor_name"], s["amount_sum"])) == {"Acme": 175, "Bolt": 250, "Crane": 500}
    assert n["Big ones"].get_current_dataframe()["je"].to_list() == [1, 2, 5]
    assert n["GL_North"].get_current_dataframe()["je"].to_list() == [1, 3, 5]
    assert n["GL copy"].get_current_dataframe().equals(n["GL"].get_current_dataframe())
    assert g.stale_datasets(p) == []
    assert "re-read 1 source file" in res.summary() and "rebuilt 5 datasets" in res.summary()


def test_failure_changes_nothing_and_names_the_step(graph):
    p, gl_path, _ = graph
    n = _names(p)
    before = {d.name: d.get_current_dataframe() for d in p.list_datasets()}
    # The GL file loses the column the join needs.
    gl_path.write_text("je,supplier,region,amount\n1,V1,North,100\n")
    res = g.refresh(p, [n["GL"].id])
    assert not res.ok and res.failed_dataset == "GL with names"
    assert "Nothing was changed" in res.summary()
    for d in p.list_datasets():
        assert d.get_current_dataframe().equals(before[d.name]), d.name

    # A step that fails names the dataset and the step.
    gl_path.write_text("je,vendor,region,amount\n1,V1,North,100\n")
    from caatmaster.core.data_processor import TransformationStep
    n["By vendor"].transformation_pipeline.steps.append(
        TransformationStep("sql_query", {"query": "SELECT missing_column FROM df"}, 2))
    res = g.refresh(p, [n["GL"].id])
    assert not res.ok and res.failed_dataset == "By vendor" and res.failed_step == 2
    assert "step 2" in res.error
    assert n["GL"].get_current_dataframe().equals(before["GL"])


def test_bad_source_file_stops_the_refresh(graph):
    p, gl_path, _ = graph
    gl_path.write_text('je,vendor,region,amount\n1,V1,North,100\n2,"V2,South,250\n')
    res = g.refresh(p, [_names(p)["GL"].id])
    assert not res.ok and "1 rejected" in res.error and res.failed_dataset == "GL"


def test_stale_after_parent_step_changes(graph):
    p, *_ = graph
    n = _names(p)
    n["GL"].transformation_pipeline.add_step("filter_rows", {"column": "region", "operator": "==", "value": "North"})
    stale = [d.name for d in g.stale_datasets(p)]
    assert set(stale) == {"GL with names", "By vendor", "Big ones", "GL_North", "GL copy"}
    res = g.refresh(p, [d.id for d in g.stale_datasets(p)], reread=False)
    assert res.ok, res.error
    assert g.stale_datasets(p) == []
    assert n["GL copy"].get_current_dataframe()["je"].to_list() == [1, 3]
    with pytest.raises(KeyError):
        dict(zip(*[n["By vendor"].get_current_dataframe()[c] for c in ("vendor_name", "amount_sum")]))["Bolt"]


def test_snapshots_are_kept(graph):
    p, gl_path, _ = graph
    n = _names(p)
    n["GL copy"].set_recipe_kind("snapshot")
    frozen = n["GL copy"].get_current_dataframe()
    gl_path.write_text("je,vendor,region,amount\n9,V1,North,900\n")
    res = g.refresh(p, [n["GL"].id])
    assert res.ok, res.error
    assert n["GL copy"].get_current_dataframe().equals(frozen)
    assert {i.name: i.action for i in res.items}["GL copy"] == "kept"
    ai = Dataset(name="AI picks", dataframe=frozen, source_dataset_ids=[n["GL"].id], source_operation="ai_agent",
                 source_params={})
    assert ai.recipe_kind() == "snapshot"


def test_cycles_are_reported(graph):
    p, *_ = graph
    n = _names(p)
    n["GL"].source_dataset_ids = [n["GL copy"].id]
    n["GL"].set_recipe_kind("derived")
    with pytest.raises(g.GraphError, match="loop"):
        g.topological_order(p)
    assert not g.refresh(p).ok


def test_recipes_survive_save_and_rebuild_without_cache(graph, tmp_path):
    import zipfile
    p, *_ = graph
    path = tmp_path / "g.caat"
    save_caat(p, str(path))
    back = load_caat(str(path))
    assert {d.name: d.recipe_kind() for d in back.list_datasets()}["By vendor"] == "derived"
    assert g.stale_datasets(back) == []

    # Strip the cache: derived datasets are rebuilt from their parents on open.
    bare = tmp_path / "bare.caat"
    with zipfile.ZipFile(path) as src, zipfile.ZipFile(bare, "w") as dst:
        for item in src.infolist():
            if not item.filename.startswith("cache/"):
                dst.writestr(item, src.read(item.filename))
    rebuilt = load_caat(str(bare))
    for d in p.list_datasets():
        got = _names(rebuilt)[d.name].get_current_dataframe()
        assert got.equals(d.get_current_dataframe()), d.name
