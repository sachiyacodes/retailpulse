# RetailPulse v2 — Synthetic Inventory & Cost Assumptions

All supplier, lead-time, unit-cost, and on-hand inventory records in RetailPulse v2 are **seeded synthetic data** (`src/retailpulse/inventory_synth.py`). They are never presented as real retailer inventory.

## Assumptions
- **Suppliers:** 12 fictional UK suppliers (`SUP01`–`SUP12`) with mean lead times of 5–25 days, lead-time standard deviations of 1.0–6.0 days, MOQs of 20–50 units, and order costs of £15–£40.
- **SKU-to-supplier mapping:** Deterministic SHA-256 hash of `stock_code`.
- **Unit cost:** Uniformly sampled at 55%–70% of each SKU's median selling price.
- **Holding cost:** 25% of unit cost per year.
- **Stockout cost:** Lost gross margin (`unit_price - unit_cost`) plus a 10% goodwill penalty.
- **Target service levels:** Class A = 97%, Class B = 95%, Class C = 90%.
- **Safety stock:** $SS = z \cdot \sqrt{L \cdot \sigma_d^2 + \bar{d}^2 \cdot \sigma_L^2}$.
- **Reorder point:** $ROP = \bar{d} \cdot L + SS$.
- **EOQ:** $\max(\text{MOQ}, \sqrt{2 D S / H})$.
- **Simulation:** 90-day Monte Carlo using paired common random numbers to compare the recommended $(s, Q)$ policy against a naive baseline that reorders only when inventory position drops to $\le 3$ days of demand.
