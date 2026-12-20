# Moving the shop to SmartGrocer 3.0

3.0 adds features; it does not remove any. The database upgrade only adds tables and columns,
and it runs by itself the first time 3.0 starts. Still, do it at closing time, with a backup.

## Before you start (on the Main Till)

1. Close the day as usual (Z report) and close SmartGrocer on **every** till.
2. Make a backup: copy the whole `data` folder (or `%LOCALAPPDATA%\SmartGrocer` for an installed
   copy) to a USB stick. Keep the 2.0 installer / folder too, in case you need to go back.
3. In the SmartGrocer folder: `git pull`, then `venv\Scripts\pip install -r requirements.txt`
   (adds openpyxl and reportlab for Excel/PDF reports and labels).

## Rehearse on a copy first (5 minutes, recommended)

```
venv\Scripts\python scripts\rehearse_upgrade.py "path\to\a\COPY\of\smartgrocer.db"
```

It upgrades the copy and prints the invoice count, sales total, stock and credit before and after.
They must match. It never touches the live database.

## Upgrade

1. Start SmartGrocer on the Main Till. The upgrade runs during start-up (a few seconds).
2. Log in as the Owner. Check: Reports -> X Report opens; a test sale and a void work.
3. Start the Cashier tills. They pick up the new features from the Main Till.

## Set up (once, about 20 minutes)

- **Staff -> Role Permissions**: check what each role may do. Give people the new roles
  (Manager, Supervisor, Stock Manager, Accountant) on the Staff screen.
- **Customers -> Loyalty Settings**: loyalty stays OFF until you switch it on. Suggested start:
  1 point per Rs. 100, 100 points = Rs. 50, points last 365 days.
- **Loyalty -> Tier Settings**: Silver / Gold / Platinum spend levels (default 25,000 /
  100,000 / 300,000 LKR a year).
- **Inventory -> Stock Levels & Min Price** for items that must never be sold below a price.
- **Network -> Shop Details**: shop name, address, phone and receipt footer.
- **Network -> Backup Copy Folder**: a USB stick or synced folder for a copy of each daily backup.
- Optional limits (ask for help to set): cash-out approval, adjustment approval, PO approval,
  block below-cost sales.

## What changes for staff

- Cart: **Change Price** button (needs a reason), Voucher code box, promotions apply by
  themselves and the savings show beside the total.
- Split payment: bank transfer and LankaQR, each with a reference box.
- Reports screen: Cash In / Out, Hand Over Shift, X Report, Past Z Reports, Export.
- The customer box also accepts a member card number (scan the card's QR).

## If something goes wrong

Close SmartGrocer, put the backup `data` folder back, and run the 2.0 version. Nothing in 3.0
changes the 2.0 tables, so a 2.0 install keeps working with a restored 2.0 backup.
