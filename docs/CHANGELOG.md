# Changelog

## 3.9.0 (20 December 2026) - research findings built into the software

The research is complete (25 months of Pack & Save sales). This release makes sure every finding is
something the shop actually uses, and that the code cannot drift away from the thesis unnoticed.

- `intelligence/findings.py`: the published findings (F1 forecasting, F1b slow movers, F1c intervals,
  F2 urgency score, F3 bundles, F4 slow-mover clearance, F5 offline selling) with their numbers, the rule
  the software follows, where it lives, and `verify()` - 10 checks that the running code still matches
  (candidate models, nRMSE selection, Croston/SBA, urgency weights 0.5/0.3/0.2, Apriori 0.02/0.3/1.1,
  clearance support 0.002 and profit-based choice, offline outbox). Shown first in Research Results and as
  report "Research findings built into the software".
- **Forecasting (F1b)**: the purchase list now lets Croston and SBA compete for intermittent products
  (30%+ days without a sale), as the slow-mover result showed (Croston 0.4837 / SBA 0.4838 vs SARIMA 0.4852,
  Holt-Winters 0.5221). `select_best_model` keeps the thesis candidates by default; the forecasting
  algorithms themselves are unchanged. On the shop copy 13 of 79 products are intermittent and 10 of them
  now get Croston or SBA.
- **Expiry markdowns (F2)**: Promotions & Expiry -> "Create markdown offer" turns the ranked batch's
  margin-positive discount into a live % offer that ends on the expiry date (refuses expired batches).
- **Bundles (F3)**: Bundles -> "Create bundle offer" launches the selected Apriori bundle at its suggested
  price for 14 days (never below cost).
- **Slow-mover clearance (F4)**: Bundles -> "Slow movers" (and report "Slow movers - clearance plan"): each
  slow mover with stock gets *bundle* (real fast-moving partner, suggested price, one-click offer),
  *markdown* (expires within 14 days) or *hold* (no partner - no discount, because discounts raised revenue
  but not profit, p = 0.3721). Products with no stock are skipped. Shop copy: 10 bundles, 1 markdown, 3 hold.
- **Software folder cleaned and documented**: new `README.md`, `docs/DEVELOPER_GUIDE.md` (setup,
  code layout, rules, tests, releases, installer, local cloud), `docs/HOSTING_GUIDE.md` (shop
  installation, tills, dashboard, backups, and the cloud server - replaces `CLOUD_GUIDE.md`),
  `docs/UPGRADE_GUIDE.md` (current), `docs/SOFTWARE_DESCRIPTION.md` (full description, updated to
  3.9). Older guides and the previous README moved to `docs/history/`. Research documents
  (`RESEARCH_DATA.md`, `FIELD_TEST_PROTOCOL.md`, `scripts/research/`) moved out of the software
  folder to the research folder; the Objective 2 test now uses `intelligence.research_eval`.
- New permission checks use the existing "promotion.manage". Tests: `tests/test_findings_3_9.py`; 396 passed.

## 3.8.0 (20 December 2026) - research objectives evaluated automatically from live sales

- `intelligence/research_monitor.py`: every week (and on "Run now") each thesis objective is re-evaluated
  on the live shop data with the unchanged research models: Objective 1 forecast accuracy (rolling-origin
  nRMSE of every model on the top sellers vs Seasonal Naive), Objective 2 urgency score vs expiry-only on
  real batches (AUC + permutation test), Objective 3 association rules, Objective 4 measured promotion
  uplift and offer tests with control groups, Objective 6b the saved field-test result. Each shows its
  status (result / collecting data / pending), the result so far and what is still needed.
- Network -> Research -> Research Results; Reports -> "Research results" (Excel/PDF export); weekly job in
  Background Jobs. The field-test report now saves its result for Objective 6b.
- Objective 2 evaluation moved into the package (`intelligence/research_eval.py`); the command-line script
  still works.
