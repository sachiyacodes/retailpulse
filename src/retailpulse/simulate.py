"""Monte Carlo inventory policy simulation: recommended (s, Q) vs naive baseline."""

from __future__ import annotations

import numpy as np
import pandas as pd


def _simulate_sku_policy(
    rng: np.random.Generator,
    daily_mean: float,
    daily_std: float,
    lt_mean: float,
    lt_std: float,
    on_hand_init: int,
    reorder_point: float,
    order_qty: int,
    holding_cost_daily: float,
    stockout_cost_unit: float,
    order_cost: float,
    horizon_days: int = 90,
    n_paths: int = 200,
) -> dict[str, np.ndarray]:
    total_costs = np.zeros(n_paths, dtype=float)
    fill_rates = np.zeros(n_paths, dtype=float)
    stockout_days = np.zeros(n_paths, dtype=float)

    for p in range(n_paths):
        on_hand = float(on_hand_init)
        pipeline: list[tuple[int, float]] = []
        demanded = 0.0
        fulfilled = 0.0
        cost = 0.0
        so_days = 0

        demands = np.maximum(0.0, rng.normal(daily_mean, max(daily_std, 1e-6), size=horizon_days))
        for day in range(horizon_days):
            # Receive arriving orders
            arriving = [qty for arr_day, qty in pipeline if arr_day == day]
            if arriving:
                on_hand += sum(arriving)
                pipeline = [(arr_day, qty) for arr_day, qty in pipeline if arr_day > day]

            d = float(demands[day])
            demanded += d
            sold = min(on_hand, d)
            fulfilled += sold
            short = d - sold
            on_hand -= sold

            if short > 1e-9:
                so_days += 1
                cost += short * stockout_cost_unit
            cost += on_hand * holding_cost_daily

            in_transit = sum(qty for _, qty in pipeline)
            if on_hand + in_transit <= reorder_point:
                lt = max(1, int(round(rng.normal(lt_mean, max(lt_std, 0.1)))))
                pipeline.append((day + lt, float(order_qty)))
                cost += order_cost

        total_costs[p] = cost
        fill_rates[p] = (fulfilled / demanded) if demanded > 0 else 1.0
        stockout_days[p] = so_days

    return {
        "total_cost": total_costs,
        "fill_rate": fill_rates,
        "stockout_days": stockout_days,
    }


def simulate_policies(
    reorder_plan: pd.DataFrame,
    snapshot: pd.DataFrame,
    suppliers: pd.DataFrame,
    horizon_days: int = 90,
    n_paths: int = 200,
    seed: int = 42,
    max_skus: int = 20,
) -> dict:
    """Compare the recommended (s, Q) policy against a naive 'order when stock <= 3 days' baseline."""
    df = (
        reorder_plan.head(max_skus)
        .merge(
            snapshot[["stock_code", "holding_cost_annual", "stockout_cost_unit"]],
            on="stock_code",
            how="left",
        )
        .merge(
            suppliers[["supplier_id", "lead_time_std_days", "order_cost_gbp"]],
            on="supplier_id",
            how="left",
        )
    )

    rec_cost_paths = np.zeros(n_paths, dtype=float)
    base_cost_paths = np.zeros(n_paths, dtype=float)
    rec_fill_list = []
    base_fill_list = []

    for idx, r in enumerate(df.itertuples(index=False)):
        d_mean = float(r.forecast_daily_units)
        if d_mean <= 0:
            continue
        # Approximate daily std from safety stock or 40% CV fallback
        d_std = max(0.1, d_mean * 0.4)
        h_daily = float(r.holding_cost_annual) / 365.0
        so_cost = float(r.stockout_cost_unit)
        ord_cost = float(r.order_cost_gbp)
        lt_mean = float(r.lead_time_mean_days)
        lt_std = float(r.lead_time_std_days)

        # Use paired common random numbers for fair policy comparison
        rng_rec = np.random.default_rng(seed + idx)
        rng_base = np.random.default_rng(seed + idx)

        rec = _simulate_sku_policy(
            rng_rec, d_mean, d_std, lt_mean, lt_std, int(r.on_hand),
            float(r.reorder_point), int(r.eoq), h_daily, so_cost, ord_cost,
            horizon_days=horizon_days, n_paths=n_paths,
        )
        # Naive baseline: reorder only when inventory position <= 3 days of demand
        base = _simulate_sku_policy(
            rng_base, d_mean, d_std, lt_mean, lt_std, int(r.on_hand),
            3.0 * d_mean, int(r.eoq), h_daily, so_cost, ord_cost,
            horizon_days=horizon_days, n_paths=n_paths,
        )
        rec_cost_paths += rec["total_cost"]
        base_cost_paths += base["total_cost"]
        rec_fill_list.append(rec["fill_rate"])
        base_fill_list.append(base["fill_rate"])

    rec_fill = np.mean(rec_fill_list, axis=0) if rec_fill_list else np.ones(n_paths)
    base_fill = np.mean(base_fill_list, axis=0) if base_fill_list else np.ones(n_paths)
    savings = base_cost_paths - rec_cost_paths
    pct_savings = (savings.mean() / base_cost_paths.mean() * 100.0) if base_cost_paths.mean() > 0 else 0.0

    return {
        "horizon_days": horizon_days,
        "n_paths": n_paths,
        "skus_simulated": len(rec_fill_list),
        "is_synthetic_costs": True,
        "recommended_policy": {
            "mean_cost_gbp": round(float(rec_cost_paths.mean()), 2),
            "cost_ci95_gbp": [round(float(np.quantile(rec_cost_paths, 0.025)), 2),
                              round(float(np.quantile(rec_cost_paths, 0.975)), 2)],
            "mean_fill_rate": round(float(rec_fill.mean()), 4),
        },
        "naive_baseline_policy": {
            "mean_cost_gbp": round(float(base_cost_paths.mean()), 2),
            "cost_ci95_gbp": [round(float(np.quantile(base_cost_paths, 0.025)), 2),
                              round(float(np.quantile(base_cost_paths, 0.975)), 2)],
            "mean_fill_rate": round(float(base_fill.mean()), 4),
        },
        "expected_savings_gbp": round(float(savings.mean()), 2),
        "expected_savings_pct": round(float(pct_savings), 2),
    }
