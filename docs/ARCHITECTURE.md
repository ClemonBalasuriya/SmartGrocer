# SmartGrocer architecture (3.1)

SmartGrocer is one Python program in three layers. The list of which module belongs to which
layer is `smartgrocer/layers.py`; `tests/test_architecture.py` reads every module's imports and
fails the build if a layer reaches "up".

| Layer | What it is | May use | Entry point |
|---|---|---|---|
| **1. Core POS** | Billing, payments, cash drawer, stock and batches, purchasing, customers, loyalty and vouchers, promotion rules, staff and permissions, tills and offline sync, database and schema, receipts and printing | nothing outside core | `smartgrocer.core` |
| **2. Intelligence** | Forecasting, association rules / bundles, promotion and clearance suggestions, insights, customer segments, personal offers, unusual-sales alerts, supplier price comparison | core | `smartgrocer.intelligence` |
| **3. Management** | Owner dashboard, REST API, report catalogue and Excel/PDF/CSV exports, backup tool, RAMIS submission, update check; later cloud sync and multi-branch | core and intelligence | `smartgrocer.management` |

The till screens (`smartgrocer/gui`) sit on top and use all three.

Why it matters:
- The till keeps selling if an intelligence or management part fails or is missing. For example,
  the dashboard starts without FastAPI, and research models run in the background.
- Research code can change without touching checkout, and the published research modules stay as
  they were.
- A future cloud-sync or SaaS layer goes in management and talks to core through the same functions
  the dashboard uses.

Files stayed where they were (`smartgrocer/<module>.py`) so no import path changed. New
intelligence code lives in `smartgrocer/intelligence/`. Tables that belong to management but must
exist from the first start (the analytics cache and the RAMIS queue) are created by core from
`schema_shared.py`.
