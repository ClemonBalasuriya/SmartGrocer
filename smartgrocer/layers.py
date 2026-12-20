"""The three layers of SmartGrocer (3.1) - the single source of truth used
by the layer packages, docs/ARCHITECTURE.md and tests/test_architecture.py.

1. core          - selling, money, stock, buying, customers, staff, tills.
                   Must work with nothing else present. Never imports the
                   other two layers.
2. intelligence  - research and recommendations: forecasting, bundles,
                   promotion/clearance suggestions, insights, segments,
                   personal offers, unusual-sales alerts, supplier prices.
                   May read core; never imports management.
3. management    - owner dashboard, REST API, report catalogue and exports, backup tool,
                   tax/RAMIS submission, updates (and later: cloud sync).
                   May use both.

Module files stay where they were (smartgrocer/<module>.py) so nothing that
imports them breaks; new intelligence code lives in smartgrocer/intelligence/.
"""

CORE = (
    "audit", "cash_drawer", "catalog", "catalog_ext", "customers", "customers_ext", "db",
    "expenses", "expiry", "import_products", "inventory", "labels", "ledger", "logsetup", "loyalty", "mobile_scan",
    "money", "netclient", "netserver", "notifications", "offers", "offline_sync", "permissions", "pos",
    "printing", "promotions_engine", "purchase_orders", "purchases", "receipts", "reports", "schema_shared", "schema_v3",
    "settings_store", "staff", "stock_take", "suppliers", "tax", "till_config", "vouchers_print", "waste", "shelf", "stock_ext", "finance", "crm", "cents", "card_terminal",
)
INTELLIGENCE = (
    "association", "calendar_sl", "clearance", "data_generator", "forecasting", "promotions", "rag_insights",
    "intelligence.segments", "intelligence.personal_offers", "intelligence.anomalies",
    "intelligence.supplier_prices", "intelligence.availability", "intelligence.experiments",
    "intelligence.insights_ext", "intelligence.assistant",
    "intelligence.research_eval", "intelligence.research_monitor", "intelligence.findings",
)
MANAGEMENT = (
    "dashboard", "api", "report_catalog", "exports", "backup_tool", "ramis", "updates", "research_export", "field_test", "reliability", "cloud_sync",
)
