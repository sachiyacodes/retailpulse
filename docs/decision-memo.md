# Executive Decision Memo — RetailPulse v2

**To:** VP of Merchandising & Supply Chain  
**From:** Data Science & Business Analytics  
**Subject:** Moving from reactive reordering to forecast-driven $(s, Q)$ replenishment

## 1. Business Problem
Manual, reactive reordering leads to simultaneous overstock on slow movers and stockouts on high-velocity Class A SKUs. Without SKU-level demand intervals and lead-time buffers, purchasing decisions cannot balance working capital against lost sales.

## 2. Recommendation
1. Adopt **rolling-origin SKU demand forecasting** (7/30/90-day horizons with `p10–p90` intervals) selected strictly on out-of-time WAPE.
2. Differentiate **target service levels by ABC class** (A: 97%, B: 95%, C: 90%) to protect top-revenue SKUs without inflating long-tail holding costs.
3. Replace reactive ordering with **automated `(ROP, EOQ)` replenishment flags** (`AT_RISK`, `REORDER_NOW`, `OVERSTOCK`, `DEAD_STOCK`) backed by plain-English reason codes.

## 3. Quantified Impact & Evidence
- Measured in `data/processed/simulation_report.json` (and `data/uci/simulation_report.json` on real UCI transactions): 90-day paired Monte Carlo simulation compares the recommended $(s, Q)$ policy against a naive 3-day-cover baseline across fill rate and total holding + stockout + ordering cost.
- Downstream integration: `sku_demand_forecast.parquet` feeds **OptiChain** purchase optimization; `inventory_snapshot.parquet` feeds **VisionStock** phantom-stock detection.

## 4. Assumptions & Risks
- Supplier lead times, MOQs, unit costs (55–70% of price), holding cost (25%/yr), and stockout penalties are **seeded synthetic assumptions** documented in `docs/inventory-assumptions.md`. Replace with ERP supplier master data before live purchasing.