- On the shop copy: Objective 1 - Holt-Winters chosen for 11 of 12 top sellers, beating Seasonal Naive on
  11/12 (median nRMSE 0.545 vs 0.699); Objective 3 - 18 rules; Objectives 2 and 4 collecting data.

## 3.7.0 (20 December 2026) - cloud, branches, owner app, subscriptions, card terminal, self-checkout

- **SmartGrocer Cloud** (`smartgrocer_cloud/`, runs on any server with Docker; `cloud/docker-compose.yml`
  with Caddy for automatic HTTPS). Tills send daily sales (cents), product sales, stock levels and alerts;
  no customer or staff personal data. See docs/CLOUD_GUIDE.md.
- **Branches**: owner sees every branch, finds stock across branches and requests transfers; the
  sending till ships (stock out, ledger `adjust`), the receiving till receives (batch `TRF-<id>`).
- **Owner web app (PWA)** at `/app` - installable on Android and iPhone, works with a weak connection.
- **Subscriptions**: Ed25519-signed licences (checked offline by the till); renewal by bank transfer
  (admin page) or PayHere card payment, one-off or monthly recurring, per PayHere's Checkout/Recurring
  API documentation (`md5sig` verified, status 2 only, duplicates ignored). The till never stops
  selling; reminders, 14-day grace, then cloud features pause.
- **Till**: `cloud_sync.py`, Network -> Cloud & Branches, sync every few hours (tracked in Background
  Jobs), licence reminders on the dashboard.
- **Card terminal**: standalone mode with an optional compulsory approval code per card sale (matches
  bank settlements); lists devices plugged into the PC; integrated mode waits for a bank's ECR
  specification (no protocol is guessed). **Self-checkout kiosk**: customers scan, bill is held, pay at
  the counter; staff PIN to leave. See docs/HARDWARE_AND_RAMIS.md.
- **RAMIS**: the IRD has not published the Web API specification; request it from
  ramis.webapi@ird.gov.lk (docs/HARDWARE_AND_RAMIS.md). The adapter stays off until then.

## 3.6.0 (20 December 2026) - money in integer cents (stage 1 of 2)

- Every money column (67 columns in 31 tables: bills, bill lines, payments, prices, costs, vouchers,
  credit, cash counts, expenses, supplier payments...) has an INTEGER twin in cents, e.g.
  `invoices.net_total_cents`. Database triggers set it on every insert and update, whatever code writes
  the row (till, offline replay, imports, dashboard). Existing rows are filled in during the upgrade.
- Totals are now added up in cents: 62 sums in cash-up / X / Z reports, profit and loss, report
  catalogue, dashboard figures, VAT, finance checks, assistant, vouchers and loyalty use
  `SUM(x_cents)/100.0` - exact to the cent over any number of bills.
- `cents.audit()` checks every amount against its twin and finds amounts with fractions of a cent;
  it runs in the upgrade rehearsal (which now stops if there is a mismatch) and in the after-crash
  health check. On the shop copy: 331,934 amounts, 0 mismatches, 0 fractions of a cent; total sales
  5,020,330,079 cents = LKR 50,203,300.79, unchanged.
- The offline Cashier Till copies only the columns it has, so a Main Till on 3.6 and a Cashier Till
  still on 3.5 keep working during the changeover.
- Research modules (Pack & Save thesis code) are untouched.
- Stage 2 (later, after weeks of clean audits in real use): drop the decimal columns and read/write
  cents directly.

## 3.5.0 (20 December 2026) - screens split into modules (no change in behaviour)

- `gui/screens.py` (9,522 lines) is now split into `gui/views/`: `common.py` (imports, buttons, dropdowns,
  BaseScreen, shared dialogs), `dashboard_screen`, `pos_screen`, `inventory_screen`, `analytics_screens`,
  `reports_screen`, `customers_screen`, `offers_screens`, `suppliers_screens`, `staff_screens`,
  `network_screen`, `cash_screens`. Largest module ~2,150 lines.
