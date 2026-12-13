"""Tests for SKU-level multi-model forecasting v2."""

import numpy as np

from retailpulse.demand import sku_daily_units
from retailpulse.forecast_v2 import MODELS, _croston_sba, forecast_skus
from retailpulse.pipeline import clean, synthetic


def test_croston_sba_intermittent_series():
    # Intermittent demand: 10 units every 5 days -> true rate 2.0/day
    y = np.array([10, 0, 0, 0, 0] * 12, dtype=float)
    pred = _croston_sba(y, horizon=7, alpha=0.15)
    assert pred.shape == (7,)
    assert 1.5 <= pred[0] <= 2.2


def test_forecast_skus_outputs_all_horizons_and_intervals():
    cleaned, _ = clean(synthetic(seed=42, days=180))
    daily = sku_daily_units(cleaned)
    future, metrics = forecast_skus(daily, horizons=(7, 30, 90), top_n_skus=6, seed=42)

    assert metrics["selected_model"] in MODELS
    assert set(metrics["holdout"].keys()) == set(MODELS)
    assert set(future["horizon"].unique()) == {7, 30, 90}
    assert (future["p10"] <= future["p50"] + 1e-6).all()
    assert (future["p50"] <= future["p90"] + 1e-6).all()
    assert (future["p10"] >= 0).all()
