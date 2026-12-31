import json

import numpy as np
import pandas as pd
import pytest

from retailpulse.pipeline import clean, read_input, run, synthetic


def test_seed_reproducible_and_different():
    pd.testing.assert_frame_equal(synthetic(days=10), synthetic(days=10))
    assert not synthetic(seed=1, days=10).equals(synthetic(seed=2, days=10))


def test_clean_audits_bad_rows():
    base = synthetic(days=1).iloc[:1].copy()
    base.loc[:, "customer_id"] = ""
    rows = [base, base.copy()]
    for column, value in [("invoice_no", "C123"), ("quantity", -1), ("unit_price", np.inf),
                          ("invoice_date", "bad"), ("stock_code", "POST"), ("quantity", 1.5)]:
        item = base.astype(object).copy()
        item.loc[:, column] = value
        rows.append(item)
    frame, report = clean(pd.concat(rows, ignore_index=True))
    assert len(frame) == 1
    assert report["anonymous_rows"] == 1
    assert report["input_rows"] == report["output_rows"] + sum(report["excluded"].values())
    assert frame.revenue.iloc[0] == round(frame.quantity.iloc[0]*frame.unit_price.iloc[0], 2)


def test_missing_schema_and_no_valid_sales():
    with pytest.raises(ValueError, match="Missing columns"):
        clean(pd.DataFrame({"bad": [1]}))
    frame = synthetic(days=1)
    frame.quantity = 0
    with pytest.raises(ValueError, match="No valid"):
        clean(frame)


def test_rejects_timezone_and_audits_large_revenue():
    frame = synthetic(days=1)
    frame.invoice_date = frame.invoice_date.dt.tz_localize("UTC")
    with pytest.raises(ValueError, match="timezone-naive"):
        clean(frame)
    frame = synthetic(days=1)
    frame.loc[0, "quantity"] = 2147483647
    frame.loc[0, "unit_price"] = 99999999
    _, report = clean(frame)
    assert report["excluded"]["line_revenue_over_limit"] == 1


def test_invoice_conflicts():
    frame = synthetic(days=1).iloc[:2].copy()
    frame.invoice_no = "same"
    frame.country = ["France", "Germany"]
    with pytest.raises(ValueError, match="conflicting countries"):
        clean(frame)


def test_csv_uci_mapping_and_identifier_preservation(tmp_path):
    path = tmp_path / "input.csv"
    path.write_text("InvoiceNo,StockCode,Description,Quantity,InvoiceDate,UnitPrice,CustomerID,Country\n"
                    "0001,00123,Mug,2,2011-01-01 10:00:00,2.50,12345.0,UK\n", encoding="utf-8")
    frame, _ = clean(read_input(path))
    assert frame.invoice_no.iloc[0] == "0001"
    assert frame.stock_code.iloc[0] == "00123"
    assert frame.customer_id.iloc[0] == "12345"


def test_full_pipeline_is_reproducible(tmp_path):
    run(tmp_path)
    first = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    run(tmp_path)
    assert first == {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    manifest = json.loads((tmp_path / "manifest.json").read_text())
    assert manifest["source"] == "synthetic"
    assert len(manifest["transactions_sha256"]) == 64


UCI2_COLUMNS = ["Invoice", "StockCode", "Description", "Quantity", "InvoiceDate", "Price", "Customer ID", "Country"]


def test_online_retail_ii_workbook_reads_both_sheets_and_drops_overlap(tmp_path):
    """Made-up rows in the Online Retail II layout: one row is repeated across the two sheets."""
    path = tmp_path / "made_up_ii.xlsx"
    first = ["489434", "00123", "Made-up mug", 2, pd.Timestamp("2010-11-30 10:00"), 2.5, 12345, "United Kingdom"]
    overlap = ["489435", "22064", "Made-up tote", 1, pd.Timestamp("2010-12-01 09:00"), 4.0, None, "France"]
    last = ["489436", "22065", "Made-up pen", 3, pd.Timestamp("2011-12-01 09:00"), 1.0, 12346, "France"]
    with pd.ExcelWriter(path) as book:
        pd.DataFrame([first, overlap], columns=UCI2_COLUMNS).to_excel(book, sheet_name="Year 2009-2010", index=False)
        pd.DataFrame([overlap, last, last], columns=UCI2_COLUMNS).to_excel(book, sheet_name="Year 2010-2011", index=False)
        pd.DataFrame({"note": ["not sales"]}).to_excel(book, sheet_name="Notes", index=False)
    with pytest.warns(UserWarning, match="Notes"):
        raw = read_input(path)
    audit = raw.attrs["workbook"]
    assert audit["cross_sheet_overlap_removed"] == 1
    assert audit["within_sheet_repeated_lines"] == {"Year 2009-2010": 0, "Year 2010-2011": 1}
    frame, report = clean(raw)
    assert set(frame.invoice_no) == {"489434", "489435", "489436"}
    assert report["excluded"]["exact_duplicates"] == 1
    assert "00123" in set(frame.stock_code)
    assert "12345" in set(frame.customer_id)
    kept, _ = clean(raw, drop_duplicates=False)
    assert len(kept) == len(frame) + 1


def test_pipeline_runs_on_online_retail_ii_layout(tmp_path):
    source = synthetic(days=100)
    source.columns = UCI2_COLUMNS
    path = tmp_path / "made_up_ii.xlsx"
    with pd.ExcelWriter(path) as book:
        source.iloc[:1000].to_excel(book, sheet_name="Year 2009-2010", index=False)
        source.iloc[990:].to_excel(book, sheet_name="Year 2010-2011", index=False)
    report = run(tmp_path / "out", path, top_n_skus=2, sim_paths=2)
    assert report["output_rows"] == len(source)
    saved = json.loads((tmp_path / "out" / "quality_report.json").read_text())
    assert saved["workbook"]["cross_sheet_overlap_removed"] == 10
