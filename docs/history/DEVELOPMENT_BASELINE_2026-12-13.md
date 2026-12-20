# SmartGrocer Phase 1 Development Baseline

Date: 2026-12-13
Branch: `core-hardening`
Commit: `80114b6`

## Executive Summary

The repository is a substantial operational POS application, not a prototype. The core POS, SQLite data model, LAN server/client, offline outbox, dashboard, stock ledger, receipts, permissions, backups, tax interface, and research modules are already implemented.

The first baseline run found no failing automated tests and no database integrity failure in the existing live database copy or the pre-2.0 backup copy. Pylance currently reports 160 hint-level diagnostics and no higher-severity diagnostic entries in the workspace diagnostic snapshot.

No live database migration or application-code change was made during this baseline.

## Verified Repository Baseline

### Git and source

- Branch: `core-hardening`
- Latest inspected commit: `80114b6 Fix CI failure in test_refresh_insights_runs_in_the_background`
- Working tree has only three pre-existing untracked upgrade artifacts:
  - `backups_pre_2.0/`
  - `run_upgrade.bat`
  - `upgrade_log.txt`
- The tracked source tree was not modified during the baseline.

### Test health

- Command: `venv\Scripts\python.exe -m pytest tests -q`
- Result: `128 passed`
- Runtime: approximately 10 minutes
- Test areas include core hardening, dashboard, upgrade/migration, pipeline behavior, and phase functionality.

### Database copies inspected

Live workspace database:

- Path: `data/smartgrocer.db`
- `PRAGMA integrity_check`: `ok`
- Journal mode: `wal`
- Tables: 38
- Invoices: 16,732
- Invoice items: 53,012
- Stock batches: 2,331
- Stock movements: 108
- Products: 81
- Staff: 7
- Cash sessions: 3
- Schema-version table currently reports version 1 in a direct read

Pre-upgrade backup:

- Path: `backups_pre_2.0/smartgrocer_pre_upgrade_20261209.db`
- `PRAGMA integrity_check`: `ok`
- Tables: 22
- Invoices: 16,732
- Invoice items: 53,012
- Stock batches: 2,331
- Products: 81
- Staff: 7

The direct `PRAGMA foreign_keys` value of 0 on the inspection connection is a connection setting, not evidence that the application disables foreign keys; `smartgrocer.db.get_conn()` enables foreign keys per connection.

## Live Upgrade Rehearsal - 2026-12-13

A consistent SQLite backup was created using the SQLite backup API:

- `backups_pre_2.0/live_upgrade_backup_20261213_094634.db`
- Source and backup size: 7,794,688 bytes
- Backup `PRAGMA integrity_check`: `ok`

The backup was copied to a temporary file and upgraded with `db.init_db()`. The rehearsal produced:

- Invoice count unchanged: 16,732
- Invoice-line count unchanged: 53,012
- Unvoided sales total unchanged: LKR 50,203,300.79
- Stock remaining unchanged: 2,455.000
- Customer credit balance unchanged: LKR 0.00
- Integrity check: `ok`
- Foreign-key violations: 0
- Ledger reconciliation issues: 0
- Schema version after upgrade: 2
- Invoices missing UUID: 0

The upgrade and core-hardening tests also passed: 25 tests. The live database was not modified during this rehearsal.

## Existing Functionality That Must Be Preserved

- CustomTkinter POS checkout and inventory GUI
- Barcode and exact-code matching, including UPC-A/EAN-13 normalization
- USB/Bluetooth keyboard-style scanners and phone-camera scanning
- FIFO stock deduction by batch and expiry
- Held invoices, voids, returns, credit notes, and split payments
- Customer credit accounts and settlements
- Supplier records and purchase/GRN records
- Staff roles, hashed PINs, login lockout, and audit logging
- Multi-till LAN server/client behavior
- Offline-first Cashier Till outbox with formal sync states
- SQLite WAL mode and busy timeout
- ESC/POS receipts and cash-drawer integration
- Encrypted backups and backup/restore safety behavior
- Owner dashboard and report exports
- Forecasting, promotions/expiry, association, clearance, calendar/weather, and RAG insight modules
- VAT settings and RAMIS adapter/queue interfaces
- Windows packaging and installer assets

## Implemented Financial Safeguards

`smartgrocer/money.py` defines the current monetary policy:

