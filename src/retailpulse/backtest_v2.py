"""RetailPulse v2.1 rigorous weekly backtest (weighted RMSSE) and 9-scenario inventory sensitivity."""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor


PRIMARY_BASELINES = ("zero", "avg_4w", "avg_8w", "tsb")
CANDIDATES = ("ets_nonseasonal", "hgb_global")


def weekly_sku_sales(frame: pd.DataFrame) -> pd.DataFrame:
    """Aggregate transactions to complete Monday-Sunday weeks per SKU (zero-filled)."""
    df = frame.copy()
    dt = pd.to_datetime(df["invoice_date"]).dt.normalize()
    # Monday of each week
    week_start = dt - pd.to_timedelta(dt.dt.dayofweek, unit="D")
    df["week_start"] = week_start

    # Keep only complete Monday-Sunday weeks (drop partial first/last week if incomplete)
    min_d, max_d = dt.min(), dt.max()
    first_full = min_d if min_d.dayofweek == 0 else min_d + pd.Timedelta(days=7 - min_d.dayofweek)
    last_full = max_d - pd.Timedelta(days=max_d.dayofweek)
    if max_d.dayofweek < 6:
        last_full = last_full - pd.Timedelta(days=7)

    df = df[(df["week_start"] >= first_full) & (df["week_start"] <= last_full)]
    all_weeks = pd.date_range(first_full, last_full, freq="7D")
    skus = sorted(df["stock_code"].astype(str).unique())

    grp = df.groupby(["stock_code", "week_start"], as_index=False).agg(
        units=("quantity", "sum"),
        revenue=("revenue", "sum"),
    )
    idx = pd.MultiIndex.from_product([skus, all_weeks], names=["stock_code", "week_start"])
    full = grp.set_index(["stock_code", "week_start"]).reindex(idx, fill_value=0.0).reset_index()
    full["units"] = full["units"].astype(float)
    full["revenue"] = full["revenue"].astype(float)
    return full


def _tsb(y: np.ndarray, horizon: int = 4, alpha_d: float = 0.2, alpha_p: float = 0.2) -> np.ndarray:
    """Teunter-Syntetos-Babai intermittent demand forecast."""
    nz = y[y > 0]
    if len(nz) == 0:
        return np.zeros(horizon, dtype=float)
    d_hat = float(nz[0])
    p_hat = float(np.mean(y > 0))
    for val in y:
        if val > 0:
            p_hat = alpha_p * 1.0 + (1.0 - alpha_p) * p_hat
            d_hat = alpha_d * float(val) + (1.0 - alpha_d) * d_hat
        else:
            p_hat = (1.0 - alpha_p) * p_hat
    return np.full(horizon, max(0.0, p_hat * d_hat), dtype=float)


def _ets_nonseasonal(y: np.ndarray, horizon: int = 4, alpha: float = 0.25) -> np.ndarray:
    """Non-seasonal Simple Exponential Smoothing (suited when history < 2 full seasonal cycles)."""
    if len(y) == 0:
        return np.zeros(horizon, dtype=float)
    level = float(y[0])
    for val in y[1:]:
        level = alpha * float(val) + (1.0 - alpha) * level
    return np.full(horizon, max(0.0, level), dtype=float)


def _predict_single(y: np.ndarray, model: str, horizon: int = 4) -> np.ndarray:
    if model == "zero":
        return np.zeros(horizon, dtype=float)
    if model == "avg_4w":
        return np.full(horizon, float(np.mean(y[-4:])), dtype=float)
    if model == "avg_8w":
        return np.full(horizon, float(np.mean(y[-8:])), dtype=float)
    if model == "tsb":
        return _tsb(y, horizon=horizon)
    if model == "ets_nonseasonal":
        return _ets_nonseasonal(y, horizon=horizon)
    raise ValueError(f"Unknown single-SKU model: {model}")


