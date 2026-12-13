"""Inventory policy engine: safety stock, reorder points, EOQ, days of cover, flags, and reasons."""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.stats import norm


SERVICE_LEVEL_BY_ABC = {"A": 0.97, "B": 0.95, "C": 0.90}


def safety_stock(
    daily_mean: float,
    daily_std: float,
    lead_time_mean: float,
    lead_time_std: float,
    service_level: float = 0.95,
) -> float:
    """Standard normal safety stock accounting for both demand and lead-time uncertainty."""
    z = float(norm.ppf(service_level))
    variance = lead_time_mean * (daily_std ** 2) + (daily_mean ** 2) * (lead_time_std ** 2)
    return float(max(0.0, z * np.sqrt(max(variance, 0.0))))


def economic_order_quantity(
    annual_demand: float,
    order_cost: float,
    holding_cost_annual: float,
    moq: int = 1,
) -> int:
    if annual_demand <= 0 or holding_cost_annual <= 0:
        return int(max(moq, 1))
    eoq = np.sqrt(2.0 * annual_demand * order_cost / holding_cost_annual)
    return int(max(moq, round(float(eoq))))


def compute_reorder_plan(
    sku_classes: pd.DataFrame,
    snapshot: pd.DataFrame,
    suppliers: pd.DataFrame,
    sku_forecasts: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Combine SKU demand/forecasts with synthetic inventory to produce explainable reorder actions."""
    df = (
        sku_classes.merge(snapshot, on=["stock_code", "description"], how="inner")
        .merge(suppliers, on="supplier_id", how="left")
    )

    fc_daily = {}
    if sku_forecasts is not None and not sku_forecasts.empty:
        h30 = sku_forecasts[sku_forecasts["horizon"] == 30]
        if h30.empty:
            h30 = sku_forecasts
        fc_daily = h30.groupby("stock_code")["p50"].mean().to_dict()

    rows = []
    for r in df.itertuples(index=False):
        sku = str(r.stock_code)
        abc = str(r.abc_class)
        xyz = str(r.xyz_class)
        sl = SERVICE_LEVEL_BY_ABC.get(abc, 0.95)

        hist_mean = float(r.daily_mean_units)
        d_mean = float(fc_daily.get(sku, hist_mean))
        d_std = float(r.daily_std_units)
        lt_mean = float(r.lead_time_mean_days)
        lt_std = float(r.lead_time_std_days)

        ss = safety_stock(d_mean, d_std, lt_mean, lt_std, sl)
        rop = d_mean * lt_mean + ss
        eoq = economic_order_quantity(
            annual_demand=d_mean * 365.0,
            order_cost=float(r.order_cost_gbp),
            holding_cost_annual=float(r.holding_cost_annual),
            moq=int(r.moq_units),
        )
        inv_pos = int(r.on_hand) + int(r.on_order)
        days_cover = float(r.on_hand / d_mean) if d_mean > 0 else float("inf")

        if int(r.active_days) == 0:
            flag = "DEAD_STOCK"
        elif days_cover < lt_mean:
            flag = "AT_RISK"
        elif inv_pos <= rop:
            flag = "REORDER_NOW"
        elif days_cover > 120.0:
            flag = "OVERSTOCK"
        else:
            flag = "HEALTHY"

        rec_qty = max(eoq, int(np.ceil(rop - inv_pos))) if flag in {"AT_RISK", "REORDER_NOW"} else 0
        if rec_qty > 0:
            rec_qty = max(rec_qty, int(r.moq_units))

        reasons = []
        if flag == "AT_RISK":
            reasons.append(f"Cover {days_cover:.1f}d < lead time {lt_mean:.0f}d")
        elif flag == "REORDER_NOW":
            reasons.append(f"Inventory position ({inv_pos}) <= ROP ({rop:.0f})")
        elif flag == "OVERSTOCK":
            reasons.append(f"Cover {days_cover:.0f}d > 120d threshold")
        elif flag == "DEAD_STOCK":
            reasons.append("No sales recorded in history")
        else:
            reasons.append(f"Cover {days_cover:.1f}d within target")

        if hist_mean > 0 and abs(d_mean - hist_mean) / hist_mean >= 0.10:
            pct = 100.0 * (d_mean - hist_mean) / hist_mean
            reasons.append(f"Forecast {pct:+.0f}% vs historical mean")
        if xyz == "Z":
            reasons.append("High demand variability (XYZ=Z)")

        rows.append(
            {
                "stock_code": sku,
                "description": str(r.description),
                "supplier_id": str(r.supplier_id),
                "abc_class": abc,
                "xyz_class": xyz,
                "intermittency_class": str(r.intermittency_class),
                "service_level": sl,
                "forecast_daily_units": round(d_mean, 3),
                "lead_time_mean_days": lt_mean,
                "on_hand": int(r.on_hand),
                "on_order": int(r.on_order),
                "inventory_position": inv_pos,
                "safety_stock": round(ss, 2),
                "reorder_point": round(rop, 2),
                "eoq": eoq,
                "days_of_cover": round(days_cover, 1) if np.isfinite(days_cover) else None,
                "inventory_value_gbp": round(int(r.on_hand) * float(r.unit_cost), 2),
                "recommended_order_qty": rec_qty,
                "recommended_order_cost_gbp": round(rec_qty * float(r.unit_cost), 2),
                "status_flag": flag,
                "reason": "; ".join(reasons),
            }
        )

    order = {"AT_RISK": 0, "REORDER_NOW": 1, "OVERSTOCK": 2, "DEAD_STOCK": 3, "HEALTHY": 4}
    out = pd.DataFrame(rows)
    out["_rank"] = out["status_flag"].map(order)
    out = out.sort_values(["_rank", "recommended_order_cost_gbp"], ascending=[True, False]).drop(columns="_rank").reset_index(drop=True)
    return out
