# Changelog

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