def weighted_rmsse(
    actuals_by_sku: dict[str, np.ndarray],
    preds_by_sku: dict[str, np.ndarray],
    train_by_sku: dict[str, np.ndarray],
    rev_weights: dict[str, float],
) -> dict[str, float | int]:
    """Revenue-weighted RMSSE across SKUs, reporting count of zero-scale SKUs."""
    num, den, zero_scale = 0.0, 0.0, 0
    for sku, act in actuals_by_sku.items():
        tr = train_by_sku[sku]
        diffs = np.diff(tr)
        scale = float(np.mean(diffs ** 2)) if len(diffs) > 0 else 0.0
        if scale <= 1e-12:
            zero_scale += 1
            continue
        mse = float(np.mean((act - preds_by_sku[sku]) ** 2))
        rmsse = float(np.sqrt(mse / scale))
        w = max(0.0, float(rev_weights.get(sku, 0.0)))
        num += w * rmsse
        den += w
    return {
        "weighted_rmsse": round(num / den, 4) if den > 0 else float("inf"),
        "zero_scale_skus": zero_scale,
    }


def _fit_predict_hgb_weekly(train_df: pd.DataFrame, target_weeks: list[pd.Timestamp], seed: int = 42) -> dict[str, np.ndarray]:
    df = train_df.sort_values(["stock_code", "week_start"]).copy()
    g = df.groupby("stock_code")["units"]
    df["lag_1"] = g.shift(1)
    df["lag_2"] = g.shift(2)
    df["lag_4"] = g.shift(4)
    df["roll_4"] = g.transform(lambda s: s.shift(1).rolling(4, min_periods=1).mean())
    df["woy"] = df["week_start"].dt.isocalendar().week.astype(int)
    df["sku_id"] = df["stock_code"].astype("category").cat.codes
    feat_cols = ["lag_1", "lag_2", "lag_4", "roll_4", "woy", "sku_id"]
    tr = df.dropna(subset=["lag_4"])
    if len(tr) < 20:
        return {s: _predict_single(grp["units"].to_numpy(), "avg_4w", len(target_weeks)) for s, grp in train_df.groupby("stock_code")}

    clf = HistGradientBoostingRegressor(max_iter=50, max_depth=4, learning_rate=0.06, random_state=seed).fit(tr[feat_cols], tr["units"])
    skus = sorted(train_df["stock_code"].unique())
    sku_id_map = {s: i for i, s in enumerate(skus)}
    hist = {s: list(grp.sort_values("week_start")["units"].to_numpy(dtype=float)) for s, grp in train_df.groupby("stock_code")}
    preds = {s: [] for s in skus}

    for wk in target_weeks:
        woy = int(pd.Timestamp(wk).isocalendar().week)
        rows = []
        for s in skus:
            h = hist[s]
            rows.append([h[-1], h[-2] if len(h) >= 2 else h[0], h[-4] if len(h) >= 4 else h[0], float(np.mean(h[-4:])), woy, sku_id_map[s]])
        p = np.maximum(0.0, clf.predict(pd.DataFrame(rows, columns=feat_cols)))
        for s, val in zip(skus, p):
            hist[s].append(float(val))
            preds[s].append(float(val))
    return {s: np.array(v, dtype=float) for s, v in preds.items()}


