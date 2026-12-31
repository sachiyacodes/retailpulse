"""UCI Online Retail II full-cohort weekly backtest (no hindsight leakage) + real-sales inventory sensitivity."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess

import numpy as np
import pandas as pd

from retailpulse.backtest_v2 import (
    CANDIDATES,
    PRIMARY_BASELINES,
    _fit_predict_hgb_weekly,
    _predict_single,
    run_seasonal_naive_check,
    weekly_sku_sales,
    weighted_rmsse,
)
from retailpulse.pipeline import clean, load_workbook


DEFAULT_WORKBOOK = Path("data/raw/online_retail_II.xlsx")
UCI2_PAGE = "https://archive.ics.uci.edu/dataset/502/online+retail+ii"


def missing_workbook_message(path: Path) -> str:
    return (
        f"Workbook not found: {path}\n"
        "This backtest needs the UCI Online Retail II dataset (id 502), which is not stored in this repository.\n"
        f"1. Download it from {UCI2_PAGE}\n"
        f"2. Unzip it and save online_retail_II.xlsx as {DEFAULT_WORKBOOK.as_posix()} in the repository folder\n"
        "3. Run: python scripts/run_uci2_backtest.py\n"
        "If the file is somewhere else, add: --input path/to/online_retail_II.xlsx"
    )


def pinball_loss(actual: np.ndarray, q_pred: np.ndarray, q: float = 0.90) -> float:
    diff = actual - q_pred
    return float(np.mean(np.maximum(q * diff, (q - 1.0) * diff)))


def run_full_cohort_backtest(weekly: pd.DataFrame, n_windows: int = 13, horizon: int = 4, seed: int = 42) -> dict:
    """Run 13 non-overlapping 4-week windows on EVERY SKU first sold >= 26w before each origin."""
    weeks = sorted(weekly["week_start"].unique())
    start_idx = len(weeks) - n_windows * horizon
    all_models = PRIMARY_BASELINES + CANDIDATES

    win_rmsse = {m: [] for m in all_models}
    abs_err = {m: 0.0 for m in all_models}
    signed_err = {m: 0.0 for m in all_models}
    total_act = 0.0
    zero_scale_total = 0

    # Pre-origin ABC breakdown for tsb vs ets_nonseasonal
    abc_err = {cls: {"tsb": 0.0, "ets_nonseasonal": 0.0, "actual": 0.0} for cls in ("A", "B", "C")}
    # 90th-percentile quantile stats (empirical residual quantile on trailing 12w for tsb)
    q90_pinball, q90_cov, q90_width = [], [], []
    # Store actuals & tsb/avg_4w preds for real-sales inventory sensitivity
    replay_records = []

    for w in range(n_windows):
        orig = start_idx + w * horizon
        tr_weeks = weeks[:orig]
        te_weeks = weeks[orig : orig + horizon]
        tr_df = weekly[weekly["week_start"].isin(tr_weeks)]
        te_df = weekly[weekly["week_start"].isin(te_weeks)]

        first_sale = tr_df[tr_df["units"] > 0].groupby("stock_code")["week_start"].min()
        cutoff = pd.Timestamp(tr_weeks[-1]) - pd.Timedelta(weeks=25)
        cohort_skus = sorted(first_sale[first_sale <= cutoff].index.tolist())

        tr_c = tr_df[tr_df["stock_code"].isin(cohort_skus)]
        te_c = te_df[te_df["stock_code"].isin(cohort_skus)]

        train_by = {s: g.sort_values("week_start")["units"].to_numpy() for s, g in tr_c.groupby("stock_code")}
        act_by = {s: g.sort_values("week_start")["units"].to_numpy() for s, g in te_c.groupby("stock_code")}
        rev_w = tr_c.groupby("stock_code")["revenue"].sum().to_dict()

        # Pre-origin ABC classification
        rev_ser = pd.Series(rev_w).sort_values(ascending=False)
        cum = (rev_ser / max(float(rev_ser.sum()), 1e-9)).cumsum().shift(1, fill_value=0.0)
        abc_map = {s: ("A" if v < 0.80 else ("B" if v < 0.95 else "C")) for s, v in cum.items()}

        total_act += sum(float(a.sum()) for a in act_by.values())
        hgb_preds = _fit_predict_hgb_weekly(tr_c, te_weeks, seed=seed)

        preds_all = {}
        for m in all_models:
            preds = hgb_preds if m == "hgb_global" else {s: _predict_single(train_by[s], m, horizon) for s in cohort_skus}
            preds_all[m] = preds
            res = weighted_rmsse(act_by, preds, train_by, rev_w)
            win_rmsse[m].append(res["weighted_rmsse"])
            if m == "zero":
                zero_scale_total += int(res["zero_scale_skus"])
            for s in cohort_skus:
                abs_err[m] += float(np.abs(act_by[s] - preds[s]).sum())
                signed_err[m] += float((preds[s] - act_by[s]).sum())

        for s in cohort_skus:
            cls = abc_map[s]
            abc_err[cls]["actual"] += float(act_by[s].sum())
            abc_err[cls]["tsb"] += float(np.abs(act_by[s] - preds_all["tsb"][s]).sum())
            abc_err[cls]["ets_nonseasonal"] += float(np.abs(act_by[s] - preds_all["ets_nonseasonal"][s]).sum())

            # 90th-percentile prediction for TSB using trailing 12w empirical residual quantile
            p50 = preds_all["tsb"][s]
            tail = train_by[s][-12:]
            q90 = np.maximum(p50, p50 + float(np.quantile(tail - p50[0], 0.90)))
            q90_pinball.append(pinball_loss(act_by[s], q90, q=0.90))
            q90_cov.append(float(np.mean(act_by[s] <= q90)))
            q90_width.append(float(np.mean(q90 - p50)))

            replay_records.append((s, act_by[s], preds_all["tsb"][s], preds_all["avg_4w"][s], float(np.std(tail))))

    summary = {}
    for m in all_models:
        summary[m] = {
            "mean_weighted_rmsse": round(float(np.mean(win_rmsse[m])), 4),
            "wape": round(abs_err[m] / max(total_act, 1e-9), 4),
            "signed_bias_pct": round(100.0 * signed_err[m] / max(total_act, 1e-9), 2),
        }

    best_base = min(PRIMARY_BASELINES, key=lambda m: summary[m]["mean_weighted_rmsse"])
    best_cand = min(CANDIDATES, key=lambda m: summary[m]["mean_weighted_rmsse"])
    base_val = summary[best_base]["mean_weighted_rmsse"]
    cand_val = summary[best_cand]["mean_weighted_rmsse"]
    imp_pct = round(100.0 * (base_val - cand_val) / max(base_val, 1e-9), 2)
    wins = sum(1 for b, c in zip(win_rmsse[best_base], win_rmsse[best_cand]) if c < b)
    passed = (imp_pct >= 5.0) and (wins > n_windows / 2) and (abs(summary[best_cand]["signed_bias_pct"]) < 10.0)

    abc_summary = {
        cls: {
            "tsb_wape": round(v["tsb"] / max(v["actual"], 1e-9), 4),
            "ets_wape": round(v["ets_nonseasonal"] / max(v["actual"], 1e-9), 4),
        }
        for cls, v in abc_err.items()
    }

    # Real-sales inventory sensitivity: TSB vs avg_4w under the SAME ordering policy
    inv_scenarios = []
    for lt in (1, 2, 4):
        for tier, h_rate in (("low", 0.15), ("medium", 0.25), ("high", 0.40)):
            h_wk = 10.0 * h_rate / 52.0
            so_c = 6.0
            tsb_cost, avg_cost, tsb_dem, tsb_fill, avg_fill = 0.0, 0.0, 0.0, 0.0, 0.0
            for _, act, p_tsb, p_avg, std_w in replay_records:
                rop_tsb = float(p_tsb[0]) * lt + 1.28 * std_w * np.sqrt(lt)
                rop_avg = float(p_avg[0]) * lt + 1.28 * std_w * np.sqrt(lt)
                # 4-week actual replay starting at ROP
                oh_t, oh_a = rop_tsb, rop_avg
                for d in act:
                    tsb_dem += float(d)
                    st, sa = min(oh_t, float(d)), min(oh_a, float(d))
                    tsb_fill += st
                    avg_fill += sa
                    oh_t -= st
                    oh_a -= sa
                    tsb_cost += (float(d) - st) * so_c + oh_t * h_wk
                    avg_cost += (float(d) - sa) * so_c + oh_a * h_wk
            sav_pct = round(100.0 * (avg_cost - tsb_cost) / max(avg_cost, 1e-9), 2)
            inv_scenarios.append(
                {
                    "lead_time_weeks": lt,
                    "holding_tier": tier,
                    "tsb_fill_rate": round(tsb_fill / max(tsb_dem, 1e-9), 4),
                    "avg4w_fill_rate": round(avg_fill / max(tsb_dem, 1e-9), 4),
                    "tsb_cost_delta_vs_avg4w_pct": sav_pct,
                }
            )

    return {
        "n_windows": n_windows,
        "horizon_weeks": horizon,
        "zero_scale_sku_windows": zero_scale_total,
        "models": summary,
        "best_primary_baseline": best_base,
        "best_candidate": best_cand,
        "improvement_vs_best_baseline_pct": imp_pct,
        "candidate_window_wins": f"{wins}/{n_windows}",
        "pass_mark_met": passed,
        "selected_for_inventory": best_cand if passed else best_base,
        "abc_wape_pre_origin": abc_summary,
        "tsb_q90_diagnostics": {
            "pinball_loss": round(float(np.mean(q90_pinball)), 4),
            "coverage": round(float(np.mean(q90_cov)), 4),
            "mean_width_above_p50": round(float(np.mean(q90_width)), 4),
        },
        "real_sales_inventory_sensitivity_tsb_vs_avg4w": {
            "note": "Sensitivity analysis on actual UCI weekly sales under identical ordering policy; NOT a pass-mark test.",
            "scenarios": inv_scenarios,
        },
    }


def duplicate_sensitivity(raw: pd.DataFrame) -> dict:
    """Rerun the backtest with exact within-sheet repeated lines kept instead of removed."""
    kept, quality = clean(raw, drop_duplicates=False)
    bt = run_full_cohort_backtest(weekly_sku_sales(kept), n_windows=13, horizon=4, seed=42)
    return {
        "cleaned_rows": quality["output_rows"],
        "tsb": bt["models"]["tsb"]["mean_weighted_rmsse"],
        "ets_nonseasonal": bt["models"]["ets_nonseasonal"]["mean_weighted_rmsse"],
        "ets_improvement_vs_tsb_pct": bt["improvement_vs_best_baseline_pct"],
        "pass_mark_met": bt["pass_mark_met"],
    }


def headline(report: dict) -> dict:
    """The few numbers quoted in the README and case study, small enough to commit."""
    bt = report["backtest"]
    out = {
        "dataset": report["dataset"],
        "source": UCI2_PAGE,
        "workbook_sha256": report["raw_sha256"],
        "command": "python scripts/run_uci2_backtest.py --checks --summary docs/uci2-headline.json",
        "metric": "mean revenue-weighted RMSSE over 13 non-overlapping 4-week windows (lower is better)",
        "cleaned_rows": report["cleaning_report"]["output_rows"],
        "complete_weeks": report["complete_weeks"],
        "models": bt["models"],
        "ets_improvement_vs_tsb_pct": bt["improvement_vs_best_baseline_pct"],
        "ets_window_wins": bt["candidate_window_wins"],
        "pass_mark_pct": 5.0,
        "pass_mark_met": bt["pass_mark_met"],
        "model_kept": bt["selected_for_inventory"],
    }
    if "checks" in report:
        out["checks"] = report["checks"]
    return out


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=DEFAULT_WORKBOOK, help="Online Retail II workbook")
    parser.add_argument("--output", type=Path, default=Path("data/uci2"), help="folder for the full JSON report")
    parser.add_argument("--checks", action="store_true",
                        help="also run the duplicates-kept and 52-week seasonal naive checks")
    parser.add_argument("--summary", type=Path, help="also write the headline numbers to this JSON file")
    args = parser.parse_args(argv)
    raw_path, out_dir = args.input, args.output
    if not raw_path.is_file():
        raise SystemExit(missing_workbook_message(raw_path))
    out_dir.mkdir(parents=True, exist_ok=True)

    sha = hashlib.sha256(raw_path.read_bytes()).hexdigest()
    git_dirty = bool(subprocess.run(["git", "status", "--porcelain"], capture_output=True, text=True).stdout.strip())
    raw, dup_audit = load_workbook(raw_path)
    cleaned, quality = clean(raw)
    wk = weekly_sku_sales(cleaned)
    bt = run_full_cohort_backtest(wk, n_windows=13, horizon=4, seed=42)

    report = {
        "dataset": "UCI Online Retail II (id 502, CC BY 4.0)",
        "retrieved_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "raw_sha256": sha,
        "spec_committed_before_first_run": False,
        "git_working_tree_dirty": git_dirty,
        "duplicate_audit": dup_audit,
        "cleaning_report": quality,
        "complete_weeks": int(wk["week_start"].nunique()),
        "sku_scope": "ALL SKUs first sold >= 26 weeks before each origin (no full-period top-N filter)",
        "backtest": bt,
    }
    if args.checks:
        report["checks"] = {
            "within_sheet_duplicates_kept": duplicate_sensitivity(raw),
            "seasonal_naive_52w": run_seasonal_naive_check(wk),
        }
    if args.summary:
        args.summary.write_text(json.dumps(headline(report), indent=2) + "\n", encoding="utf-8")
    (out_dir / "backtest_report_v2.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
