# Moving the shop to SmartGrocer 2.0

Version 2.0 (branch `core-hardening`) fixes the problems found in the December 2026
technical review and adds the roadmap features: owner dashboard, expenses, write-offs,
deliveries, manager approval, receipt printing, encrypted backups and optional VAT. Your
sales history is kept: the upgrade only adds columns and tables. It was tested on a copy of
the shop's real database (16,732 sales, 53,012 items): every total, stock count and credit
balance was identical afterwards, and the new stock ledger explained all stock.

## Do this at closing time

Update every till at the same time - an old Cashier Till would still sync offline sales the
old, unsafe way.

1. Finish open sales, close the day, close SmartGrocer on every till.
2. On a Cashier Till that shows queued offline sales: reconnect, press **Sync Now** until empty.
3. Main Till: copy `data\smartgrocer.db` from the OneDrive SmartGrocer folder to a USB drive.
4. Copy that `smartgrocer.db` into `C:\dev\RuhunaResearch\SmartGrocer\data\` (replace the
   test copy). The database then lives outside OneDrive.
5. Copy `exports\till_config.json`, `exports\notify_config.json` and the two
   `mobile_scan_*.pem` files into `C:\dev\RuhunaResearch\SmartGrocer\exports\`.
6. In `C:\dev\RuhunaResearch\SmartGrocer` run once:
   `python -m venv venv` then `venv\Scripts\pip install -r requirements.txt`
   (adds the dashboard, printer and Credential Manager packages).
7. Start it: `venv\Scripts\python main.py`. The upgrade runs on first start (under a second).
8. Log in as each person; default or 3-digit PINs must be changed.
9. Run the checklist below.

To go back: close the app and use the old OneDrive copy with the USB backup from step 3.

Later, for a second shop: `installer\build_windows.bat` builds a normal Windows installer.

## Checklist before opening (about 25 minutes)

Till:
- [ ] Log in as Owner, Admin, Cashier. Five wrong PINs shows "Account Locked".
- [ ] Sell by USB scanner and phone scanner; sell 0.25 kg of a loose item.
- [ ] Credit sale over a customer's limit is refused; that item's stock doesn't change.
- [ ] As a Cashier, give a discount: a manager approval box appears; an Admin PIN approves it.
- [ ] Hold, resume and finish a cart. Return one item (shows a CN number). Void a sale (Owner).
- [ ] Reprint a receipt: it says DUPLICATE COPY.
- [ ] Network -> Receipt Printer: enter the printer, Print Test Page; a cash sale opens the drawer.
- [ ] Inventory -> Receive Delivery (GRN) with two items; Write Off one expired item; add an extra barcode and scan it.
- [ ] Expenses: add a drawer expense; Close Day shows it taken off expected cash.
- [ ] Cashier Till: unplug the network, sell 2 items, plug back in, Sync Now; on the Main Till the sale appears once with the right items and stock.
- [ ] Reports -> Backup Database, and Encrypted Backup to a USB drive.

Owner dashboard:
- [ ] Network -> Owner Dashboard shows an address. Open it on a phone on the shop Wi-Fi,
      accept the certificate warning once, log in with the Owner PIN.
- [ ] Today's sales match the till's Reports -> Daily Sales Summary.
- [ ] Insights -> Refresh insights now; a minute later forecasts and the order list appear.
- [ ] Log in as an Admin: Finance and Accounts are not shown.

Next day:
- [ ] `exports\backups` has an `auto_backup_...db`; `exports\logs\smartgrocer.log` exists.

## What changes for staff

| What | Before | Now |
|---|---|---|
| Credit sale over limit | Refused, but stock went down | Refused, nothing changes |
| Loose goods (kg, litres) | Last bit couldn't be sold | Sells to exactly zero |
| Offline Cashier Till | Sales could land on the wrong invoice | Each sale arrives once, complete |
| Other changes while offline | Allowed, synced badly | Message: reconnect first (selling still works) |
| Wrong PINs | Unlimited | 5 tries, then 5-minute lock |
| Cashier discount / return | Refused | Allowed with an Admin's PIN |
| Expired or damaged stock | No screen | Inventory -> Write Off |
| Shop expenses | Not recorded | Expenses screen |
| Receipts | Opened in Notepad | Printed straight to the thermal printer (if set up) |
| Backups | Manual, could miss recent sales | Daily automatic + checked; encrypted copies for USB |
| Owner's view | Only at the till | Phone dashboard on the shop Wi-Fi |
