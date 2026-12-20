# Developer guide

How to set up a development machine, how the code is organised, the rules every change must
follow, and how to test and release. For shop installation and the cloud server see
`HOSTING_GUIDE.md`.

## 1. Set up a development machine

**You need:** Windows 10/11 (the shop's platform; Linux and macOS also work for everything except
Windows-only printing and the installer), Python 3.13 or 3.14 from python.org (includes tkinter),
Git, and VS Code or another editor.

```bat
cd C:\dev
git clone <repo-url> SmartGrocer
cd SmartGrocer
git checkout core-hardening
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
python main.py
```

- Work in a local folder such as `C:\dev\...`, **not inside OneDrive** - SQLite and file sync do
  not mix.
- The first start offers to build a demo database (synthetic sales). Say yes for development.
- The program keeps its database in `data\smartgrocer.db` and backups, logs and settings in
  `exports\`, next to `main.py`. Set `SMARTGROCER_HOME` to put them somewhere else.
- A new database has an **Owner** (and an Admin) account with PIN `1234`. Change it at once
  (Staff → Change My PIN); a shop must never keep the default PIN.
- `requirements.txt` pins exact versions. Change a version on purpose, then run every test.

### Working with real shop data

Never develop against the live shop database. Copy it, then point the program at the copy:

```bat
set SMARTGROCER_HOME=C:\dev\shop-copy
python main.py
```

(`C:\dev\shop-copy\data\smartgrocer.db` is the copy.)

## 2. How the code is organised

| Folder / file | What it is |
|---|---|
| `main.py` | Starts the till program |
| `smartgrocer/db.py`, `schema_v3.py`, `schema_shared.py`, `cents.py` | Schema and versioned migrations (`SCHEMA_VERSION`) |
| `smartgrocer/pos.py`, `money.py`, `ledger.py`, `inventory.py` | Checkout, exact money, stock ledger |
| `smartgrocer/forecasting.py`, `association.py`, `promotions.py`, `clearance.py` | Research models (keep as published) |
| `smartgrocer/intelligence/` | Findings register, segments, offers, alerts, assistant, research monitor |
| `smartgrocer/dashboard/`, `api/`, `report_catalog.py` | Owner dashboard, REST API, reports |
| `smartgrocer/netserver.py`, `netclient.py`, `offline_sync.py` | Main/Cashier tills and offline selling |
| `smartgrocer/cloud_sync.py`, `smartgrocer_cloud/` | Till side and server side of the cloud |
| `smartgrocer/gui/app.py`, `gui/views/*.py`, `gui/screens_ext.py` | Screens (`gui/screens.py` re-exports them) |
| `tests/` | pytest suite |

**Three layers** (`smartgrocer/layers.py`, enforced by `tests/test_architecture.py`):
core (selling, money, stock) never imports intelligence or management; intelligence may read
core; management may use both. A new module must be added to the right list in `layers.py`.

## 3. Rules for every change

1. **Never touch the live shop database** - no tests, migrations or restores against it.
2. **Back up** the project and database before risky work; work on a branch; keep Git history.
3. **Schema changes are migrations**: add tables/columns only, bump `SCHEMA_VERSION`, record the
   step, and make it safe to run twice. Never drop or rewrite existing data in a migration.
4. **Money**: use `money.py` (decimal, half-up to cents). New money columns go into
   `cents.MONEY_COLUMNS` so they get an exact `*_cents` twin; totals use the cents columns.
5. **Sales are idempotent**: every sale carries a `txn_uuid`; anything that queues or replays
   sales must keep it.
6. **Permissions**: every action that changes money, stock, prices or people checks
   `permissions.can(...)`.
7. **Research algorithms are kept as published** (forecasting candidates and nRMSE selection,
   urgency weights 0.5/0.3/0.2, Apriori 0.02/0.3/1.1, clearance support 0.002).
   `intelligence/findings.verify()` and `tests/test_findings_3_9.py` fail if they change.
   Change them only with the research owner's approval.
8. **No secrets in code**: passwords and keys come from settings, Windows Credential Manager
   (`keyring`) or environment variables (`cloud/.env`, never committed).
9. **No invented specifications**: RAMIS and card-terminal integrations stay off until the
   official specification is in hand. Do not claim IRD approval or card processing.
10. **Long work never blocks the till**: run it with `run_in_background` and its own database
    connection (`screens_ext._with_conn`).

## 4. Common tasks

- **Add a report**: write `def my_report(conn, start, end) -> Report` in `report_catalog.py`
  returning `(title, columns, rows)` and add it to the catalogue dict with a permission.
  Excel/PDF export works automatically.
- **Add a screen or dialog**: small dialogs go in `gui/screens_ext.py`; full screens in
  `gui/views/` and `NAV_ITEMS` in `gui/app.py`. Patch names in tests on the module that uses them
  (for example `gui.views.inventory_screen.fit_dialog`).
- **Add a background job**: add a tick in `gui/app.py` and record it with
  `reliability.track(...)` so it shows in Background Jobs.
- **Add a permission**: add it to `permissions.py` with its label and default roles.

## 5. Tests

```bat
venv\Scripts\python -m pytest -q tests                 # everything (about 3 minutes)
venv\Scripts\python -m pytest -q tests\test_findings_3_9.py   # one file
```

- Tests build throwaway databases; they never open `data\smartgrocer.db`.
- GitHub Actions (`.github/workflows/tests.yml`) runs every test on Windows with Python 3.13
  and 3.14 for each push.
- Screens cannot be fully tested automatically: click through every changed screen on a real
  Windows till before a release.

## 6. Rehearse an upgrade on real data

```bat
venv\Scripts\python scripts\rehearse_upgrade.py "C:\dev\shop-copy\data\smartgrocer.db"
```

It upgrades its own copy and compares invoices, sales total, stock, credit and the cents audit
before and after. Exit code 1 means stop.

## 7. Releasing a version

1. Update `smartgrocer/__init__.py` (`__version__`), `installer/smartgrocer.iss`
   (`AppVersion`) and `docs/CHANGELOG.md`.
2. All tests pass on Windows; rehearsal passes on a copy of today's shop database.
3. Commit, tag (`git tag v3.9.0`), push.
4. Build the installer (below), then follow `UPGRADE_GUIDE.md` at the shop.

## 8. Building the Windows installer

Needs the venv, PyInstaller (installed by the script) and Inno Setup 6.

```bat
installer\build_windows.bat
```

It runs the tests, builds `dist\SmartGrocer\SmartGrocer.exe` with `installer\smartgrocer.spec`,
then `installer\Output\SmartGrocer-Setup-<version>.exe`. The installed program keeps its data in
`%LOCALAPPDATA%\SmartGrocer` and adds a Windows Firewall rule for the private network only.
New modules imported only dynamically must be listed in `hiddenimports` in the spec.

## 9. Running the cloud server locally

```bash
pip install -r cloud/requirements.txt
set SG_DATA_DIR=C:\dev\cloud-data
set SG_SESSION_SECRET=dev-secret-only
set SG_ADMIN_PASSWORD=dev-admin-password
python -m smartgrocer_cloud          # http://localhost:8800  (/admin, /app)
```

`cloud-data/` and `cloud/.env` are git-ignored. Production hosting is in `HOSTING_GUIDE.md`.
