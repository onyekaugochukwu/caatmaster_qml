"""Safe import: every record is loaded or rejected with its line number,
never dropped or blanked. A corpus of deliberately broken files."""
import datetime as dt
import json

import polars as pl
import pytest

from caatmaster.core.safe_import import (
    ImportReport, SafeImportError, read_delimited, safe_read,
)


def write(tmp_path, name, text, encoding="utf-8", newline="\n"):
    p = tmp_path / name
    p.write_bytes(text.replace("\n", newline).encode(encoding))
    return str(p)


def rejects_by_line(r):
    return {row["line"]: row["reason"] for row in r.rejects.to_dicts()}


def test_clean_file_types_and_counts(tmp_path):
    path = write(tmp_path, "gl.csv",
                 "id,account,amount,posted,approved,memo\n"
                 "1,0748454207,100.50,2026-01-03,true,Rent\n"
                 "2,0114139017,-20,2026-02-28,false,\n"
                 "3,1234567890,3.25,2026-03-31,TRUE,Fees\n")
    r = safe_read(path)
    rep = r.report
    assert (rep.records_in_file, rep.rows_loaded, rep.rows_rejected) == (3, 3, 0)
    assert rep.reconciles and r.passes()
    assert rep.delimiter == "," and rep.encoding == "utf-8" and rep.has_header
    assert r.frame.schema == {"id": pl.Utf8, "account": pl.Utf8, "amount": pl.Float64,
                              "posted": pl.Date, "approved": pl.Boolean, "memo": pl.Utf8}
    # Leading zeros are kept: bank accounts are text, not numbers.
    assert r.frame["account"].to_list()[0] == "0748454207"
    assert "leading zeros" in rep.columns["account"]["note"]
    assert rep.statement() == "3 records in file · 3 loaded · 0 rejected"


def test_unclosed_quote_does_not_swallow_the_rest(tmp_path):
    path = write(tmp_path, "unclosed.csv",
                 'id,name,amount\n1,a,10\n2,"broken,20\n3,c,30\n4,"d",40\n5,e,50\n')
    r = safe_read(path)
    assert (r.report.records_in_file, r.report.rows_loaded, r.report.rows_rejected) == (5, 4, 1)
    assert rejects_by_line(r) == {3: "unclosed quote"}
    assert r.frame["id"].to_list() == ["1", "3", "4", "5"]
    assert r.rejects["raw"][0] == '2,"broken,20'
    assert not r.passes() and r.passes(tolerance=1)


def test_ragged_rows_are_rejected_with_line_numbers(tmp_path):
    path = write(tmp_path, "ragged.csv", "a,b,c\n1,2,3\n4,5\n6,7,8,9\n10,11,12\n")
    r = safe_read(path)
    assert rejects_by_line(r) == {3: "has 2 values, expected 3", 4: "has 4 values, expected 3"}
    assert r.frame["a"].to_list() == [1, 10]
    assert r.report.reconciles


def test_stray_quote_inside_a_value(tmp_path):
    path = write(tmp_path, "stray.csv", 'item,size\npipe,5" long\nbolt,"2"" head"\n')
    r = safe_read(path)
    assert list(rejects_by_line(r)) == [2]
    assert "quote" in rejects_by_line(r)[2]
    assert r.frame["size"].to_list() == ['2" head']


def test_line_breaks_inside_quoted_values(tmp_path):
    path = write(tmp_path, "multi.csv",
                 'id,memo,amount\n1,"first line\nsecond line",10\n2,plain,20\n3,"a ""quoted"" word\n\nafter blank",30\n4,x\n')
    r = safe_read(path)
    assert r.frame["memo"].to_list() == ["first line\nsecond line", "plain", 'a "quoted" word\n\nafter blank']
    assert r.report.multiline_records == 2
    # Line numbers stay physical: the ragged row is on line 8.
    assert rejects_by_line(r) == {8: "has 2 values, expected 3"}
    assert r.report.reconciles