- `gui/screens.py` re-exports every name, so `screens.POSScreen`, `screens.open_delivery_dialog`, etc.
  work exactly as before (app.py and screens_ext.py unchanged).
- Done by a script: every one of the 71 top-level classes/functions was checked to be identical to the
  original (syntax-tree comparison; only `from ..` -> `from ...` because the code moved one folder
  deeper), and every name each module uses resolves. New test `tests/test_gui_split.py`.
- Note for anyone patching screens in tests: patch the name in the module that uses it
  (e.g. `smartgrocer.gui.views.inventory_screen.fit_dialog`), not in `screens`.

## 3.4.0 (20 December 2026) - from the software review

Stock (`stock_ext.py`): store room / warehouse locations and transfers (shop floor = the rest; refill
list); customer orders that reserve stock (till warns before selling reserved stock; "Ring Up at Till"
releases the reservation when the bill is saved); consignment stock (nothing owed at receiving, cost of
each unit sold is owed, settlements); write-off reason "missing"; weighted-average-cost valuation next
to batch (FIFO) cost.

Money (`finance.py`, Expenses -> Money Checks): customer and supplier ageing (0-30/31-60/61-90/90+);
supplier invoice total checked against goods received (new field on Receive Delivery); card / bank /
LankaQR settlements against till takings, with days not yet settled; closing accounting periods (sales,
voids and expenses dated in a closed period are refused; Owner-only, reopening needs a reason, both
logged); cash count differences over a set amount (repeat shortages by the same person shown); SSCL
estimate (2.5% on 50% of retail turnover, quarter threshold LKR 9 m - all settings, off by default,
"confirm with your accountant").

Insights (`intelligence/insights_ext.py`, `intelligence/assistant.py`): similar in-stock items
offered at the till when an item shows no stock; price sensitivity from the shop's own price changes;
product profitability ranking; "reorder next week - money needed" by supplier; customer lifetime value;
retention cohorts. The owner's question box answers in Sinhala and English (keyword-based, offline -
no online AI service).

Customers and vouchers (`crm.py`): referrals (bonus points once the new customer buys); feedback with
ratings and topics; WhatsApp receipts through a wa.me link sent by staff, only with the customer's
consent (no WhatsApp Business API); bulk and company vouchers with batch reference; voucher balance
changes need approval by a second person with loyalty rights; voucher money held by holder, kept apart
from loyalty points.

Reliability (`reliability.py`): weekly automatic restore check of the newest backup (in a temporary
folder, never over the live database) plus "Check Latest Backup Now"; crash recovery (unclean shutdown
detected at start-up, database health check, the bill being rung up is offered back); background
job monitor (daily backup, restore check, research refresh, loyalty/offers/referrals) with failures in
the owner's alerts.

New screens are in `gui/screens_ext.py` (first step of splitting the GUI). 18 new reports. New
permission `finance.close`. Schema version 6 (additions only).

