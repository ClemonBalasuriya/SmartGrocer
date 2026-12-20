# SmartGrocer POS

Point-of-sale and shop-management software for independent grocery shops in Sri Lanka, with
built-in demand forecasting, bundle mining, expiry-driven promotions and slow-mover clearance.
Built by **Balasuriya Group Software Solutions**. Version **3.9.0** (December 2026).

The analytics are built from the SmartGrocer final-year research project (University of Ruhuna,
evaluated on 25 months of real Pack & Save sales). The research itself (data, evaluation scripts,
results, thesis material) is kept outside this folder; this folder holds only the software.

## What is in it

| Area | Highlights |
|---|---|
| Selling | Barcode/QR checkout, split payments, held bills, returns and voids, receipts, cash drawer, shifts, X/Z reports, self-checkout kiosk |
| Stock | Batches with expiry, FIFO, stock ledger, purchase orders, deliveries, stock takes, shelf checks, locations and transfers, waste |
| Customers | Credit accounts, loyalty points and tiers, vouchers, segments, personal offers, PDPA export/erase |
| Promotions | Rule engine (% off, fixed, happy hour, BOGO, buy X get Y, bundle price) |
| Analytics | Per-product demand forecasting and purchase list, Apriori bundles, expiry urgency markdowns, slow-mover clearance plan, insights, alerts |
| Owner | HTTPS dashboard and REST API on the shop network, about 50 reports with Excel/PDF export |
| Shop network | Main Till + Cashier Tills over the LAN; tills keep selling offline and sync once |
| Cloud (optional) | Branch summaries, owner phone app (PWA), signed subscription licences, PayHere |
| Safety | Roles and permissions, audit log, encrypted backups with restore checks, exact cents, versioned migrations |

## Quick start (development)

```bash
git clone <repo> SmartGrocer && cd SmartGrocer
python -m venv venv
venv\Scripts\activate            # Windows   (Linux/macOS: source venv/bin/activate)
pip install -r requirements.txt
python main.py                   # first start offers a demo database
python -m pytest -q tests        # about 400 tests
```

## Documents

| Document | For |
|---|---|
| [docs/SOFTWARE_DESCRIPTION.md](docs/SOFTWARE_DESCRIPTION.md) | What the software does, screen by screen (owners, staff, trainers) |
| [docs/DEVELOPER_GUIDE.md](docs/DEVELOPER_GUIDE.md) | Setting up a development machine, code layout, rules, tests, releases |
| [docs/HOSTING_GUIDE.md](docs/HOSTING_GUIDE.md) | Installing at a shop (tills, network, backups) and running the cloud server |
| [docs/UPGRADE_GUIDE.md](docs/UPGRADE_GUIDE.md) | Moving a live shop to a new version safely |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | The three layers and the dependency rule |
| [docs/API_DOCUMENTATION.md](docs/API_DOCUMENTATION.md) | REST API |
| [docs/KPI_DEFINITIONS.md](docs/KPI_DEFINITIONS.md) | How every dashboard figure is calculated |
| [docs/TAX_AND_RAMIS.md](docs/TAX_AND_RAMIS.md) | VAT, SSCL and IRD RAMIS status |
| [docs/HARDWARE_AND_RAMIS.md](docs/HARDWARE_AND_RAMIS.md) | Printers, scanners, drawers, scales, card terminals |
| [docs/CHANGELOG.md](docs/CHANGELOG.md) | Every release |
| docs/history/ | Earlier guides and notes, kept for reference |

## Folder layout

```
main.py                 start the till program
smartgrocer/            the till program (core, intelligence, management layers - see ARCHITECTURE.md)
  gui/                  CustomTkinter screens (gui/views/*)
  dashboard/, api/      owner dashboard and REST API
  intelligence/         forecasting add-ons, findings, segments, alerts, assistant
  data/real_catalog.csv product catalogue used by the importer
smartgrocer_cloud/      the optional cloud server (Starlette)
cloud/                  Docker, Caddy and .env.example for the cloud server
installer/              PyInstaller spec, Inno Setup script, build_windows.bat
scripts/                rehearse_upgrade.py, build_real_catalog.py
tests/                  pytest suite (runs on GitHub Actions, Windows, Python 3.13 and 3.14)
docs/                   the documents above
```

Not in git (created when the program runs): `data/` (the database), `exports/` (backups, logs,
certificates, settings), `venv/`. Never commit them.

## Licence

Proprietary - Balasuriya Group Software Solutions. All rights reserved.