- Money is rounded to 2 decimal places with `ROUND_HALF_UP`.
- Quantities are rounded to 3 decimal places.
- Line totals and invoice totals use decimal arithmetic before SQLite storage.
- The module tolerates quantity floating-point noise during stock checks.

## Database and Financial Risks

### Controlled financial risk

The schema still uses SQLite `REAL` columns for prices, balances, stock quantities, tax amounts, purchase totals, and expenses. `money.py` reduces observed calculation errors, but the storage format is not an integer-minor-unit representation. A future migration must be side-by-side reconciled and tested for every existing record before it is enabled.

### Migration visibility

The live database copy has 38 tables but a direct read of `schema_version` returns 1. This does not by itself prove the core-hardening migration did not run, because version recording and table creation need separate verification, but it should be confirmed against a backup before future migrations.

### Concurrency and review

WAL mode and UUID-backed sales are implemented. Offline outbox states include pending, processing, synced, failed, and review. Conflict handling and final review behavior still need dedicated LAN/offline test coverage across real hardware.

### Backup and live data

Live runtime files are under `data/` and `exports/`, while packaged builds are intended to use `%LOCALAPPDATA%\SmartGrocer`. No live database modification should occur outside an approved, backed-up migration process.

## Security Baseline

Implemented:

- PIN hashing for existing and seeded accounts
- Weak-PIN change requirement
- Login failure lockout
- Owner/Admin/Cashier role checks
- Sensitive-action audit records
- LAN pairing-code rate limits
- Structure-changing SQL rejection in the LAN server
- Credential storage through Windows Credential Manager/keyring where available
- Dashboard authentication and read-only/report restrictions

Risks requiring follow-up:

- Verify session expiry and login-attempt limits across all dashboard/API paths.
- Review all SQL entry points for parameterized queries and authorization boundaries.
- Confirm that secrets are absent from source and that generated certificate/key files remain excluded or protected as appropriate.
- Add explicit access-control tests for each sensitive operation.

## Performance Baseline

Positive findings:

- SQLite WAL mode is enabled by `get_conn()`.
- Expensive forecast, bundle, and layout operations are moved to background execution.
- Reports and promotions include raw ISO string range handling instead of wrapping date columns in functions.
- Offline and LAN connections use one database abstraction pattern across existing modules.

Risks to measure:

- Report latency with the 9,118-product real catalog and 53,000-line transaction history.
- GUI responsiveness for large grids and repeated dashboard refreshes.
- LAN write contention under concurrent tills.
- Full-connection migration cost for integer minor units.

## Static Analysis Baseline

Pylance workspace diagnostics returned 160 hint-level findings across 27 files. No error or warning severity entries were returned in the workspace snapshot. The current Pylance environment also reports unresolved `keyring`, `win32print`, `jinja2`, `starlette`, `uvicorn`, and `pytest` imports, while the project virtual environment is configured with these dependencies in `requirements.txt`. This must be resolved as a VS Code interpreter/configuration issue before treating unresolved imports as source defects.

## Phase Status

- Completed: repository inspection
- Completed: test baseline
- Completed: database copy integrity check
- Completed: POS/dashboard/LAN/research surface inventory
- Completed: baseline report
- Completed: live 2.0 schema upgrade and copy/live reconciliation
- Completed: loyalty points configuration and immutable points ledger
- Completed: voucher issue, use, balance and void operations
- Completed: POS earning, redemption and return reversal integration
- In progress: Phase 2 exact money migration design
- Completed: initial FastAPI API structure and bearer authentication
- Completed: read-only dashboard, sales, inventory, system API routes
- In progress: project-wide API service expansion and documentation
- Not started: full LAN/offline hardware test program
- Not started: commercial deployment rehearsal

## Approval Gates

The following actions require explicit approval before execution:

1. Any schema migration against `data/smartgrocer.db` or a shop database.
2. Any integer-cents money migration.
3. Any change to published research algorithms or result semantics.
4. Any live RAMIS submission implementation.
5. Any cloud service or PostgreSQL migration.
6. Any packaging or live-shop deployment.

## Next Recommended Action

Start Phase 2 with a read-only financial reconciliation specification and a copy-only migration rehearsal. The first implementation slice should be a reversible integer-minor-unit prototype that proves exact totals, stock quantities, and historical reconciliation on test fixtures without writing to the live database.
