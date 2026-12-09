# Upgrading the shop to the core-hardening version

This version (branch `core-hardening`, December 2026) fixes the financial and
data-safety problems found in the technical review. Your sales history is kept
as it is: the upgrade only adds columns and tables, and was tested on a copy of
the shop's real database with identical totals before and after.

## What changes for the people using the till

| What | Before | Now |
|---|---|---|
| A credit sale over the customer's limit | Refused, but stock was still reduced | Refused and nothing changes |
| Selling loose goods (0.1 kg, 0.25 L) | The last bit of stock could not be sold | Sells down to exactly zero |
| A Cashier Till that loses the network | Kept selling, but synced sales could land on the wrong invoice and erase other tills' stock | Keeps selling; each sale is sent once, complete and correct |
| Other changes on an offline Cashier Till (new customer, holding a cart, stock) | Allowed, but synced unreliably | A message says to reconnect first; selling still works |
| An offline sale the Main Till can't accept (e.g. product deleted meanwhile) | Sync stopped for everything | Kept safely on the till and listed for the Owner to check; the rest sync |
| Logging in | Unlimited tries; PINs stored readable in the database | 5 wrong tries lock that account for 5 minutes; all PINs stored encrypted (hashed) |
| Default PINs (1234, 0000) and 3-digit PINs | Allowed | That person is asked to choose a new PIN of 4+ digits after logging in |
| Pairing a Cashier Till | 4-digit code, unlimited guesses | 6-digit code for new setups; 5 wrong guesses block that PC for 10 minutes |
| Backups | Manual only, could miss the latest sales | Automatic daily backup (kept 30 days) plus the manual button; every backup is checked |
| Returns | Could return more than was sold; refunded the list price | Can't return more than was sold; refunds what the customer actually paid |

## Moving the shop to the new version (do this at closing time)

Update every till at the same time. A Cashier Till still on the old version
would sync offline sales the old, unsafe way.

1. On every till, finish any open sale, then close the day and close SmartGrocer.
2. On a Cashier Till that shows queued offline sales, reconnect first and press
   **Sync Now** until the queue is empty.
3. On the Main Till, make a backup: copy `data\smartgrocer.db` from
   `OneDrive\Documents\Ruhuna Research\Project\SmartGrocer\SmartGrocer\` to a
   USB drive.
4. Copy the same `smartgrocer.db` into `C:\dev\RuhunaResearch\SmartGrocer\data\`
   (replace the test copy there). The database now lives outside OneDrive,
   which stops OneDrive from interfering with it while the till is running.
5. Copy `exports\till_config.json`, `exports\notify_config.json` and the two
   `mobile_scan_*.pem` files into `C:\dev\RuhunaResearch\SmartGrocer\exports\`
   so the till keeps its network settings, email alerts and phone-scanner certificate.
6. Start the new version from `C:\dev\RuhunaResearch\SmartGrocer`:
   `venv\Scripts\python main.py` (create the venv once with
   `python -m venv venv` and `venv\Scripts\pip install -r requirements.txt`).
   The upgrade runs automatically on first start (under a second).
7. Log in as each person: anyone with a default or 3-digit PIN is asked to
   choose a new one.
8. Run through the checklist below before the shop opens.

To go back, close the app and copy the USB backup from step 3 back into the
old OneDrive folder; the old version still runs from there.

## Checklist before opening (about 15 minutes)

- [ ] Log in as Owner, Admin and a Cashier. A wrong PIN 5 times shows "Account Locked".
- [ ] Sell one scanned item for cash and one by phone scanner.
- [ ] Sell 0.25 kg of a loose item (if the shop sells any).
- [ ] Try a credit sale above a customer's limit: it is refused and that item's stock does not change.
- [ ] Hold a cart, resume it, finish the sale.
- [ ] Return one item from a sale; try to return more than was bought (refused).
- [ ] Void a sale; its stock comes back.
- [ ] Cashier Till: unplug the network, sell 2 items, plug it back in, wait 20 seconds or press Sync Now. On the Main Till, check that the sale appears once with the right items, and that stock went down by both tills' sales.
- [ ] Reports -> Backup Database shows "Saved and checked".
- [ ] Next day: `exports\backups` contains an `auto_backup_...db` file.

## What is not in this version yet

These were recommended in the review and come next:

- Money stored as whole cents in the database (today amounts are rounded
  exactly before saving, which fixes the visible problems; the column type
  change is the next schema step).
- Full stock-movement history (ledger), voids as separate reversal records, credit notes.
- The owner dashboard (FastAPI + Plotly Dash), expenses, profit and loss.
- Thermal (ESC/POS) receipt printing and cash-drawer opening.
- Encrypted backups and a Windows installer.
