"""SKU-level multi-model demand forecasting with rolling-origin CV and prediction intervals."""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor


MODELS = ("seasonal_naive", "moving_average", "ets", "croston_sba", "hgb_global")


def _seasonal_naive(train: np.ndarray, horizon: int) -> np.ndarray:
    return np.resize(np.asarray(train[-7:], dtype=float), horizon)


def _moving_average(train: np.ndarray, horizon: int, window: int = 28) -> np.ndarray:
    val = float(np.mean(train[-min(len(train), window):]))
    return np.full(horizon, max(val, 0.0), dtype=float)


def _ets_weekly(train: np.ndarray, horizon: int, alpha: float = 0.2, gamma: float = 0.2) -> np.ndarray:
    """Additive weekly exponential smoothing (level + 7-day seasonality)."""
    y = np.asarray(train, dtype=float)
    season_len = 7
    if len(y) < 2 * season_len:
        return _moving_average(y, horizon)
    level = float(np.mean(y[:season_len]))
    seasonals = [float(y[i] - level) for i in range(season_len)]
    for t in range(season_len, len(y)):
        idx = t % season_len
        prev_level = level
        level = alpha * (y[t] - seasonals[idx]) + (1.0 - alpha) * prev_level
        seasonals[idx] = gamma * (y[t] - level) + (1.0 - gamma) * seasonals[idx]
    preds = np.array([max(0.0, level + seasonals[(len(y) + h) % season_len]) for h in range(horizon)])
    return preds


def _croston_sba(train: np.ndarray, horizon: int, alpha: float = 0.15) -> np.ndarray:
    """Syntetos-Boylan Approximation (bias-corrected Croston) for intermittent demand."""
    y = np.asarray(train, dtype=float)
    nz_idx = np.flatnonzero(y > 0)
    if len(nz_idx) == 0:
        return np.zeros(horizon, dtype=float)
    z = float(y[nz_idx[0]])
    p = float(nz_idx[0] + 1)
    q = 1
    for t in range(nz_idx[0] + 1, len(y)):
        if y[t] > 0:
            z = alpha * y[t] + (1.0 - alpha) * z
            p = alpha * q + (1.0 - alpha) * p
            q = 1
        else:
            q += 1
    rate = (1.0 - alpha / 2.0) * (z / max(p, 1.0))
    return np.full(horizon, max(rate, 0.0), dtype=float)


