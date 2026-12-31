"""Tests for the Online Retail II backtest script, its extra checks, and the committed headline numbers."""

import importlib.util
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from retailpulse.backtest_v2 import run_seasonal_naive_check

ROOT = Path(__file__).resolve().parents[1]


def load_script():
    spec = importlib.util.spec_from_file_location("run_uci2_backtest", ROOT / "scripts" / "run_uci2_backtest.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_missing_workbook_explains_what_to_do(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit) as stop:
        load_script().main([])
    message = str(stop.value)
    assert "archive.ics.uci.edu/dataset/502" in message
    assert "data/raw/online_retail_II.xlsx" in message
    assert "python scripts/run_uci2_backtest.py" in message
    assert not (tmp_path / "data").exists()


def test_seasonal_check_uses_same_weeks_last_year_and_full_year_skus():
    weeks = pd.date_range("2020-01-06", periods=64, freq="7D")
    year = np.random.default_rng(1).integers(1, 50, 52).astype(float)
    frames = []
    for sku, units in {"yearly": np.resize(year, 64), "too_new": np.r_[np.zeros(30), np.full(34, 9.0)]}.items():
        frames.append(pd.DataFrame({"stock_code": sku, "week_start": weeks, "units": units, "revenue": units}))
    res = run_seasonal_naive_check(pd.concat(frames, ignore_index=True), n_windows=3)
    assert res["skus_per_window"] == [1, 1, 1]
    assert res["mean_weighted_rmsse"]["seasonal_naive_52w"] == 0.0
    assert res["mean_weighted_rmsse"]["tsb"] > 0


def test_published_numbers_match_committed_headline():
    saved = json.loads((ROOT / "docs" / "uci2-headline.json").read_text(encoding="utf-8"))
    study = (ROOT / "docs" / "case-study-forecasting.md").read_text(encoding="utf-8")
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for model, row in saved["models"].items():
        line = next(x for x in study.splitlines() if x.startswith("|") and f"`{model}`" in x)
        assert f"{row['mean_weighted_rmsse']:.4f}" in line and f"{row['wape']:.4f}" in line
    seasonal = saved["checks"]["seasonal_naive_52w"]["mean_weighted_rmsse"]
    assert all(f"{value:.4f}" in study for value in seasonal.values())
    assert f"{saved['checks']['within_sheet_duplicates_kept']['ets_improvement_vs_tsb_pct']}%" in study
    for text in (f"{saved['cleaned_rows']:,}", "0.5927", "0.5990", f"{saved['ets_improvement_vs_tsb_pct']}%"):
        assert text in readme and text in study
