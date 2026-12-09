# Changelog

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
