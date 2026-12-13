"""SKU-level daily demand preparation, ABC/XYZ segmentation, and Syntetos-Boylan intermittency."""

from __future__ import annotations

import numpy as np
import pandas as pd


def sku_daily_units(frame: pd.DataFrame) -> pd.DataFrame:
    """Aggregate cleaned transactions to complete daily unit demand per SKU (zero-filled)."""
    if frame.empty:
        raise ValueError("Cannot build SKU demand from an empty transaction frame")
    df = frame.copy()
    df["date"] = pd.to_datetime(df["invoice_date"]).dt.normalize()
    all_dates = pd.date_range(df["date"].min(), df["date"].max(), freq="D")
    skus = sorted(df["stock_code"].astype(str).unique())

    grouped = (
        df.groupby(["stock_code", "date"], as_index=False)
        .agg(units=("quantity", "sum"), revenue=("revenue", "sum"))
    )
    index = pd.MultiIndex.from_product([skus, all_dates], names=["stock_code", "date"])
    full = (
        grouped.set_index(["stock_code", "date"])
        .reindex(index, fill_value=0.0)
        .reset_index()
    )
    full["units"] = full["units"].astype(float)
    full["revenue"] = full["revenue"].astype(float)
    return full


def classify_skus(frame: pd.DataFrame, daily: pd.DataFrame | None = None) -> pd.DataFrame:
    """Compute ABC (revenue), XYZ (demand CV), and Syntetos-Boylan (ADI, CV^2) classes per SKU."""
    if daily is None:
        daily = sku_daily_units(frame)

    meta = (
        frame.sort_values("invoice_date")
        .groupby("stock_code", as_index=False)
        .agg(
            description=("description", "last"),
            median_price=("unit_price", "median"),
            total_units=("quantity", "sum"),
            total_revenue=("revenue", "sum"),
        )
        .sort_values(["total_revenue", "stock_code"], ascending=[False, True])
        .reset_index(drop=True)
    )
    total_rev = float(meta["total_revenue"].sum())
    meta["revenue_share"] = meta["total_revenue"] / total_rev if total_rev > 0 else 0.0
    meta["cum_revenue_share"] = meta["revenue_share"].cumsum()
    # Prior cumulative share determines ABC boundary so the item crossing 80% stays in A
    prior_cum = meta["cum_revenue_share"].shift(1, fill_value=0.0)
    meta["abc_class"] = np.where(prior_cum < 0.80, "A", np.where(prior_cum < 0.95, "B", "C"))

    stats_rows = []
    for sku, grp in daily.groupby("stock_code", sort=False):
        u = grp["units"].to_numpy(dtype=float)
        mean_all = float(u.mean())
        std_all = float(u.std(ddof=1)) if len(u) > 1 else 0.0
        cv_all = std_all / mean_all if mean_all > 0 else float("inf")

        nonzero = u[u > 0]
        n_nz = len(nonzero)
        adi = float(len(u) / n_nz) if n_nz > 0 else float("inf")
        if n_nz > 1 and nonzero.mean() > 0:
            cv2 = float((nonzero.std(ddof=1) / nonzero.mean()) ** 2)
        else:
            cv2 = 0.0

        if cv_all <= 0.5:
            xyz = "X"
        elif cv_all <= 1.0:
            xyz = "Y"
        else:
            xyz = "Z"

        # Syntetos-Boylan thresholds: ADI = 1.32, CV^2 = 0.49
        if adi < 1.32 and cv2 < 0.49:
            intermittency = "smooth"
        elif adi < 1.32 and cv2 >= 0.49:
            intermittency = "erratic"
        elif adi >= 1.32 and cv2 < 0.49:
            intermittency = "intermittent"
        else:
            intermittency = "lumpy"

        stats_rows.append(
            {
                "stock_code": sku,
                "daily_mean_units": round(mean_all, 4),
                "daily_std_units": round(std_all, 4),
                "demand_cv": round(cv_all, 4) if np.isfinite(cv_all) else None,
                "adi": round(adi, 4) if np.isfinite(adi) else None,
                "cv2": round(cv2, 4),
                "xyz_class": xyz,
                "intermittency_class": intermittency,
                "active_days": int(n_nz),
                "total_days": int(len(u)),
            }
        )

    stats = pd.DataFrame(stats_rows)
    out = meta.merge(stats, on="stock_code", how="left")
    out["abc_xyz"] = out["abc_class"] + out["xyz_class"]
    return out