def test_crlf_with_embedded_line_break(tmp_path):
    path = write(tmp_path, "crlf.csv", 'id,memo\n1,"two\nlines"\n2,end\n', newline="\r\n")
    r = safe_read(path)
    assert r.report.line_ending == "CRLF"
    assert r.frame["memo"].to_list() == ["two\r\nlines", "end"]
    assert r.frame["id"].to_list() == ["1", "2"]


def test_utf8_bom_and_windows_1252_and_utf16(tmp_path):
    bom = tmp_path / "bom.csv"
    bom.write_bytes(b"\xef\xbb\xbfname,amount\nCaf\xc3\xa9,1\n")
    r = safe_read(str(bom))
    assert r.frame.columns == ["name", "amount"] and r.frame["name"][0] == "Café"

    win = tmp_path / "win.csv"
    win.write_bytes("name,amount\nCafé,1\nNaïve,2\n".encode("cp1252"))
    r = safe_read(str(win))
    assert r.report.encoding == "cp1252" and "Windows-1252" in r.report.encoding_note
    assert r.frame["name"].to_list() == ["Café", "Naïve"]

    u16 = tmp_path / "u16.csv"
    u16.write_bytes("name;amount\nÉté;1\n".encode("utf-16"))
    r = safe_read(str(u16))
    assert r.frame["name"][0] == "Été" and r.report.delimiter == ";"


def test_wrong_encoding_is_an_error_not_replacement_characters(tmp_path):
    p = tmp_path / "bad.csv"
    p.write_bytes(b"name\nok\nCaf\xe9\n")
    with pytest.raises(SafeImportError, match="line 3"):
        read_delimited(str(p), encoding="utf-8")


def test_formatted_numbers_and_dates(tmp_path):
    path = write(tmp_path, "fmt.csv",
                 'amount,neg,day_first,ambiguous,mixed\n'
                 '"1,234.50",(500.00),31/01/2026,01/02/2026,2026-01-05\n'
                 '"12,000.00",(1.25),15/02/2026,03/04/2026,05/01/2026\n')
    r = safe_read(path)
    f, cols = r.frame, r.report.columns
    assert f["amount"].to_list() == [1234.5, 12000.0]
    assert f["neg"].to_list() == [-500.0, -1.25]
    assert f["day_first"].to_list() == [dt.date(2026, 1, 31), dt.date(2026, 2, 15)]
    assert f["ambiguous"].dtype == pl.Utf8 and "day-first or month-first" in cols["ambiguous"]["note"]
    assert f["mixed"].dtype == pl.Utf8 and "more than one format" in cols["mixed"]["note"]


def test_partly_numeric_column_stays_text_and_says_why(tmp_path):
    rows = "\n".join(f"{i},{i * 10}" for i in range(1, 20))
    path = write(tmp_path, "na.csv", f"id,amount\n{rows}\n20,N/A\n")
    r = safe_read(path)
    assert r.frame["amount"].dtype == pl.Utf8
    assert r.frame["amount"].to_list()[-1] == "N/A"
    assert "1 value is not numbers" in r.report.columns["amount"]["note"] or \
        "not numbers" in r.report.columns["amount"]["note"]
    assert "line 21" in r.report.columns["amount"]["note"]


def test_long_digit_ids_stay_text(tmp_path):
    path = write(tmp_path, "ids.csv", "card,n\n4111111111111111,1\n5500000000000004,2\n")
    r = safe_read(path)
    assert r.frame["card"].dtype == pl.Utf8 and r.frame["card"][0] == "4111111111111111"


def test_contract_types_reject_rows_that_do_not_convert(tmp_path):
    path = write(tmp_path, "c.csv", "id,amount\n1,100\n2,N/A\n3,300\n")
    contract = {"columns": [{"name": "id", "type": "integer"}, {"name": "amount", "type": "number"}]}
    r = safe_read(path, contract=contract)
    assert rejects_by_line(r) == {3: "amount: 'N/A' is not a number"}
    assert r.frame["amount"].to_list() == [100.0, 300.0]
    assert r.report.reconciles and not r.passes()


