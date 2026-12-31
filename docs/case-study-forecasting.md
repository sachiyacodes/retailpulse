# RetailPulse — Weekly SKU Forecasting Case Study (UCI Online Retail II)

> **Headline:** *ETS improved on TSB by only 1.05%, so I kept the baseline.*  
> **Status:** Forecasting study complete. **Inventory policy simulation is not yet validated** and is excluded from this report until the simulator passes constant-demand, lead-time + review-period, on-order position, and multi-week safety-stock checks.

## 1. Question & Target
- **Question:** Can weekly SKU sales be forecast at least 5% better (by revenue-weighted RMSSE) than simple baselines over a 4-week horizon?
- **Target:** Recorded units sold per SKU per complete Monday–Sunday week (not true demand, because stockouts are unobserved).
- **Dataset:** UCI Online Retail II (id 502, CC BY 4.0), Dec 2009 – Dec 2011. SHA-256: `bcbe73b35f5b7babf197fb0cb983a11f5d9ff929078d4aa53d171b1f2df2e980`.

## 2. Provenance & Methodological Disclosures
- **Not pre-registered:** The evaluation spec was **not** committed to Git before the first run (`spec_committed_before_first_run: false`). An initial run filtered to the top 200 SKUs by full-period revenue; the full-cohort run below (all SKUs first sold $\ge 26$ weeks before each origin) was a correction made after seeing that run.
- **Duplicate assumption & sensitivity:** Starting from **`1,067,371`** raw rows across both sheets, `22,523` cross-sheet Dec 2010 overlap rows were removed (leaving `1,044,848`). Within-sheet repeated lines totaled `12,133` (`6,865` in 2009–2010 + `5,268` in 2010–2011), of which **`321` fell inside the Dec 2010 cross-sheet overlap** and were already removed, leaving **`11,812` net** exact within-sheet duplicates removed by `pipeline.clean()`. Of those `11,812`, **`81` also failed other filters** (cancellations/invalid qty/price/non-merchandise), leaving **`11,731`** net valid repeated lines. **Sensitivity check (within-sheet repeated lines kept, `1,014,945` rows):** `tsb` weighted RMSSE = `0.5990`, `ets_nonseasonal` = `0.5926` (**1.07%** improvement vs **1.05%** deduplicated) — the **FAIL (< 5%) verdict does not change**.
- **Other exclusions:** `19,104` cancellations (`C` invoices), `4,699` non-merchandise codes, `3,393` invalid quantities, `2,626` invalid prices → **`1,003,214`** cleaned rows (`104` complete weeks).

## 3. Results (13 Non-Overlapping 4-Week Windows, Full $\ge 26$-Week Cohort)

| Model | Role | Mean Weighted RMSSE | WAPE | Signed Bias % |
|---|---|---:|---:|---:|
| `zero` | Primary baseline | `0.8036` | `1.0000` | `-100.00%` |
| `avg_4w` | Primary baseline | `0.6050` | `0.8424` | `+1.65%` |
| `avg_8w` | Primary baseline | `0.6059` | `0.8474` | `+2.77%` |
| **`tsb`** | **Best primary baseline** | **`0.5990`** | **`0.8586`** | **`+5.73%`** |
| `ets_nonseasonal` | Best candidate | `0.5927` | `0.8302` | `+2.53%` |
| `hgb_global` | Candidate (ML) | `0.7982` | `1.1260` | `+39.52%` |

- **Pass mark ($\ge 5\%$ lower weighted RMSSE than best primary baseline):** **FAIL.** `ets_nonseasonal` beat `tsb` by **1.05%** (winning 9/13 windows, bias `+2.53%`), short of the 5% threshold.
- **Decision:** Fall back to **`tsb`** and drop the candidate improvement claim.
- **Full-cohort 52-week seasonal-naive subset (13 windows):** `ets_nonseasonal` = **`0.5681`**, `tsb` = **`0.5735`**, `seasonal_naive_52w` = **`0.9102`** (both ETS and TSB beat 52-week seasonal naive). The subset is every SKU first sold at least 52 weeks before each origin.
- **Pre-origin ABC WAPE (`tsb` vs `ets_nonseasonal`):** A (`0.7706` vs `0.7475`), B (`1.0412` vs `1.0004`), C (`1.1983` vs `1.1524`).
- **TSB 90th-percentile diagnostics:** `89.78%` coverage, `6.5602` pinball loss, `19.51` mean width above p50.

### Reproduce these numbers
Download [UCI Online Retail II](https://archive.ics.uci.edu/dataset/502/online+retail+ii), save the workbook as `data/raw/online_retail_II.xlsx`, install the project (see the README), then run:

```bash
python scripts/run_uci2_backtest.py
```

Add `--checks` to also run the duplicate-sensitivity and 52-week seasonal-naive checks (this takes longer). The full report goes to `data/uci2/backtest_report_v2.json`. The headline values and both checks are saved in [uci2-headline.json](uci2-headline.json).

## 4. Known Gaps (Not Yet Done)
- XYZ variability breakdown and separate reporting for newer SKUs ($< 26$ weeks).
- Inventory simulator validation against the 5 sanity checks.
