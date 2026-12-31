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

## 3. Evidence
- **Forecasting (real data):** on UCI Online Retail II, the best candidate model (ETS) improved on the TSB baseline by only 1.05%, short of the 5% pass mark, so the baseline was kept. See [the case study](case-study-forecasting.md).
- **Inventory policy: no evidence of savings yet.** The 90-day simulation in the pipeline is **not validated**. Its stock, costs and lead times are synthetic, and it assumes daily demand variation of 40% of the mean. Its cost and fill-rate figures must not be used to support this recommendation.
- Downstream integration: `sku_demand_forecast.parquet` feeds **OptiChain** purchase optimization; `inventory_snapshot.parquet` feeds **VisionStock** phantom-stock detection.

## 4. Assumptions & Risks
- Supplier lead times, MOQs, unit costs (55–70% of price), holding cost (25%/yr), and stockout penalties are **seeded synthetic assumptions** documented in `docs/inventory-assumptions.md`. Replace with ERP supplier master data before live purchasing.
