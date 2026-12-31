"""Generate or ingest retail data, audit exclusions, and publish reproducible outputs."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import urllib.request
import warnings
import zipfile

import numpy as np
import pandas as pd

from retailpulse.demand import classify_skus, sku_daily_units
from retailpulse.forecast import forecast
from retailpulse.forecast_v2 import forecast_skus
from retailpulse.inventory import compute_reorder_plan
from retailpulse.inventory_synth import build_inventory_snapshot
from retailpulse.simulate import simulate_policies

UCI_URL = "https://archive.ics.uci.edu/static/public/352/online+retail.zip"
COLUMNS = ["invoice_no", "stock_code", "description", "quantity", "invoice_date", "unit_price",
           "customer_id", "country"]
ALIASES = dict(zip(["InvoiceNo", "StockCode", "Description", "Quantity", "InvoiceDate", "UnitPrice",
                   "CustomerID", "Country"], COLUMNS))
# Online Retail II (UCI id 502) renames three of the original columns.
UCI2_ALIASES = {"Invoice": "InvoiceNo", "Price": "UnitPrice", "Customer ID": "CustomerID"}
ID_DTYPES = {c: str for c in ["InvoiceNo", "StockCode", "CustomerID", "Invoice", "Customer ID",
                              "invoice_no", "stock_code", "customer_id"]}


def synthetic(seed=42, days=365):
    """Fixed 2023 calendar, GBP, seeded transactions; never presented as real retail evidence."""
    rng = np.random.default_rng(seed)
    rows = []
    invoice = 100000
    products = [("P001", "Ceramic mug", 8.5), ("P002", "Canvas tote", 12.0),
                ("P003", "Desk notebook", 6.25), ("P004", "Scented candle", 15.0),
                ("P005", "Gift wrap", 2.5), ("P006", "Water bottle", 18.0)]
    for day in pd.date_range("2023-01-01", periods=days):
        count = rng.poisson(12 * (1.2 if day.dayofweek < 5 else 0.75) * (1+day.dayofyear/1200))
        for _ in range(count):
            invoice += 1
            customer = str(rng.integers(10000, 10400)) if rng.random() > .05 else ""
            country = rng.choice(["United Kingdom", "France", "Germany"], p=[.8, .12, .08])
            for product_index in rng.choice(len(products), size=rng.integers(1, 4), replace=False):
                code, description, price = products[product_index]
                rows.append([str(invoice), code, description, int(rng.integers(1, 7)),
                             day + pd.Timedelta(hours=int(rng.integers(8, 20))), price, customer, country])
    return pd.DataFrame(rows, columns=COLUMNS)


def clean(raw, drop_duplicates=True):
    """Keep positive merchandise sales. Exclusions are sequential and reconcile to input rows.

    ``drop_duplicates=False`` keeps exact repeated lines; it exists for the duplicate-sensitivity check.
    """
    frame = raw.rename(columns=UCI2_ALIASES).rename(columns=ALIASES).copy()
    missing = set(COLUMNS)-set(frame.columns)
    if missing:
        raise ValueError(f"Missing columns: {sorted(missing)}")
    frame = frame[COLUMNS]
    report = {"input_rows": len(frame), "excluded": {}}
    for col in ["invoice_no", "stock_code", "description", "customer_id", "country"]:
        frame[col] = frame[col].astype("string").fillna("").str.strip()
    frame.customer_id = frame.customer_id.str.replace(r"\.0$", "", regex=True)
    frame.invoice_date = pd.to_datetime(frame.invoice_date, errors="coerce", format="mixed")
    if isinstance(frame.invoice_date.dtype, pd.DatetimeTZDtype) or frame.invoice_date.dtype == object:
        raise ValueError("Invoice dates must be timezone-naive; do not silently discard timezone offsets")
    for col in ["quantity", "unit_price"]:
        frame[col] = pd.to_numeric(frame[col], errors="coerce")

    def exclude(reason, mask):
        nonlocal frame
        report["excluded"][reason] = int(mask.sum())
        frame = frame.loc[~mask].copy()

    if drop_duplicates:
        exclude("exact_duplicates", frame.duplicated())
    exclude("missing_identifiers_or_date", (frame.invoice_no == "") | (frame.stock_code == "") |
            (frame.country == "") | frame.invoice_date.isna())
    exclude("cancellations", frame.invoice_no.str.upper().str.startswith("C"))
    exclude("invalid_quantity", ~np.isfinite(frame.quantity) | (frame.quantity <= 0) |
            (frame.quantity % 1 != 0) | (frame.quantity > 2147483647))
    exclude("invalid_price", ~np.isfinite(frame.unit_price) | (frame.unit_price <= 0) |
            (frame.unit_price > 99999999))
    # UCI uses letter-only codes for postage, fees and adjustments rather than merchandise.
    exclude("non_merchandise_codes", ~frame.stock_code.str.match(r"\d|P\d"))
    frame.unit_price = frame.unit_price.round(2)
    exclude("price_rounds_to_zero", frame.unit_price <= 0)
    # Cap line totals before integer multiplication; retain exact cents and SQL compatibility.
    price_cents = (frame.unit_price * 100).round().astype("int64")
    exclude("line_revenue_over_limit", frame.quantity > (999_999_999_999 // price_cents))
    frame.quantity = frame.quantity.astype("int64")
    frame.description = frame.description.mask(frame.description == "", "Unknown product")
    price_cents = (frame.unit_price * 100).round().astype("int64")
    frame["revenue"] = (frame.quantity * price_cents) / 100
    # Stable ordering makes line IDs, CSVs and hashes reproducible.
    frame = frame.sort_values(COLUMNS, kind="stable").reset_index(drop=True)
    report.update(output_rows=len(frame), anonymous_rows=int((frame.customer_id == "").sum()),
                  gross_revenue=float(frame.revenue.sum().round(2)))
    if frame.empty:
        raise ValueError("No valid positive merchandise sales remain")
    if frame.groupby("invoice_no").country.nunique().max() > 1:
        raise ValueError("An invoice has conflicting countries")
    if frame.groupby("invoice_no").customer_id.nunique().max() > 1:
        raise ValueError("An invoice has conflicting customer IDs")
    return frame, report


def load_workbook(path):
    """Read every sales sheet of a UCI workbook and drop rows repeated across sheets.

    Online Retail II has two sheets that both contain early December 2010. Rows of a later sheet that
    already appeared in an earlier one are removed; repeats inside one sheet are counted but kept
    (``clean`` removes them). Returns the combined rows and an audit of both counts.
    """
    sheets = {name: sheet.rename(columns=UCI2_ALIASES)
              for name, sheet in pd.read_excel(path, sheet_name=None, dtype=ID_DTYPES).items()}
    sales = {name: sheet for name, sheet in sheets.items()
             if set(COLUMNS) <= set(sheet.rename(columns=ALIASES).columns)}
    if not sales:
        # Nothing usable: hand back the first sheet so clean() reports which columns are missing.
        first = next(iter(sheets))
        sales = {first: sheets[first]}
    skipped = [name for name in sheets if name not in sales]
    if skipped:
        warnings.warn(f"Ignored sheets without the sales columns: {skipped}", stacklevel=2)
    audit = {"sheet_names": list(sales), "within_sheet_repeated_lines": {}, "cross_sheet_overlap_removed": 0}
    kept, seen = [], set()
    for name, sheet in sales.items():
        cols = [c for c in sheet.columns if ALIASES.get(c, c) in COLUMNS]
        audit["within_sheet_repeated_lines"][name] = int(sheet.duplicated(subset=cols).sum())
        if len(sales) > 1:
            ordered = sorted(cols, key=lambda c: COLUMNS.index(ALIASES.get(c, c)))
            # A column of whole numbers loads as int, so compare numbers as float in every sheet.
            numeric = {c: float for c in ordered if pd.api.types.is_numeric_dtype(sheet[c])}
            keys = sheet[ordered].astype(numeric).astype(str).agg("|".join, axis=1)
            repeated = keys.isin(seen)
            seen.update(keys)
            audit["cross_sheet_overlap_removed"] += int(repeated.sum())
            sheet = sheet.loc[~repeated]
        kept.append(sheet.rename(columns=ALIASES))
    audit["note"] = "pipeline.clean() also deduplicates exact within-sheet lines; both counts are reported."
    return pd.concat(kept, ignore_index=True), audit


def read_input(path):
    if path.suffix.lower() == ".xlsx":
        frame, audit = load_workbook(path)
        if len(audit["sheet_names"]) > 1:
            frame.attrs["workbook"] = audit
        return frame
    if path.suffix.lower() == ".csv":
        return pd.read_csv(path, dtype=ID_DTYPES)
    raise ValueError("Input must be .csv or .xlsx")


def download_uci(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    # Extract only the expected workbook; never extract arbitrary archive paths.
    with urllib.request.urlopen(UCI_URL, timeout=120) as response:
        with tempfile.TemporaryFile() as archive:
            shutil.copyfileobj(response, archive)
            archive.seek(0)
            with zipfile.ZipFile(archive) as bundle:
                with bundle.open("Online Retail.xlsx") as source, path.open("wb") as target:
                    shutil.copyfileobj(source, target)
    return path


def run(output, input_path=None, seed=42, horizon=14, top_n_skus=20, sim_paths=200):
    raw = read_input(input_path) if input_path else synthetic(seed)
    frame, report = clean(raw)
    if "workbook" in raw.attrs:
        report["workbook"] = raw.attrs["workbook"]
    future, metrics = forecast(frame, horizon)

    # v2 SKU demand, multi-model forecasting, synthetic inventory, and policy simulation
    daily = sku_daily_units(frame)
    sku_classes = classify_skus(frame, daily)
    sku_fc, sku_fc_metrics = forecast_skus(daily, horizons=(7, 30, 90), top_n_skus=top_n_skus, seed=seed)
    suppliers, snapshot = build_inventory_snapshot(sku_classes, frame.invoice_date.max(), seed=seed)
    reorder_plan = compute_reorder_plan(sku_classes, snapshot, suppliers, sku_fc)
    sim_report = simulate_policies(reorder_plan, snapshot, suppliers, horizon_days=90, n_paths=sim_paths, seed=seed)

    output.mkdir(parents=True, exist_ok=True)
    frame.to_csv(output / "transactions.csv", index=False, date_format="%Y-%m-%d %H:%M:%S")
    future.to_csv(output / "forecast.csv", index=False, date_format="%Y-%m-%d")
    sku_classes.to_csv(output / "sku_classification.csv", index=False)
    sku_fc.to_csv(output / "sku_demand_forecast.csv", index=False, date_format="%Y-%m-%d")
    sku_fc.to_parquet(output / "sku_demand_forecast.parquet", index=False)
    suppliers.to_csv(output / "suppliers.csv", index=False)
    snapshot.to_csv(output / "inventory_snapshot.csv", index=False)
    snapshot.to_parquet(output / "inventory_snapshot.parquet", index=False)
    reorder_plan.to_csv(output / "reorder_plan.csv", index=False)

    manifest = {"source": "external" if input_path else "synthetic", "currency": "GBP",
                "seed": seed if not input_path else None,
                "inventory_source": "synthetic (seeded)",
                "input_sha256": hashlib.sha256(input_path.read_bytes()).hexdigest() if input_path else None,
                "transactions_sha256": hashlib.sha256((output / "transactions.csv").read_bytes()).hexdigest(),
                "date_start": str(frame.invoice_date.min()), "date_end": str(frame.invoice_date.max()),
                "metric_scope": "positive merchandise sales; exclusions are not netted against revenue"}
    for name, value in [
        ("quality_report.json", report),
        ("forecast_metrics.json", metrics),
        ("sku_forecast_metrics.json", sku_fc_metrics),
        ("simulation_report.json", sim_report),
        ("manifest.json", manifest),
    ]:
        (output / name).write_text(json.dumps(value, indent=2, allow_nan=False)+"\n", encoding="utf-8")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, help="Online Retail or Online Retail II workbook/CSV, or canonical CSV")
    parser.add_argument("--download-uci", action="store_true")
    parser.add_argument("--output", type=Path, default=Path("data/processed"))
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--horizon", type=int, default=14)
    args = parser.parse_args()
    if args.input and args.download_uci:
        parser.error("Choose --input or --download-uci")
    path = download_uci(Path("data/raw/Online Retail.xlsx")) if args.download_uci else args.input
    print(json.dumps(run(args.output, path, args.seed, args.horizon), indent=2))


if __name__ == "__main__":
    main()