def test_trailer_and_control_totals(tmp_path):
    path = write(tmp_path, "t.csv", "id,amount\n1,100.25\n2,200.75\nTOTAL,301.00,2\n")
    r = safe_read(path, contract={"row_count": 2, "sums": {"amount": 301.0}})
    rej = rejects_by_line(r)
    assert "trailer" in rej[4]
    checks = {c["name"]: c for c in r.report.contract_checks}
    assert checks["Total of amount"]["passed"]
    # The trailer is a record in the file, so the record count is 3, not 2.
    assert not checks["Record count"]["passed"]
    assert "DO NOT tie" in r.report.statement()

    r2 = safe_read(path, contract={"sums": {"amount": 300.0}})
    assert not r2.report.contract_passed


def test_blank_lines_are_counted_not_loaded(tmp_path):
    path = write(tmp_path, "blank.csv", "a,b\n1,2\n\n   \n3,4\n\n")
    r = safe_read(path)
    assert r.report.blank_lines == 3 and r.report.records_in_file == 2 and r.passes()


@pytest.mark.parametrize("delim", [";", "\t", "|"])
def test_delimiter_detection(tmp_path, delim):
    path = write(tmp_path, "d.txt", f"a{delim}b{delim}c\n1{delim}x, y{delim}3\n4{delim}z{delim}6\n")
    r = safe_read(path)
    assert r.report.delimiter == delim and r.frame["b"].to_list() == ["x, y", "z"]


def test_headers_duplicate_blank_and_missing(tmp_path):
    r = safe_read(write(tmp_path, "h.csv", "amount,,amount\n1,2,3\n"))
    assert r.frame.columns == ["amount", "column_2", "amount_2"]
    assert any("renamed" in w for w in r.report.warnings)

    r = safe_read(write(tmp_path, "nohdr.csv", "1,2.5,x\n2,3.5,y\n"))
    assert not r.report.has_header and r.frame.columns == ["column_1", "column_2", "column_3"]
    assert r.report.records_in_file == 2


def test_report_round_trips():
    rep = ImportReport(file_name="x.csv", records_in_file=3, rows_loaded=2, rows_rejected=1)
    assert ImportReport.from_dict(json.loads(json.dumps(rep.to_dict()))) == rep


def test_excel_completeness_and_no_lost_values(tmp_path):
    import xlsxwriter
    path = tmp_path / "book.xlsx"
    with xlsxwriter.Workbook(path) as wb:
        ws = wb.add_worksheet("Payments")
        ws.write_row(0, 0, ["id", "amount"])
        for i in range(1, 1501):
            ws.write_row(i, 0, [i, "N/A" if i == 1400 else i * 1.5])
    r = safe_read(str(path), sheet="Payments")
    assert r.report.records_in_file == 1500 and r.report.rows_loaded == 1500
    amounts = r.frame["amount"].cast(pl.Utf8).to_list()
    assert "N/A" in amounts and r.frame["amount"].null_count() == 0


def test_parquet_and_json_counts(tmp_path):
    df = pl.DataFrame({"a": [1, 2, 3]})
    pq = tmp_path / "x.parquet"
    df.write_parquet(pq)
    assert safe_read(str(pq)).report.statement() == "3 records in file · 3 loaded · 0 rejected"
    js = tmp_path / "x.json"
    js.write_text(json.dumps([{"a": 1}, {"a": 2}]))
    assert safe_read(str(js)).frame.height == 2
    nd = tmp_path / "x.jsonl"
    nd.write_text('{"a": 1}\n\n{"a": 2}\n')
    assert safe_read(str(nd)).report.records_in_file == 2


