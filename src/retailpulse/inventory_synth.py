"""Seeded synthetic supplier, cost, and inventory snapshot tables (clearly labelled synthetic)."""

from __future__ import annotations

import hashlib
import numpy as np
import pandas as pd


SUPPLIER_CATALOG = [
    ("SUP01", "Midlands Ceramic & Home", 7, 1.5, 25, 0.96, 20.0),
    ("SUP02", "Thames Textile & Bags", 10, 2.5, 30, 0.93, 25.0),
    ("SUP03", "Yorkshire Paper & Print", 5, 1.0, 40, 0.98, 15.0),
    ("SUP04", "Bristol Candle Works", 12, 3.0, 20, 0.91, 28.0),
    ("SUP05", "Cotswold Gift Packaging", 6, 1.2, 50, 0.97, 15.0),
    ("SUP06", "Pennine Drinkware Ltd", 14, 3.5, 24, 0.90, 30.0),
    ("SUP07", "Devon Craft Imports", 21, 5.0, 36, 0.88, 35.0),
    ("SUP08", "Northsea Home Goods", 18, 4.0, 24, 0.92, 32.0),
    ("SUP09", "Anglia Seasonal Supply", 15, 4.5, 30, 0.89, 28.0),
    ("SUP10", "Severn Kitchen & Table", 9, 2.0, 20, 0.95, 22.0),
    ("SUP11", "Sussex Stationery Co", 8, 1.8, 40, 0.96, 18.0),
    ("SUP12", "Clyde Wholesale Direct", 25, 6.0, 48, 0.86, 40.0),
]


def build_suppliers() -> pd.DataFrame:
    return pd.DataFrame(
        SUPPLIER_CATALOG,
        columns=[
            "supplier_id",
            "supplier_name",
            "lead_time_mean_days",
            "lead_time_std_days",
            "moq_units",
            "on_time_rate",
            "order_cost_gbp",
        ],
    )


def _assign_supplier(stock_code: str) -> str:
    digest = int(hashlib.sha256(stock_code.encode("utf-8")).hexdigest()[:8], 16)
    return SUPPLIER_CATALOG[digest % len(SUPPLIER_CATALOG)][0]


def build_inventory_snapshot(
    sku_classes: pd.DataFrame,
    snapshot_date: str | pd.Timestamp,
    seed: int = 42,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Generate deterministic synthetic supplier assignments, unit costs, and on-hand stock."""
    rng = np.random.default_rng(seed)
    suppliers = build_suppliers()
    sup_map = suppliers.set_index("supplier_id")

    rows = []
    snap_str = str(pd.Timestamp(snapshot_date).date())
    for row in sku_classes.itertuples(index=False):
        sup_id = _assign_supplier(str(row.stock_code))
        sup = sup_map.loc[sup_id]
        cost_ratio = float(rng.uniform(0.55, 0.70))
        unit_cost = round(float(row.median_price) * cost_ratio, 2)
        holding_cost_annual = round(unit_cost * 0.25, 4)
        gross_margin = max(0.01, float(row.median_price) - unit_cost)
        stockout_cost_unit = round(gross_margin * 1.10, 2)

        # Simulate realistic varied stock positions (some low/at-risk, some healthy, some overstock)
        days_cover_draw = float(rng.choice([4, 8, 15, 25, 40, 75, 140], p=[0.12, 0.15, 0.20, 0.22, 0.16, 0.10, 0.05]))
        on_hand = int(max(0, round(float(row.daily_mean_units) * days_cover_draw)))
        on_order = int(sup["moq_units"]) if (on_hand < float(row.daily_mean_units) * 7 and rng.random() < 0.35) else 0

        rows.append(
            {
                "stock_code": str(row.stock_code),
                "description": str(row.description),
                "supplier_id": sup_id,
                "location": "MAIN_WH",
                "snapshot_date": snap_str,
                "on_hand": on_hand,
                "on_order": on_order,
                "unit_price": round(float(row.median_price), 2),
                "unit_cost": unit_cost,
                "holding_cost_annual": holding_cost_annual,
                "stockout_cost_unit": stockout_cost_unit,
                "is_synthetic": True,
            }
        )

    snapshot = pd.DataFrame(rows)
    return suppliers, snapshot
