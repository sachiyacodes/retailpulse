# RetailPulse

RetailPulse turns shop transaction lines into a sales dashboard, a PostgreSQL warehouse and tested forecasts. Use it to explore retail sales from raw file to dashboard, or to see how a forecast is checked fairly against simple baselines.

The demo uses made-up (synthetic) data, so it runs without a dataset, an account or a database.

![RetailPulse dashboard using synthetic demonstration data](docs/dashboard-desktop.png)

## Quick start

You need Git and Python 3.11 or newer (3.12 is tested).

**Windows PowerShell**

```powershell
git clone https://github.com/sachiyacodes/retailpulse.git
cd retailpulse
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m retailpulse.pipeline
.\.venv\Scripts\python.exe -m streamlit run src/retailpulse/dashboard.py
```

**macOS or Linux**

```bash
git clone https://github.com/sachiyacodes/retailpulse.git
cd retailpulse
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
python -m retailpulse.pipeline
python -m streamlit run src/retailpulse/dashboard.py
```

Open the address Streamlit prints, usually `http://localhost:8501`. Ctrl+C stops it. In the commands below, Windows users can replace `python` with `.\.venv\Scripts\python.exe`.

If a newer package causes trouble, run `python -m pip install -r requirements-lock.txt` first to get the exact tested versions. The files the pipeline writes are listed in the [data dictionary](docs/data-dictionary.md#output-files).

## Results on real data

*ETS improved on TSB by only 1.05%, so I kept the baseline.*

This is a weekly sales forecast per product on UCI Online Retail II: 1,003,214 cleaned rows, tested on 13 separate 4-week windows. RMSSE is the forecast error; lower is better.

| Model | Role | Weighted RMSSE |
|---|---|---:|
| ETS (exponential smoothing) | Best candidate | 0.5927 |
| TSB (for irregular sales) | Best baseline, kept | 0.5990 |

ETS won 9 of 13 windows but missed the 5% improvement set as the pass mark. The test plan was not committed before the first run; the [case study](docs/case-study-forecasting.md) explains this and gives the full table. The numbers are saved in [docs/uci2-headline.json](docs/uci2-headline.json).

**Reproduce the table**

1. Download [Online Retail II from UCI (dataset 502)](https://archive.ics.uci.edu/dataset/502/online+retail+ii).
2. Unzip it and save `online_retail_II.xlsx` in the folder `data/raw/`.
3. Run this command, which takes a few minutes:

```bash
python scripts/run_uci2_backtest.py
```

## Use your own or UCI data

`--input` accepts a CSV or XLSX file in the layout of [Online Retail (dataset 352)](https://archive.ics.uci.edu/dataset/352/online+retail) or [Online Retail II (dataset 502)](https://archive.ics.uci.edu/dataset/502/online+retail+ii):

```bash
python -m retailpulse.pipeline --input data/raw/online_retail_II.xlsx --output data/my_run
```

`--download-uci` fetches dataset 352 for you. Prices must be in GBP and the dates must cover at least 84 days. Column rules are in the [data dictionary](docs/data-dictionary.md).

To open that run in the dashboard, set `RETAILPULSE_DATA_DIR` first:

```powershell
$env:RETAILPULSE_DATA_DIR = 'data/my_run'    # Windows PowerShell
```

```bash
export RETAILPULSE_DATA_DIR=data/my_run      # macOS or Linux
```

## More guides

- [PostgreSQL and SQL](docs/sql-guide.md): star schema, loader and 14 analysis views. Needs Docker.
- [Forecasting method](docs/forecasting.md) for daily revenue, and the [case study](docs/case-study-forecasting.md) for weekly product sales.
- [Architecture](docs/architecture.md), [Docker](docs/deployment.md) and [Power BI](docs/power-bi.md) guides. No finished `.pbix` file is included.
- [Verification report](docs/verification.md): what was checked, when and where.
- [Inventory assumptions](docs/inventory-assumptions.md) and [publishing your own copy](docs/publishing.md).

## Run the checks

```bash
python -m pytest -q
python -m ruff check .
```

The PostgreSQL test is skipped unless `DATABASE_URL` is set. Use a throwaway database: the test replaces the RetailPulse tables. GitHub Actions runs it on every push.

## Limits

- Revenue means positive merchandise purchases. Cancellations, returns, invalid rows, exact duplicates and postage or fee codes are left out and counted. It is not net sales or profit.
- Sales without a customer ID count towards revenue but not towards customer figures.
- Days with no rows are treated as days with no sales. If your file has gaps, the forecasts will be wrong.
- Forecast accuracy is measured on past periods and does not guarantee future results. The p10 to p90 ranges for product forecasts are estimates, not guarantees.
- Stock, suppliers, lead times and costs in the Inventory view are **synthetic**. Its cost simulation is **not validated**, so it is not evidence of savings.
- There is no hosted dashboard. Run it locally.

## Licence

The code is under the [MIT licence](LICENSE). The UCI datasets have their own terms (CC BY 4.0, credit Daqing Chen) and are not included here.