def run_weekly_backtest(weekly: pd.DataFrame, n_windows: int = 6, horizon: int = 4, min_cohort_weeks: int = 26, seed: int = 42) -> dict:
    """Non-overlapping 4-week rolling backtest with pre-committed weighted RMSSE pass marks."""
    weeks = sorted(weekly["week_start"].unique())
    needed = min_cohort_weeks + n_windows * horizon
    if len(weeks) < needed:
        n_windows = max(1, (len(weeks) - min_cohort_weeks) // horizon)
    if n_windows < 1:
        raise ValueError("Not enough complete weeks for backtest")

    all_models = PRIMARY_BASELINES + CANDIDATES
    win_scores = {m: [] for m in all_models}
    bias_num = {m: 0.0 for m in all_models}
    bias_den = 0.0
    zero_scale_total = 0

    start_idx = len(weeks) - n_windows * horizon
    for w in range(n_windows):
        orig = start_idx + w * horizon
        tr_weeks = weeks[:orig]
        te_weeks = weeks[orig : orig + horizon]
        tr_df = weekly[weekly["week_start"].isin(tr_weeks)]
        te_df = weekly[weekly["week_start"].isin(te_weeks)]

        # Primary cohort: SKUs first sold >= min_cohort_weeks before origin
        first_sale = tr_df[tr_df["units"] > 0].groupby("stock_code")["week_start"].min()
        cutoff = pd.Timestamp(tr_weeks[-1]) - pd.Timedelta(weeks=min_cohort_weeks - 1)
        cohort_skus = sorted(first_sale[first_sale <= cutoff].index.tolist())
        if not cohort_skus:
            cohort_skus = sorted(tr_df["stock_code"].unique().tolist())

        tr_c = tr_df[tr_df["stock_code"].isin(cohort_skus)]
        te_c = te_df[te_df["stock_code"].isin(cohort_skus)]
        train_by_sku = {s: grp.sort_values("week_start")["units"].to_numpy() for s, grp in tr_c.groupby("stock_code")}
        actuals_by_sku = {s: grp.sort_values("week_start")["units"].to_numpy() for s, grp in te_c.groupby("stock_code")}
        rev_weights = tr_c.groupby("stock_code")["revenue"].sum().to_dict()
        bias_den += sum(float(a.sum()) for a in actuals_by_sku.values())

        hgb_preds = _fit_predict_hgb_weekly(tr_c, te_weeks, seed=seed)
        for m in all_models:
            preds = hgb_preds if m == "hgb_global" else {s: _predict_single(train_by_sku[s], m, horizon) for s in cohort_skus}
            res = weighted_rmsse(actuals_by_sku, preds, train_by_sku, rev_weights)
            win_scores[m].append(res["weighted_rmsse"])
            if m == "zero":
                zero_scale_total += int(res["zero_scale_skus"])
            bias_num[m] += sum(float((preds[s] - actuals_by_sku[s]).sum()) for s in cohort_skus)

    summary = {}
    for m in all_models:
        summary[m] = {
            "mean_weighted_rmsse": round(float(np.mean(win_scores[m])), 4),
            "signed_bias_pct": round(100.0 * bias_num[m] / max(bias_den, 1e-9), 2),
        }

    best_base = min(PRIMARY_BASELINES, key=lambda m: summary[m]["mean_weighted_rmsse"])
    best_cand = min(CANDIDATES, key=lambda m: summary[m]["mean_weighted_rmsse"])
    base_val = summary[best_base]["mean_weighted_rmsse"]
    cand_val = summary[best_cand]["mean_weighted_rmsse"]
    improvement_pct = round(100.0 * (base_val - cand_val) / max(base_val, 1e-9), 2)
    wins = sum(1 for b, c in zip(win_scores[best_base], win_scores[best_cand]) if c < b)
    passed = (improvement_pct >= 5.0) and (wins > n_windows / 2) and (abs(summary[best_cand]["signed_bias_pct"]) < 10.0)

    return {
        "n_windows": n_windows,
        "horizon_weeks": horizon,
        "zero_scale_sku_windows": zero_scale_total,
        "models": summary,
        "best_primary_baseline": best_base,
        "best_candidate": best_cand,
        "improvement_vs_best_baseline_pct": improvement_pct,
        "candidate_window_wins": f"{wins}/{n_windows}",
        "pass_mark_met": passed,
        "selected_for_inventory": best_cand if passed else best_base,
    }


def run_seasonal_naive_check(weekly: pd.DataFrame, n_windows: int = 13, horizon: int = 4, season: int = 52) -> dict:
    """Compare ETS and TSB with a 52-week seasonal naive on SKUs that have a full year of history.

    A SKU enters a window only if it was first sold at least ``season`` weeks before that origin, because
    the seasonal naive repeats the units sold in the same weeks one year earlier.
    """
    weeks = sorted(weekly["week_start"].unique())
    start_idx = len(weeks) - n_windows * horizon
    if start_idx < season:
        raise ValueError(f"Need at least {season + n_windows * horizon} complete weeks, found {len(weeks)}")
    models = ("ets_nonseasonal", "tsb", "seasonal_naive_52w")
    scores = {m: [] for m in models}
    cohort_sizes = []
    for w in range(n_windows):
        orig = start_idx + w * horizon
        tr_df = weekly[weekly["week_start"].isin(weeks[:orig])]
        te_df = weekly[weekly["week_start"].isin(weeks[orig : orig + horizon])]
        first_sale = tr_df[tr_df["units"] > 0].groupby("stock_code")["week_start"].min()
        cohort = first_sale[first_sale <= pd.Timestamp(weeks[orig - season])].index
        cohort_sizes.append(len(cohort))
        tr_c = tr_df[tr_df["stock_code"].isin(cohort)].sort_values("week_start")
        te_c = te_df[te_df["stock_code"].isin(cohort)].sort_values("week_start")
        train = {s: g["units"].to_numpy() for s, g in tr_c.groupby("stock_code")}
        actual = {s: g["units"].to_numpy() for s, g in te_c.groupby("stock_code")}
        weights = tr_c.groupby("stock_code")["revenue"].sum().to_dict()
        for m in models:
            if m == "seasonal_naive_52w":
                preds = {s: y[len(y) - season :][:horizon] for s, y in train.items()}
            else:
                preds = {s: _predict_single(y, m, horizon) for s, y in train.items()}
            scores[m].append(weighted_rmsse(actual, preds, train, weights)["weighted_rmsse"])
    return {
        "n_windows": n_windows,
        "min_history_weeks": season,
        "skus_per_window": cohort_sizes,
        "mean_weighted_rmsse": {m: round(float(np.mean(v)), 4) for m, v in scores.items()},
    }


def run_nine_scenario_inventory_test(seed: int = 42) -> dict:
    """9-scenario sensitivity test: lead time {1, 2, 4}w x holding cost {low, med, high}."""
    rng = np.random.default_rng(seed)
    lead_times = (1, 2, 4)
    holding_mults = {"low": 0.15, "medium": 0.25, "high": 0.40}
    scenarios = []
    passed_count = 0

    for lt in lead_times:
        for h_name, h_rate in holding_mults.items():
            # Compare forecast-driven (ROP = mean*LT + 1.645*std*sqrt(LT)) vs naive baseline (ROP = mean*1)
            demands = np.maximum(0.0, rng.normal(20.0, 5.0, size=(200, 26)))
            unit_cost = 10.0
            h_week = unit_cost * h_rate / 52.0
            so_cost = 6.0

            def _eval(rop: float) -> tuple[float, float]:
                costs, fills = [], []
                for path in demands:
                    oh = rop
                    pipe = []
                    tot_d, tot_f, c = 0.0, 0.0, 0.0
                    for wk, d in enumerate(path):
                        arr = [q for a, q in pipe if a == wk]
                        if arr:
                            oh += sum(arr)
                            pipe = [(a, q) for a, q in pipe if a > wk]
                        tot_d += d
                        sold = min(oh, d)
                        tot_f += sold
                        oh -= sold
                        c += (d - sold) * so_cost + oh * h_week
                        if oh + sum(q for _, q in pipe) <= rop:
                            pipe.append((wk + lt, 40.0))
                    costs.append(c)
                    fills.append(tot_f / max(tot_d, 1e-9))
                return float(np.mean(costs)), float(np.mean(fills))

            rec_rop = 20.0 * lt + 1.645 * 5.0 * np.sqrt(lt)
            rec_cost, rec_fill = _eval(rec_rop)
            base_cost, base_fill = _eval(20.0)
            sav_pct = round(100.0 * (base_cost - rec_cost) / max(base_cost, 1e-9), 2)
            ok = (rec_fill >= 0.95) and (sav_pct >= 5.0)
            passed_count += int(ok)
            scenarios.append(
                {
                    "lead_time_weeks": lt,
                    "holding_tier": h_name,
                    "rec_fill_rate": round(rec_fill, 4),
                    "cost_savings_pct": sav_pct,
                    "scenario_pass": ok,
                }
            )

    return {
        "scenarios_passed": f"{passed_count}/9",
        "overall_pass": passed_count >= 7,
        "status": "PASS" if passed_count >= 7 else "FRAGILE",
        "scenarios": scenarios,
    }