Not done, on purpose: cloud / multi-branch / mobile app / subscriptions (need approval and servers),
live RAMIS (needs IRD's official specifications), card terminals and self-checkout (need hardware),
storing money as integer cents and splitting all of gui/screens.py (large rewrites - planned
separately).

## 3.3.0 (20 December 2026) - the shelf in real life

- **Customers picking from the back of the shelf**: sales are still booked first-expiring-first, but the
  shop is now kept in line with the real shelf (`shelf.py`):
  - rotation reminder when receiving - "N older packs are still in the shop, put them in front";
  - the till notices a mismatch - when the pack's QR code (lot / expiry) or the price printed on the
    pack points to a batch the records show as sold out, the sale goes through and the item is flagged;
    a QR code with a lot in stock books that exact batch;
  - Inventory -> Shelf Check lists items to look at (till flags, oldest batch expiring within 14 days while
    newer stock exists, packs at two prices) and "Count by date / price" moves quantities between batches
    to match the shelf (ledger reason `count`, ref `shelf check`; a different total is a stock count).
    Shown on the till dashboard and the owner dashboard's alerts, with a report.
- **Old and new prices on the shelf**: each batch can record the price printed on its packs
  (`stock_batches.marked_price`, entered at receiving or deliveries). The till never charges more than
  the printed price: with packs at two prices in stock it asks "Which price is on the pack?" (one tap)
  and books that batch; without a choice, older packs are charged their own printed price. A delivery
  with a higher printed price can raise the shelf price while older packs keep theirs; editing a price
  upwards asks whether the packs in the shop show the old price. Printed-price lines are marked
  "price printed on the pack" and don't need minimum-price approval.
- Cart lines carry `pack_price`, `expiry_hint`, `lot_hint` through checkout, held bills and the offline
  queue. Schema version 5 (additions only).

## 3.2.0 (20 December 2026) - data for future research

- **Expiry dates for every batch** (`expiry.py`): each batch now records where its expiry came from
  (`expiry_source`): QR code, typed from the pack, manufacture date + shelf life, a period chosen at
  receiving (3 days ... 3 years), the product's own shelf life, or a default guess by kind of item
  (editable: Inventory → Shelf-life Defaults; anything else 1 year). **Perishable items must have a
  real date, a manufacture date, a period or a product shelf life** - a guess is refused for them.
  New product fields: shelf life (days); new batch fields: lot number, manufacture date on all paths.
  Default guesses never trigger urgency discounts or near-expiry alerts.
- **Ready for QR codes** (GS1 QR / DataMatrix / Digital Link): scanning one at receiving fills the
  item, expiry, manufacture date and lot; at the till it finds the product by its usual barcode and
  warns if the code says the item has expired.
- **Sales sell good stock first**: batches already past expiry are used last, so what stays in them
  is real waste.
- **Waste, two ways**: staff write-offs stay the main record (`found_by = staff`); an automatic
  expired-stock check lists every expired batch still in stock (`waste.py`). Staff take the items off
  the shelf and press "Removed - write off" (`found_by = expiry_check`) or "Correct date" when the pack
  shows a later one. Reminded at the first login of the day, on the till dashboard and in the owner
  dashboard's alert bell. Batch outcome labels (sold out / wasted / ok / open) use the thesis rule.
- **Out-of-stock days** (`intelligence/availability.py`): day-by-day stock from the ledger marks days
  an item was out all day or ran out; lost-sales report. Forecasts can replace those days with usual
  sales (`select_best_model(mask_unavailable=True)`, setting under Network → Research). **Off by
  default, so the thesis results are reproduced exactly.**
- **Offer tests with a control group** (`intelligence/experiments.py`): eligible customers are split
  at random within each segment (seed stored); only the offer group gets the offer; results compare
  units, spend and basket per customer with a permutation test. Before/during uplift for shop-wide
  promotions and bundles (the real measurement of Objective 4's assumed uplift).
- **Personal data requests** (PDPA No. 9 of 2022): export a customer's data (JSON), erase a customer's
  details (sales kept without the name; refused while credit or voucher money is outstanding; Owner
  only, new permission `customer.erase`), printable privacy notice.
- **Research export** (`research_export.py`): anonymised copy + CSVs + data dictionary.
- **Objective 2 on real batches** (`scripts/research/evaluate_objective2_real.py`): expiry-only vs
  urgency score on real outcomes, AUC + paired permutation test; promotions.py formula unchanged.
- **Offline field test kit** (`field_test.py`, `docs/FIELD_TEST_PROTOCOL.md`): offline sales,
  sync delay, duplicates, missing sales and quantity/total reconciliation.
- New reports: expired stock, waste and write-offs, batch outcomes, out-of-stock days, offer tests,
  promotion uplift. Schema version 4 (additive only).
- Input note on a research module: `promotions.compute_promotions` and its shelf-life average skip
  batches whose expiry is only the default guess. The formula is unchanged and data without
  `expiry_source` (the thesis data) gives identical results.

## 3.1.0 (20 December 2026) - the missing and partial parts

- **Customer segments** (`intelligence/segments.py`): High value, Regular, New, Occasional, At
  risk, Inactive and No purchases, from recency, visit count and spend over 12 months, each with the
  reason. Shown as a column on the Customers screen, on the Loyalty screen and on the dashboard's
  Loyalty page, with a report.
- **Automatic personal offers** (`intelligence/personal_offers.py`): one offer per customer, chosen
  from their segment and their own buying. At-risk customers get a come-back offer on their favourite
  item; regular and high-value customers get an item often bought with their favourite (from the
  research bundles or same-bill counts). Saved as a one-use promotion rule that only that customer
  can use, valid 14 days, applied by the till and printed on their receipt. Preview and create
  from Loyalty → Personal Offers; optional automatic weekly run (off by default). Results report.
- **Unusual-sales alerts** (`intelligence/anomalies.py`): product spikes today, a daily seller that
  sold nothing yesterday, the shop's day 40% below or 60% above the same weekday, and a cashier with
  3+ voids or discounts over 10% today. Shown in the dashboard's alert bell, with a report.
- **Supplier price comparison** (`intelligence/supplier_prices.py`): each supplier's last and average
  price per item, the cheapest supplier, % above cheapest, and "cheaper elsewhere" savings. Shown on
  Purchase Orders → Supplier Prices and the dashboard's Purchasing page, with a report. The reorder
  report now names the cheapest supplier.
- **Three layers** (core / intelligence / management): `smartgrocer/layers.py`, the
  `smartgrocer.core`, `.intelligence` and `.management` packages, `docs/ARCHITECTURE.md`, and
  `tests/test_architecture.py`. Fixed the one real break the test found: `db.py` imported the
  dashboard and RAMIS code to create their tables; those definitions now live in core
  (`schema_shared.py`).
- Reports: 17 → 21 (supplier prices, customer segments, personal offers, unusual sales).

## 3.0.0 (December 2026, branch `core-hardening`) - the feature build

Schema version 3 (`smartgrocer/schema_v3.py`): additions only - new tables and new columns,
nothing dropped or rewritten. Upgrades in place from 1.x or 2.0 on first start.

### Phase 0 - loyalty, vouchers and API fixed
- The first loyalty version (found uncommitted in the working copy, committed as found in
  `5687022`) broke the all-or-nothing checkout (`executescript` commits mid-sale) and would
  crash Cashier tills. Fixed; one regression test per bug in `tests/test_loyalty.py`.
- Points and vouchers are tenders (`invoice_payments` methods `points`, `voucher`); the invoice
  total stays the sum of its lines. Whole-step redemption only; partial returns take back a
  matching share of points; voids reverse everything; vouchers can be spent (also in part) at
  the till and get money back on returns/voids; voucher codes have a check digit.
- Points and vouchers are refused on an offline Cashier till (balances live on the Main Till).
- REST API: read-only connection, `/api/system/health` does no database work,
  `/api/system/integrity` is Owner/Admin only, API docs hidden unless `SMARTGROCER_API_DOCS=1`.
  The dashboard still starts if FastAPI is missing.

### Phase 1 - checkout and cash
- Bill discount stored on the invoice with its reason. Price override per line with a reason
  and the `sale.price_override` permission (or a manager's PIN).
- Minimum selling price per product (always needs approval to go below); below-cost sales warn,
  and can be blocked (`shop_settings.block_below_cost`).
- Customer special prices. Bank transfer and LankaQR tenders; references for card, transfer,
  LankaQR and cheque.
- Cash in / cash out with reasons (approval above a limit), cashier shift hand-over with each
  cashier's over/short, X report any time and Z report at day close, past Z reports.
- Drawer cash is now exact when a refund goes back onto points or a voucher.

### Phase 2 - roles and permissions
- Seven roles: Owner, Administrator, Manager, Supervisor, Stock Manager, Accountant, Cashier.
- Staff -> Role Permissions: the Owner switches any permission on/off per role; every change
  logged. The Owner always keeps every permission. Nobody approves their own request.
- Profit, expenses and payables stay Owner/Accountant-only by default (as in 2.0).

### Phase 3 - promotions and loyalty tiers
- Promo Rules screen: buy-one-get-one, buy X get Y (same or other items, free or % off), bundle
  price, % off, LKR off each, happy hour; dates, days, hours, priority, stacking, total and
  per-customer limits, named customers only, minimum tier. Applied automatically at checkout;
  savings shown live in the cart; usage freed again when a sale is voided.
- Research offers (`offers.py`) and research promotion modules unchanged.
- Silver / Gold / Platinum by 12-month spend, point multipliers, birthday points once a year,
  points -> voucher and voucher -> points, voucher slips with QR code. Loyalty screen.

### Phase 4 - products and inventory
- Brands, sub-categories, automatic price history, bulk price update with preview and rounding,
  pack (case) barcodes, scale-label barcodes (EAN-13 starting 2: weight or price), max stock and
  reorder suggestions, minimum price, adjustments above a value limit wait for approval,
  Excel/CSV product import with a dry run, manufacture dates, turnover and stock ageing.

### Phase 5 - purchasing
- Purchase orders: draft -> approved -> part received -> received / cancelled; approval above a
  limit by someone else; receive in parts; PO from the reorder list; printable PO.
- The same supplier invoice number can't be entered twice; a delivery is saved all-or-nothing.

### Phase 6 - customers
- Category, birthday, email, marketing consent with date, member code with check digit (member
  card with QR; scan it at the till instead of typing the phone), special prices, summary.
- No messages are sent to customers (no provider chosen yet); consent is recorded for later.

### Phase 7 - owner dashboard
- Sidebar menu (slide-out on phones), alert bell, new Loyalty, Promotions, Purchasing and Reports
  pages, search / sort / paging on every table, hover values on charts. Pages open by permission:
  Managers and Accountants can log in.

### Phase 8 - reports
- 17 reports in one catalogue (`report_catalog.py`), exported as Excel (with totals), PDF or CSV
  from the till (Reports -> Export) or the dashboard (Reports page).

### Phase 9 - hardware and deployment
- First-run wizard (shop details on receipts, new Owner PIN, loyalty on/off); Shop Details later.
- Customer display window for a second screen. Shelf / barcode labels as PDF (A4 sheets or label
  rolls). Scale-label settings. Each daily backup also copied to a folder you choose (USB or a
  synced folder). Manual "Check for Updates" against an address you set - nothing installs itself.
- Windows build: `installer/smartgrocer.spec` (now in git), app icon, installer version 3.0.0.
- Cashier-till rows accept `row[0]` as well as `row["name"]`, and cursors can be looped over.

### Not done (needs your decision)
- Live IRD RAMIS connection (needs official specifications), card-terminal integration, cloud /
  multi-branch, customer SMS, integer-cent money columns, splitting `gui/screens.py`.

## 2.0.0 (December 2026, branch `core-hardening`) - roadmap phases 4-12

### Phase 4 - records that can't be quietly changed
- Stock ledger (`stock_movements`), written by database triggers for every stock change,
  labelled sale / void / return / receive / supplier_return / count / adjust / waste /
  deactivate; `ledger.reconcile()` proves stock on hand. Opening balance on upgrade.
- Voids recorded in `invoice_voids` (who, when, why); credit note per return (CN0000001...).

### Phase 8 - shop features
- Expenses screen (categories, cancel-not-delete, drawer cash-out lowers expected cash).
- Write off (expired/damaged/spoiled/theft) and stock corrections with a reason.
- Receive a multi-item supplier delivery as one GRN document.
- Extra barcodes per product.
- Permission table checked in code; manager approval by Admin/Owner PIN for a cashier's
  discount, return, void (Owner) and write-off.
- Thermal (ESC/POS) receipt printing, cash-drawer kick, DUPLICATE COPY on reprints.

### Phases 5-7 - owner dashboard
- Web dashboard on the shop Wi-Fi (Network -> Owner Dashboard): Today, Sales and profit,
  Stock, Products, Insights, Accounts, Finance, Staff. Read-only, PIN login, CSV downloads,
  works on phones. Research results cached nightly. See docs/KPI_DEFINITIONS.md.

### Phase 9 - VAT and RAMIS
- Optional VAT (off by default): categories, effective-dated rates, inclusive/exclusive
  prices, VAT on receipts, VAT summary, debit notes. RAMIS interface + queue + mock only.
  See docs/TAX_AND_RAMIS.md.

### Phases 10-12 - security, packaging, groundwork
- Encrypted backups (.sgbak) and `python -m smartgrocer.backup_tool`.
- Error log in exports/logs; email/SMS secrets in Windows Credential Manager (keyring).
- Windows installer (PyInstaller + Inno Setup); installed copies keep data in
  %LOCALAPPDATA%\SmartGrocer. GitHub Actions runs every test on Windows.
- Branch and till recorded on every sale; businesses/branches tables.

### Not done (and why)
- Splitting `gui/screens.py` into one file per screen: no display was available to check
  every screen after such a large move; new screens were added as separate classes instead.
- Money as whole cents in the database: amounts are rounded exactly in decimal before
  saving, which fixes every observed error; changing the column type touches every screen
  and report and is best done with a week of side-by-side running.
- Cloud sync, multi-branch operation, SaaS billing and live RAMIS submission: they need a
  hosting decision, a second shop and the IRD's specification respectively.


## Core hardening (December 2026, branch `core-hardening`, schema version 2)

Fixes every defect in "Verified critical defects" of the December 2026
technical review. Regression tests: `tests/test_core_hardening.py`.

### Fixed
- **D1** Offline sales attached to the wrong invoice after sync. Offline sales
  are now queued as one command each and replayed through `pos.create_invoice`.
- **D2** Sync and concurrent tills erased each other's stock deductions. Stock
  is now reduced relatively (`qty_remaining = qty_remaining - n`) with a guard.
- **D3** A refused credit sale still reduced stock. Checkout now validates
  everything first and writes in one transaction with rollback.
- **D4** Weighed items could not sell their last fraction. New `money.py`
  rounds money to cents and quantities to 3 decimals in decimal arithmetic.
- **D5** Backorder discounts were missing from invoice totals. A line's discount
  is split across all its parts; the invoice total is the sum of its lines.
- **D6** The LAN server accepted unlimited pairing-code guesses and any SQL.
  Guesses are now rate-limited, new codes are 6 digits, and structure-changing
  SQL is refused.
- **D7** Backups could miss recent sales; restore overwrote the live file.
  Backups use SQLite's backup API and are integrity-checked; restore keeps a
  safety copy. Automatic daily backups added.
- All staff PINs are hashed at start-up; default/short PINs must be changed;
  5 wrong PINs lock an account for 5 minutes; logins are recorded.
- Returns can't exceed what was sold and refund the price actually paid.
- Voiding a partly returned sale no longer restocks the returned items twice.
- Two tills taking the same invoice number at once no longer fails a sale.

### Added
- `invoices.uuid` (unique, back-filled), `invoices.origin_ref`,
  `staff.failed_attempts / locked_until / must_change_pin`, `login_events`,
  `schema_version`.
- Offline outbox states: pending, processing, synced, failed, review;
  `OfflineConnection.sync_log()`, `review_count`, `retry_review()`.
- `reports.auto_backup_if_due`, `reports.last_backup_time`.
- `docs/UPGRADE_GUIDE.md`.

### Changed behaviour to know about
- An offline Cashier Till only records sales (and activity-log entries);
  other changes show a message asking to reconnect first.
- `OfflineConnection.try_reconnect()` returns a `review` count as well.
- `reports.restore_database()` returns the path of the safety copy.

### Research modules
`forecasting.py`, `promotions.py`, `association.py`, `clearance.py` and
`calendar_sl.py` are unchanged; their state is tagged `thesis-results-2026-12`.
