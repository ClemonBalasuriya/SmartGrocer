# Upgrading a live shop

Every SmartGrocer upgrade only adds tables and columns; the database upgrades itself the first
time the new version starts. Do it at closing time, with a backup, after a rehearsal.
(Older guides for 2.0 and 3.0 are in `docs/history/`.)

## 1. The day before

1. On a development PC, run all tests on the new version (`DEVELOPER_GUIDE.md` §5).
2. Copy today's shop database to the development PC (never work on the original) and rehearse:

   ```bat
   venv\Scripts\python scripts\rehearse_upgrade.py "C:\dev\shop-copy\data\smartgrocer.db"
   ```

   Invoices, sales total, stock, customer credit and the cents audit must match before and after.
   Exit code 1 means stop and investigate.
3. Build the installer (`DEVELOPER_GUIDE.md` §8) or prepare the updated source folder.

## 2. At closing time (Main Till first)

1. Close the day (Z report). Close SmartGrocer on **every** till.
2. Back up: copy the whole data folder (`%LOCALAPPDATA%\SmartGrocer`, or `data\` + `exports\`
   for a source install) to a USB drive. Keep the previous installer.
3. Install the new version on the Main Till (installer, or `git pull` +
   `venv\Scripts\pip install -r requirements.txt` for a source install).
4. Start SmartGrocer on the Main Till; the upgrade runs during start-up. Log in as Owner.
5. Check: a test sale and its void, X Report, Reports → "Research findings built into the
   software" (every row "yes"), Network → Background Jobs.
6. Upgrade and start each Cashier Till; make one test sale on each and confirm it reaches the
   Main Till.

## 3. The first week

- Watch Network → Background Jobs and the owner's alerts daily.
- Click through every screen changed in this version (see `CHANGELOG.md`).
- Keep the USB backup until the week has passed without problems.

## If something goes wrong

Close SmartGrocer on every till, put the backed-up data folder back, and reinstall the previous
version. The backup was taken before the upgrade, so the previous version opens it as it was.
