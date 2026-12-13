"""Tests for SKU demand preparation and ABC/XYZ/intermittency classification."""

import numpy as np
import pandas as pd

from retailpulse.demand import classify_skus, sku_daily_units
from retailpulse.pipeline import clean, synthetic


def test_sku_daily_units_zero_fills_missing_days():
    raw = pd.DataFrame(
        [
            ["1", "P001", "Item 1", 3, "2023-01-01 10:00:00", 10.0, "C1", "UK"],
            ["2", "P001", "Item 1", 5, "2023-01-04 11:00:00", 10.0, "C1", "UK"],
            ["3", "P002", "Item 2", 2, "2023-01-02 12:00:00", 5.0, "C2", "UK"],
        ],
        columns=["invoice_no", "stock_code", "description", "quantity", "invoice_date",
                 "unit_price", "customer_id", "country"],
    )
    cleaned, _ = clean(raw)
    daily = sku_daily_units(cleaned)
    assert len(daily) == 8  # 2 SKUs x 4 calendar days
    s1 = daily[daily["stock_code"] == "P001"].sort_values("date")["units"].tolist()
    assert s1 == [3.0, 0.0, 0.0, 5.0]


def test_classify_skus_abc_shares_sum_to_one():
    cleaned, _ = clean(synthetic(seed=42, days=90))
    daily = sku_daily_units(cleaned)
    classes = classify_skus(cleaned, daily)
    assert np.isclose(classes["revenue_share"].sum(), 1.0)
    assert set(classes["abc_class"]).issubset({"A", "B", "C"})
    assert set(classes["xyz_class"]).issubset({"X", "Y", "Z"})
    assert set(classes["intermittency_class"]).issubset({"smooth", "erratic", "intermittent", "lumpy"})
