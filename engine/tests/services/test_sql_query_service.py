import polars as pl

from caatmaster.services.sql_query_service import SQLQueryService


def test_execute_query_returns_polars_frame():
    svc = SQLQueryService()
    svc.register_dataframe("gl", pl.DataFrame({"je": ["A", "B", "C"], "amt": [5.0, 50.0, 500.0]}))
    out = svc.execute_query("SELECT je FROM gl WHERE amt >= 50 ORDER BY je")
    assert isinstance(out, pl.DataFrame)
    assert out["je"].to_list() == ["B", "C"]