def _stat_predict_with_intervals(train: np.ndarray, horizon: int, model: str) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return (p10, p50, p90) for a single-SKU statistical model using empirical residual quantiles."""
    fn = {
        "seasonal_naive": _seasonal_naive,
        "moving_average": _moving_average,
        "ets": _ets_weekly,
        "croston_sba": _croston_sba,
    }[model]
    p50 = fn(train, horizon)
    # Estimate residual spread from the trailing window
    window = min(len(train), 56)
    tail = train[-window:]
    if len(tail) >= 14:
        fitted = np.array([fn(train[: len(train) - window + i], 1)[0] for i in range(7, window)])
        residuals = tail[7:] - fitted
        q10 = float(np.quantile(residuals, 0.10))
        q90 = float(np.quantile(residuals, 0.90))
    else:
        std = float(np.std(tail))
        q10, q90 = -1.28 * std, 1.28 * std
    p10 = np.maximum(0.0, p50 + q10)
    p90 = np.maximum(p50, p50 + q90)
    return p10, p50, p90


def _build_global_features(daily: pd.DataFrame) -> pd.DataFrame:
    """Build strictly causal lag and calendar features for global gradient boosting."""
    df = daily.sort_values(["stock_code", "date"]).copy()
    g = df.groupby("stock_code")["units"]
    df["lag_1"] = g.shift(1)
    df["lag_7"] = g.shift(7)
    df["lag_14"] = g.shift(14)
    df["lag_28"] = g.shift(28)
    df["roll_mean_7"] = g.transform(lambda s: s.shift(1).rolling(7, min_periods=1).mean())
    df["roll_mean_28"] = g.transform(lambda s: s.shift(1).rolling(28, min_periods=1).mean())
    df["roll_std_28"] = g.transform(lambda s: s.shift(1).rolling(28, min_periods=2).std()).fillna(0.0)
    df["dayofweek"] = df["date"].dt.dayofweek
    df["day"] = df["date"].dt.day
    df["month"] = df["date"].dt.month
    df["is_weekend"] = (df["dayofweek"] >= 5).astype(int)
    df["sku_code_id"] = df["stock_code"].astype("category").cat.codes
    return df


FEATURE_COLS = [
    "lag_1", "lag_7", "lag_14", "lag_28",
    "roll_mean_7", "roll_mean_28", "roll_std_28",
    "dayofweek", "day", "month", "is_weekend", "sku_code_id",
]


def _fit_predict_hgb_global(
    train_daily: pd.DataFrame,
    horizon: int,
    seed: int = 42,
) -> pd.DataFrame:
    """Train global HistGradientBoosting models (p10, p50, p90) and recursively forecast."""
    feat = _build_global_features(train_daily).dropna(subset=["lag_28"]).copy()
    if len(feat) < 30:
        # Fallback if history is too short
        rows = []
        last_date = train_daily["date"].max()
        future_dates = pd.date_range(last_date + pd.Timedelta(days=1), periods=horizon, freq="D")
        for sku, grp in train_daily.groupby("stock_code"):
            p10, p50, p90 = _stat_predict_with_intervals(grp.sort_values("date")["units"].to_numpy(), horizon, "moving_average")
            for d, lo, mid, hi in zip(future_dates, p10, p50, p90):
                rows.append({"stock_code": sku, "date": d, "p10": lo, "p50": mid, "p90": hi})
        return pd.DataFrame(rows)

    X = feat[FEATURE_COLS]
    y = feat["units"].to_numpy(dtype=float)

    common = dict(max_iter=80, max_depth=5, learning_rate=0.06, random_state=seed, min_samples_leaf=10)
    m_p50 = HistGradientBoostingRegressor(loss="squared_error", **common).fit(X, y)
    m_p10 = HistGradientBoostingRegressor(loss="quantile", quantile=0.10, **common).fit(X, y)
    m_p90 = HistGradientBoostingRegressor(loss="quantile", quantile=0.90, **common).fit(X, y)

    # Recursive multi-step forecast per SKU
    skus = sorted(train_daily["stock_code"].unique())
    sku_to_id = {s: i for i, s in enumerate(skus)}
    histories = {
        s: list(grp.sort_values("date")["units"].to_numpy(dtype=float))
        for s, grp in train_daily.groupby("stock_code")
    }
    last_date = train_daily["date"].max()
    future_dates = pd.date_range(last_date + pd.Timedelta(days=1), periods=horizon, freq="D")

    rows = []
    for d in future_dates:
        step_feats = []
        for s in skus:
            h = histories[s]
            step_feats.append([
                h[-1],
                h[-7] if len(h) >= 7 else h[0],
                h[-14] if len(h) >= 14 else h[0],
                h[-28] if len(h) >= 28 else h[0],
                float(np.mean(h[-7:])),
                float(np.mean(h[-28:])),
                float(np.std(h[-28:], ddof=1)) if len(h) >= 2 else 0.0,
                d.dayofweek,
                d.day,
                d.month,
                int(d.dayofweek >= 5),
                sku_to_id[s],
            ])
        X_step = pd.DataFrame(step_feats, columns=FEATURE_COLS)
        pred_50 = np.maximum(0.0, m_p50.predict(X_step))
        pred_10 = np.maximum(0.0, np.minimum(pred_50, m_p10.predict(X_step)))
        pred_90 = np.maximum(pred_50, m_p90.predict(X_step))
        for s, lo, mid, hi in zip(skus, pred_10, pred_50, pred_90):
            histories[s].append(float(mid))
            rows.append({"stock_code": s, "date": d, "p10": float(lo), "p50": float(mid), "p90": float(hi)})
    return pd.DataFrame(rows)


def score_sku_predictions(
    actual: np.ndarray,
    p50: np.ndarray,
    p10: np.ndarray | None = None,
    p90: np.ndarray | None = None,
    naive_mae: float | None = None,
) -> dict[str, float | None]:
    actual = np.asarray(actual, dtype=float)
    p50 = np.asarray(p50, dtype=float)
    err = np.abs(actual - p50)
    mae = float(err.mean())
    rmse = float(np.sqrt(np.mean((actual - p50) ** 2)))
    denom = float(np.abs(actual).sum())
    wape = float(err.sum() / denom) if denom > 0 else None
    bias = float((p50 - actual).mean())
    mase = float(mae / naive_mae) if naive_mae and naive_mae > 0 else None
    coverage = None
    if p10 is not None and p90 is not None:
        coverage = float(np.mean((actual >= p10) & (actual <= p90)))
    return {
        "mae": round(mae, 4),
        "rmse": round(rmse, 4),
        "wape": round(wape, 4) if wape is not None else None,
        "mase": round(mase, 4) if mase is not None else None,
        "bias": round(bias, 4),
        "coverage_80": round(coverage, 4) if coverage is not None else None,
    }


def forecast_skus(
    daily: pd.DataFrame,
    horizons: tuple[int, ...] = (7, 30, 90),
    top_n_skus: int = 20,
    seed: int = 42,
) -> tuple[pd.DataFrame, dict]:
    """Evaluate models with rolling-origin CV + holdout and produce SKU forecasts for all horizons."""
    if daily.empty:
        raise ValueError("Daily SKU demand frame is empty")
    top_skus = (
        daily.groupby("stock_code")["revenue"]
        .sum()
        .sort_values(ascending=False)
        .head(top_n_skus)
        .index.tolist()
    )
    sub = daily[daily["stock_code"].isin(top_skus)].sort_values(["stock_code", "date"]).copy()
    dates = sorted(sub["date"].unique())
    n_days = len(dates)

    # Use a 14-day evaluation horizon for CV + holdout so 1-year series have room for 3 folds + holdout
    eval_h = min(14, max(7, n_days // 12))
    if n_days < 28 + 4 * eval_h:
        raise ValueError(f"Need at least {28 + 4 * eval_h} calendar days for SKU forecasting")

    dev_dates = dates[:-eval_h]
    holdout_dates = dates[-eval_h:]
    holdout_df = sub[sub["date"].isin(holdout_dates)].sort_values(["stock_code", "date"])

    # Compute seasonal naive MAE on development folds for MASE denominator
    cv_records = []
    for fold in range(3):
        end_idx = len(dev_dates) - (3 - fold) * eval_h
        tr_dates = dev_dates[:end_idx]
        va_dates = dev_dates[end_idx : end_idx + eval_h]
        tr_df = sub[sub["date"].isin(tr_dates)]
        va_df = sub[sub["date"].isin(va_dates)].sort_values(["stock_code", "date"])

        # Evaluate each model
        naive_mae_fold = None
        for model in MODELS:
            if model == "hgb_global":
                pred_df = _fit_predict_hgb_global(tr_df, eval_h, seed=seed)
            else:
                rows = []
                for sku, grp in tr_df.groupby("stock_code"):
                    p10, p50, p90 = _stat_predict_with_intervals(grp["units"].to_numpy(), eval_h, model)
                    for d, lo, mid, hi in zip(va_dates, p10, p50, p90):
                        rows.append({"stock_code": sku, "date": d, "p10": lo, "p50": mid, "p90": hi})
                pred_df = pd.DataFrame(rows)

            merged = va_df.merge(pred_df, on=["stock_code", "date"], how="inner")
            sc = score_sku_predictions(
                merged["units"].to_numpy(),
                merged["p50"].to_numpy(),
                merged["p10"].to_numpy(),
                merged["p90"].to_numpy(),
                naive_mae=naive_mae_fold,
            )
            if model == "seasonal_naive":
                naive_mae_fold = sc["mae"]
                sc["mase"] = 1.0
            cv_records.append(
                {
                    "model": model,
                    "fold": fold + 1,
                    "train_end": str(pd.Timestamp(tr_dates[-1]).date()),
                    "test_start": str(pd.Timestamp(va_dates[0]).date()),
                    "test_end": str(pd.Timestamp(va_dates[-1]).date()),
                    **sc,
                }
            )

    # Select winner by lowest mean CV WAPE (fallback to MAE)
    def _cv_key(m: str) -> float:
        vals = [r["wape"] if r["wape"] is not None else r["mae"] for r in cv_records if r["model"] == m]
        return float(np.mean(vals))

    winner = min(MODELS, key=_cv_key)

    # Final holdout evaluation (touched once)
    dev_df = sub[sub["date"].isin(dev_dates)]
    holdout_scores = {}
    naive_holdout_mae = None
    for model in MODELS:
        if model == "hgb_global":
            pred_df = _fit_predict_hgb_global(dev_df, eval_h, seed=seed)
        else:
            rows = []
            for sku, grp in dev_df.groupby("stock_code"):
                p10, p50, p90 = _stat_predict_with_intervals(grp["units"].to_numpy(), eval_h, model)
                for d, lo, mid, hi in zip(holdout_dates, p10, p50, p90):
                    rows.append({"stock_code": sku, "date": d, "p10": lo, "p50": mid, "p90": hi})
            pred_df = pd.DataFrame(rows)
        merged = holdout_df.merge(pred_df, on=["stock_code", "date"], how="inner")
        sc = score_sku_predictions(
            merged["units"].to_numpy(),
            merged["p50"].to_numpy(),
            merged["p10"].to_numpy(),
            merged["p90"].to_numpy(),
            naive_mae=naive_holdout_mae,
        )
        if model == "seasonal_naive":
            naive_holdout_mae = sc["mae"]
            sc["mase"] = 1.0
        holdout_scores[model] = sc

    # Produce future forecasts for all requested horizons using the winning model
    max_h = max(horizons)
    if winner == "hgb_global":
        full_pred = _fit_predict_hgb_global(sub, max_h, seed=seed)
    else:
        last_date = pd.Timestamp(dates[-1])
        future_dates = pd.date_range(last_date + pd.Timedelta(days=1), periods=max_h, freq="D")
        rows = []
        for sku, grp in sub.groupby("stock_code"):
            p10, p50, p90 = _stat_predict_with_intervals(grp["units"].to_numpy(), max_h, winner)
            for d, lo, mid, hi in zip(future_dates, p10, p50, p90):
                rows.append({"stock_code": sku, "date": d, "p10": lo, "p50": mid, "p90": hi})
        full_pred = pd.DataFrame(rows)

    horizon_frames = []
    for h in horizons:
        cutoff = pd.Timestamp(dates[-1]) + pd.Timedelta(days=h)
        part = full_pred[full_pred["date"] <= cutoff].copy()
        part["horizon"] = int(h)
        part["model"] = winner
        horizon_frames.append(part)

    future_all = pd.concat(horizon_frames, ignore_index=True)
    for col in ("p10", "p50", "p90"):
        future_all[col] = future_all[col].round(4)

    metrics = {
        "selected_model": winner,
        "skus_evaluated": len(top_skus),
        "eval_horizon_days": eval_h,
        "forecast_horizons": list(horizons),
        "selection_rule": "lowest mean WAPE across 3 rolling-origin CV folds before final holdout",
        "holdout_start": str(pd.Timestamp(holdout_dates[0]).date()),
        "holdout_end": str(pd.Timestamp(holdout_dates[-1]).date()),
        "cv_folds": cv_records,
        "holdout": holdout_scores,
    }
    return future_all[["stock_code", "date", "horizon", "p10", "p50", "p90", "model"]], metrics
