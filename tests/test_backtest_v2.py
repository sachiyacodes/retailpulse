"""Tests for RetailPulse v2.1 weekly weighted RMSSE backtest and 9-scenario inventory sensitivity."""

from retailpulse.backtest_v2 import run_nine_scenario_inventory_test, run_weekly_backtest, weekly_sku_sales
from retailpulse.pipeline import clean, synthetic


def test_weekly_backtest_and_pass_mark_logic():
    cleaned, _ = clean(synthetic(seed=42, days=365))
    wk = weekly_sku_sales(cleaned)
    res = run_weekly_backtest(wk, n_windows=4, horizon=4, min_cohort_weeks=26, seed=42)
    assert res["best_primary_baseline"] in {"zero", "avg_4w", "avg_8w", "tsb"}
    assert res["selected_for_inventory"] in res["models"]


def test_nine_scenario_inventory_sensitivity():
    res = run_nine_scenario_inventory_test(seed=42)
    assert len(res["scenarios"]) == 9
    assert res["status"] in {"PASS", "FRAGILE"}
