# Hosting guide

Part A installs SmartGrocer at a shop (one or more tills on the shop's own network). Part B runs
the optional SmartGrocer Cloud server for branches, the owner's phone app and subscriptions.
The tills never depend on the cloud: they keep selling with no internet.

---

## Part A - Installing at a shop

### A1. What the shop needs

| Item | Minimum |
|---|---|
| Till PC | Windows 10/11 64-bit, 8 GB RAM, SSD, 1366x768 screen or larger |
| Network | One router or switch; all tills on the same private network (cable preferred for the Main Till) |
| Power | A UPS on the Main Till and the router |
| Backup media | A USB drive or a synced folder for the daily backup copy |
| Optional | Thermal receipt printer, cash drawer, barcode scanner, label printer, second screen (see `HARDWARE_AND_RAMIS.md`) |

### A2. Install on each till

1. Run `SmartGrocer-Setup-<version>.exe` (built as in `DEVELOPER_GUIDE.md` §8) as an administrator.
   It installs to `C:\Program Files\SmartGrocer`, keeps the shop's data in
   `%LOCALAPPDATA%\SmartGrocer` (`data\` database, `exports\` backups, logs and settings), and
   allows SmartGrocer through Windows Firewall on **private** networks only.
2. Set the shop's Wi-Fi/LAN to *Private* in Windows network settings, or the tills cannot reach
   each other.
3. Start SmartGrocer, log in as Owner (PIN `1234` on a new database) and **change the PIN
   immediately** (Staff → Change My PIN). Create staff accounts with their own roles.
4. Network → Shop Details: shop name, address, phone, receipt footer.

Running from source instead of the installer is fine too (`DEVELOPER_GUIDE.md` §1); the data
then lives in `data\` and `exports\` beside `main.py`.

### A3. Several tills (Main Till and Cashier Tills)

| Port | Used by |
|---|---|
| 8790 (HTTPS) | Cashier Tills talking to the Main Till |
| 8800 (HTTPS) | Owner dashboard and REST API on the shop network |
| phone scanner | Shown on the POS screen when "Phone Scanner" is started |

1. Choose the PC that stays on all day as the **Main Till**; it holds the shop database.
2. Main Till: Network → **Share This Till's Data**. Note the address and pairing code.
3. Each other PC: install, then Network → **Connect to Another Till**, enter the address and
   code. Do not copy a database to a Cashier Till.
4. Give the Main Till a fixed IP address (router DHCP reservation) so the address never changes.
5. If the network drops, a Cashier Till keeps selling from its offline copy and sends each sale
   to the Main Till exactly once when the network is back (Network → Sync Now shows the queue).

### A4. Owner dashboard

Network → **Owner Dashboard** starts the HTTPS dashboard on port 8800 for phones and PCs on the
shop network. It uses a self-signed certificate (accept it once on each device). The dashboard
password and API keys are set in the program, never in files you share.

### A5. Backups (do not skip)

- SmartGrocer makes an encrypted daily backup into `exports\backups`. Set **Network → Backup
  Copy Folder** to a USB drive or synced folder so a copy leaves the PC.
- Network → **Background Jobs & Backup Check** restores the latest backup into a temporary
  file and checks it weekly; a failure shows in the owner's alerts.
- Once a month, restore a backup on another PC to prove it works.
- To restore: close SmartGrocer on every till, replace `data\smartgrocer.db` with the restored
  file, start the Main Till first.

### A6. Licence and support access

If the shop subscribes through SmartGrocer Cloud (Part B), its licence is verified offline on
the till. **Selling never stops** because of a licence; only branch sync and the owner app pause
after the grace period.

---

## Part B - SmartGrocer Cloud server (software vendor)

The cloud only receives summaries (sales in cents, sales per product, stock levels, alerts). It
never receives customer names, phone numbers, staff names or PINs.

### B1. What it does

| Part | What it does |
|---|---|
| Branches | Each branch's Main Till sends its summaries every few hours and on Sync Now. The last 7 days are re-sent, so late voids are corrected and nothing is counted twice. |
| Owner app | `https://<domain>/app` on a phone → Add to Home Screen (Android and iPhone). Today's sales, 7 days per branch, top products, low stock, alerts, stock search, transfer requests. |
| Transfers | The owner requests stock from one branch to another; the sending till ships it, the receiving till books it as batch `TRF-<id>`. |
| Subscriptions | Each shop has an Ed25519-signed licence (plan, end date, branches), renewed by hand after a bank transfer or by PayHere card payment. |

### B2. Server requirements

- A Linux VPS (1 vCPU, 1-2 GB RAM, 20 GB disk is enough for many small shops) with Docker and
  the Docker Compose plugin.
- A domain or sub-domain (for example `cloud.example.lk`) whose DNS **A record** points to the
  VPS. Ports 80 and 443 open.

### B3. Install

```bash
git clone <repo-url> SmartGrocer && cd SmartGrocer
cp cloud/.env.example cloud/.env
nano cloud/.env          # fill in every value, see below
docker compose -f cloud/docker-compose.yml up -d --build
docker compose -f cloud/docker-compose.yml logs -f app     # check it started
```

`cloud/.env`:

| Variable | Value |
|---|---|
| `SG_DOMAIN` | the domain, e.g. `cloud.example.lk` (Caddy gets HTTPS for it automatically) |
| `SG_PUBLIC_URL` | `https://` + the domain |
| `SG_SESSION_SECRET` | a long random string: `python -c "import secrets; print(secrets.token_urlsafe(48))"` |
| `SG_ADMIN_PASSWORD` | 12+ characters, for `/admin` |
| `SG_BANK_DETAILS` | bank account text shown to shops that pay by transfer |
| `PAYHERE_MERCHANT_ID`, `PAYHERE_MERCHANT_SECRET`, `PAYHERE_SANDBOX` | optional, see B6 |

`cloud/.env` is git-ignored. Never commit it or paste it into chat or e-mail.

### B4. Add a shop

At `https://<domain>/admin`:

1. **New shop** - shop name, owner's e-mail, first owner password.
2. **Bank transfer received** (or PayHere) - records the payment and extends the licence.
3. **New branch / till key** - one per branch; the key is shown **once**, copy it.
4. **Plans** - set real prices (a price of 0 hides the plan from the shop's Subscribe page).

### B5. Connect a till

On the branch's Main Till: Network → Cloud & Devices → **Cloud & Branches** → Connect, enter
the cloud address and the till key, then **Sync Now**. The key is kept in Windows Credential
Manager (or the shop database if `keyring` is missing), never in code.

### B6. PayHere (optional)

1. PayHere account → Integrations → Add Domain/App → your cloud domain. Copy the merchant secret
   for that domain (approval can take a day).
2. Put the merchant ID and secret in `cloud/.env`; keep `PAYHERE_SANDBOX=1` until a sandbox
   payment works, then `0`, and restart (`docker compose ... up -d`).
3. PayHere notifies `https://<domain>/payhere/notify`; the server checks `md5sig` and extends the
   licence only for `status_code` 2, once per payment.

### B7. Backups, updates and monitoring

- **Back up the Docker volume `sgdata` daily** (it holds `cloud.db` and the licence signing key):

  ```bash
  docker run --rm -v cloud_sgdata:/data -v /root/backups:/b alpine \
      tar czf /b/sgdata-$(date +%F).tgz -C /data .
  ```

  (`docker volume ls` shows the exact volume name.) Copy the archive off the server. **If the
  signing key is lost, tills no longer accept new licences** and every till must be paired again.
- **Update**: `git pull && docker compose -f cloud/docker-compose.yml up -d --build`.
- **Health**: `https://<domain>/health` returns 200 when the app is up. Point an uptime monitor at it.
- **Logs**: `docker compose -f cloud/docker-compose.yml logs --tail 200 app`.

### B8. Security notes

- All secrets come from `cloud/.env`; owner passwords are stored with scrypt; till keys only as
  hashes; logins and forms are protected against cross-site requests; failed logins are slowed.
- Keep the VPS patched (`apt upgrade`), allow only ports 22, 80 and 443, use SSH keys.

### B9. Not included yet

Online ordering for customers, an app-store app (the owner app is a PWA), head-office price
changes pushed to branches. One SQLite file serves many small shops; move to PostgreSQL if it
grows to hundreds of busy branches.
