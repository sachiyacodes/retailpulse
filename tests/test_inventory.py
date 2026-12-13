"""Tests for inventory engine and Monte Carlo policy simulation."""

from retailpulse.demand import classify_skus, sku_daily_units
from retailpulse.inventory import compute_reorder_plan, economic_order_quantity, safety_stock
from retailpulse.inventory_synth import build_inventory_snapshot
from retailpulse.pipeline import clean, synthetic
from retailpulse.simulate import simulate_policies


def test_safety_stock_zero_when_no_uncertainty():
    assert safety_stock(10.0, 0.0, 7.0, 0.0, service_level=0.95) == 0.0
    assert safety_stock(10.0, 2.0, 7.0, 1.0, 0.99) > safety_stock(10.0, 2.0, 7.0, 1.0, 0.90)


def test_eoq_matches_closed_form():
    # sqrt(2 * 1000 * 20 / 4) = sqrt(10000) = 100
    assert economic_order_quantity(1000.0, 20.0, 4.0, moq=1) == 100
    assert economic_order_quantity(1000.0, 20.0, 4.0, moq=150) == 150


def test_reorder_plan_and_simulation_reproducible():
    cleaned, _ = clean(synthetic(seed=42, days=120))
    daily = sku_daily_units(cleaned)
    classes = classify_skus(cleaned, daily)
    suppliers, snapshot = build_inventory_snapshot(classes, cleaned["invoice_date"].max(), seed=42)
    plan = compute_reorder_plan(classes, snapshot, suppliers)

    assert len(plan) == len(classes)
    assert set(plan["status_flag"]).issubset({"AT_RISK", "REORDER_NOW", "OVERSTOCK", "DEAD_STOCK", "HEALTHY"})
    assert (plan["reason"].str.len() > 0).all()

    sim1 = simulate_policies(plan, snapshot, suppliers, horizon_days=30, n_paths=40, seed=7)
    sim2 = simulate_policies(plan, snapshot, suppliers, horizon_days=30, n_paths=40, seed=7)
    assert sim1 == sim2
    assert 0.0 <= sim1["recommended_policy"]["mean_fill_rate"] <= 1.0
    assert sim1["recommended_policy"]["mean_fill_rate"] >= sim1["naive_baseline_policy"]["mean_fill_rate"]
