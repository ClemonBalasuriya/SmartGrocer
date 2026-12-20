# SmartGrocer Cloud – branches, owner app and subscriptions (3.7)

The tills keep working completely offline. The cloud only receives summaries. It never receives
customer names, phone numbers, staff names or PINs.

## What it does

| Part | What it does |
|---|---|
| Branches | Each branch's Main Till sends its daily sales (in cents), sales per product, stock levels and alerts every few hours, and when someone presses Sync Now. The last 7 days are re-sent each time, so late voids and returns are corrected and nothing is counted twice. |
| Owner app | Open `https://<your-domain>/app` on the owner's phone and choose **Add to Home Screen**. It works on Android and iPhone without an app store. It shows today's sales and the last 7 days for every branch, top products, low stock, alerts, a stock search across branches, and stock transfer requests. |
| Transfers | The owner requests "5 x Tea from Main to Galle". The sending till takes the stock out (stock ledger `adjust`, ref `transfer #`) and marks it shipped. The receiving till receives it as a batch `TRF-<id>`. Perishable stock needs the pack's expiry date. |
| Subscriptions | Each shop has a signed licence (plan, end date, number of branches). It is renewed either by hand when a bank transfer arrives (the admin page) or automatically by PayHere card payment, once or monthly. |
| Licence on the till | The till checks the signed licence offline. **Selling never stops.** Reminders start 14 days before the end date. After it ends there are 14 days of grace; after that, branch sync and the owner app pause until the licence is renewed. |

## 1. Run the server (once, by the software vendor)

You need a Linux VPS with Docker, and a domain name whose A record points at the VPS.

```
git clone <your SmartGrocer repo> && cd SmartGrocer
cp cloud/.env.example cloud/.env      # fill it in - see the comments inside
docker compose -f cloud/docker-compose.yml up -d --build
```

Caddy gets and renews the HTTPS certificate automatically. The data (`cloud.db` and the licence
signing key) lives in the Docker volume `sgdata`, so back that volume up daily. **If the signing key is
lost, the tills will no longer accept new licences**, and you would have to pair every till again.

## 2. Add a shop (admin page `https://<domain>/admin`)

1. **New shop**: enter the shop name, the owner's email and a first password for the owner.
2. **Bank transfer received** (or let the shop pay by PayHere): this records the payment and extends the licence.
3. **New branch / till key**: one per branch. The key is shown **once**, so copy it.

Plan prices start at 0, which hides them from the shop's Subscribe page. Set the real prices under **Plans**.

## 3. Connect a till

On the branch's Main Till, go to **Network → Cloud & Devices → Cloud & Branches → Connect**. Enter the
cloud address and the till key, then press **Sync Now**. The key is stored in Windows Credential Manager
when the `keyring` package is installed. Otherwise it is stored in the shop database, never in code.

## 4. PayHere (optional)

1. In your PayHere account, go to Integrations → Add Domain/App and enter the cloud domain. Approval
   can take up to a day. Copy the Merchant Secret it gives for that domain.
2. Put `PAYHERE_MERCHANT_ID` and `PAYHERE_MERCHANT_SECRET` in `cloud/.env`. Keep `PAYHERE_SANDBOX=1`
   until a sandbox payment works, then set it to `0`.
3. PayHere calls `https://<domain>/payhere/notify`. The server checks the `md5sig` signature and
   extends the licence only for `status_code` 2. A repeated notification for the same payment is
   counted once.

The PayHere code follows PayHere's own Checkout and Recurring API documentation (`smartgrocer_cloud/payhere.py`).

## Security notes

- Every secret (session secret, admin password, PayHere secret) comes from environment variables in
  `cloud/.env`. That file is in `.gitignore`.
- Owner passwords are stored with scrypt, and till keys are stored only as hashes.
- Logins and forms are protected against cross-site requests. Failed logins are slowed down.
- Licences are signed with Ed25519, so a licence edited by hand is rejected by the till.

## Not included yet

- **Customer-facing online ordering:** not included.
- **A native app store app:** the owner app is a web app (PWA).
- **Head-office price changes pushed to branches:** prices are still set on each branch's till.
- **Database:** one SQLite file serves many small shops. Move to PostgreSQL if it grows to hundreds of busy branches.