def test_large_file_reconciles(tmp_path):
    n = 300_000
    lines = [f"{i},ACC{i % 97:03d},{i * 0.25:.2f},2026-01-{1 + i % 28:02d}" for i in range(n)]
    lines[1234] = '1234,"ACC broken,1.00,2026-01-01'
    lines[200_000] = "200000,ACC1"
    path = write(tmp_path, "big.csv", "id,acct,amount,day\n" + "\n".join(lines) + "\n")
    r = safe_read(path)
    assert r.report.records_in_file == n
    assert r.report.rows_rejected == 2 and r.report.rows_loaded == n - 2
    assert set(rejects_by_line(r)) == {1236, 200_002}
    assert r.frame["day"].dtype == pl.Date


def test_refresh_refuses_bad_data_and_keeps_the_old(tmp_path):
    from caatmaster.core.data_processor import TransformationPipeline
    from caatmaster.core.project_manager import Dataset
    path = write(tmp_path, "gl.csv", "id,amount\n1,10\n2,20\n")
    r = safe_read(path)
    ds = Dataset(name="GL", dataframe=r.frame, source_file_path=path)
    ds.set_pipeline(TransformationPipeline(r.frame))
    write(tmp_path, "gl.csv", 'id,amount\n1,10\n2,"20\n3,30\n')
    with pytest.raises(SafeImportError, match="data was not changed"):
        ds.refresh_from_source()
    assert ds.get_current_dataframe()["amount"].to_list() == [10, 20]

    write(tmp_path, "gl.csv", "id,amount\n1,10\n2,20\n3,30\n")
    ds.refresh_from_source()
    assert ds.get_current_dataframe().height == 3
    assert ds.import_report["records_in_file"] == 3 and ds.fingerprint["rows_loaded"] == 3

    ds.contract = {"sums": {"amount": 999}}
    with pytest.raises(SafeImportError, match="contract"):
        ds.refresh_from_source()


def test_import_report_and_rejects_survive_save(tmp_path):
    from caatmaster.core.caat_format import load_caat, save_caat
    from caatmaster.core.data_processor import TransformationPipeline
    from caatmaster.core.project_manager import Dataset, Project
    r = safe_read(write(tmp_path, "gl.csv", "a,b\n1,2\n3\n"))
    p = Project(name="x")
    ds = Dataset(name="GL", dataframe=r.frame)
    ds.set_pipeline(TransformationPipeline(r.frame))
    ds.import_report, ds.rejected_rows = r.report.to_dict(), r.rejects
    ds.contract = {"row_count": 2}
    p.add_dataset(ds)
    save_caat(p, str(tmp_path / "x.caat"))
    back = load_caat(str(tmp_path / "x.caat")).list_datasets()[0]
    assert ImportReport.from_dict(back.import_report).statement() == "2 records in file · 1 loaded · 1 rejected"
    assert back.rejected_rows.to_dicts() == [{"line": 3, "raw": "3", "reason": "has 1 values, expected 2"}]
    assert back.contract == {"row_count": 2}


def test_step_row_counts_are_flagged():
    from caatmaster.core.data_processor import TransformationPipeline, TransformationStep, row_change_note
    df = pl.DataFrame({"a": [1, 2, 3, 4], "b": ["x", "y", "x", "z"]})
    pipe = TransformationPipeline(df)
    pipe.add_step("filter_rows", {"column": "a", "operator": ">", "value": "1"})
    pipe.apply()
    st = pipe.get_steps()[0]
    assert (st.rows_in, st.rows_out) == (4, 3) and row_change_note(st) is None

    s = TransformationStep("text_uppercase", {}, 1)
    s.rows_in, s.rows_out = 10, 8
    assert row_change_note(s)[0] == "warning"
    j = TransformationStep("join_datasets", {}, 1)
    j.rows_in, j.rows_out = 10, 14
    assert "more than one row" in row_change_note(j)[1]
    j.rows_out = 7
    assert row_change_note(j)[0] == "info"
