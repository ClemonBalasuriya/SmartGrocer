# SmartGrocer POS 3.9 – Full Software Description

Balasuriya Group Software Solutions · December 2026. What the software does, screen by screen. For setting it up see `DEVELOPER_GUIDE.md` and `HOSTING_GUIDE.md`; for each release see `CHANGELOG.md`.

## 1. Overview

**SmartGrocer POS** is a point-of-sale and shop-management system for independent grocery shops in Sri Lanka, built by **Balasuriya Group Software Solutions**. It began as a University of Ruhuna final-year research project (BSc Financial Mathematics and Industrial Statistics) and now runs in a real grocery shop, holding more than 16,700 real invoices.

It does two jobs in one program:

- **Runs the shop day to day:** billing at the till, cash drawer, stock, suppliers, customer credit, loyalty, promotions and reports.
- **Supports decisions with research:** demand forecasting, market-basket (association rule) analysis, expiry-driven promotion and clearance suggestions, and plain-language insights. The research methods are kept as published and run in the background.

**Who uses it**

| Person | What they do in SmartGrocer |
| --- | --- |
| Cashier | Sells, takes payments, holds and recalls carts, registers loyalty customers |
| Supervisor | Approves discounts, voids and returns; cash in/out; shift hand-over; X report |
| Stock Manager | Receives deliveries, stock takes, corrections, purchase orders, product edits |
| Accountant | Finance pages, expenses, supplier payments, credit limits, report exports |
| Manager | All of the above except staff management and finance (unless the Owner allows) |
| Administrator | Everything a Manager can do, plus staff and the activity log |
| Owner | Everything, including role permissions, restore and tax settings |

**Version history**

| Version | When | What it added |
| --- | --- | --- |
| 1.x | 2026 | Research prototype grown into a working till: billing, stock batches, credit customers, suppliers, multi-till LAN, phone scanner, research modules |
| 2.0 | Dec 2026 | Core hardening: safe money rounding, all-or-nothing checkout, safe offline sync, stock ledger, hashed PINs and lockout, owner web dashboard, VAT engine, encrypted backups, Windows installer |
| 3.0 | 19 Dec 2026 | Loyalty, tiers and vouchers; promotion engine; 7 roles with editable permissions; cash in/out, shifts and X/Z reports; purchase orders; price history; case and scale barcodes; labels; customer display; Excel/PDF/CSV reports; redesigned dashboard |
| 3.1 | 20 Dec 2026 | Customer segments; automatic personal offers; unusual-sales alerts; supplier price comparison; three-layer structure (core, intelligence, management) with an enforced rule; 21 reports |

The program is written in Python with a desktop till screen (CustomTkinter) and a SQLite database. It runs on ordinary Windows PCs and needs no internet connection to sell.

## 2. How it is set up

*Diagram: One Main Till holds the data; every other device works through it (SmartGrocer set-up · Main Till, Cashier tills, dashboard, hardware)*

- **Main Till.** One PC holds the shop database. It runs the till screen and the till server, which shares the database with other tills over the shop’s Wi-Fi or cable network (HTTPS, port 8790, paired with a 6-digit code). It also runs the owner dashboard. A shop with one counter simply uses this PC alone.
- **Cashier tills.** Extra counters run the same program in “Cashier Till” mode and read and write the Main Till’s database directly, so every till sees the same stock and prices at once.
- **Offline working.** If a Cashier till loses the network, it keeps selling from a local copy (“mirror”). Each sale is queued as one complete command and replayed on the Main Till when the link returns, with no duplicates (every sale carries a unique ID). Anything that can’t be replayed safely is put in a review list instead of being guessed. Points and vouchers are refused while offline, because balances live on the Main Till.
- **Phone scanner.** Any phone on the shop Wi-Fi can open a secure page and use its camera as a barcode scanner for the till.
- **Owner dashboard.** A web page on the shop network for phones and laptops. It is read-only and uses PIN login (see section 10).
- **Technology.** Python 3.13/3.14, CustomTkinter for the till screen, SQLite with write-ahead logging, Starlette/FastAPI and Uvicorn for the dashboard and REST API, statsmodels/pandas for research models, openpyxl and ReportLab for Excel/PDF, pyzbar/OpenCV for camera scanning. Windows installer built with PyInstaller and Inno Setup. Automated tests run on GitHub Actions.

**Three layers.** The program is organised in three layers, and an automated test fails the build if a layer reaches “up” into a higher one.

| Layer | What it holds | May use |
| --- | --- | --- |
| 1. Core POS | Billing, payments, cash drawer, stock and batches, purchasing, customers, loyalty and vouchers, promotion rules, staff and permissions, tills and offline sync, database, receipts | Nothing outside core |
| 2. Intelligence | Forecasting, bundles, promotion and clearance suggestions, insights, customer segments, personal offers, unusual-sales alerts, supplier price comparison | Core |
| 3. Management | Owner dashboard, REST API, reports and exports, backup tool, RAMIS submission, update check; later cloud sync and multi-branch | Core and intelligence |

So the till keeps selling even if a research model or the dashboard has a problem, research code can change without touching checkout, and a future cloud layer has a clear place. The list of which module belongs where is `smartgrocer/layers.py`, explained in `docs/ARCHITECTURE.md`.

## 3. Staff roles and permissions

Every staff member logs in with their own PIN. PINs are stored hashed (PBKDF2), never as plain text. After 5 wrong PINs the account locks for 5 minutes, every login attempt is recorded, and weak or default PINs (0000, 1234) must be changed at the next login.

**Seven roles.** Owner, Administrator, Manager, Supervisor, Stock Manager, Accountant and Cashier (who does what is in section 1). Exactly one Owner account always exists and cannot be deactivated.

**38 permissions, editable by the Owner.** Staff → Role Permissions shows every permission in plain words (for example “Void a sale”, “Change an item’s price at the till”, “See profit, expenses and payables”). The Owner ticks or unticks it per role, or resets a role to the standard set. Every change is logged with who made it and when. The Owner always keeps every permission, so the shop can’t lock itself out. Permissions are checked in the program’s code, not just by greying out buttons.

**Manager approval.** When someone tries an action their role doesn’t allow, a person who is allowed can approve it on the spot by choosing their name and typing their PIN. This applies to discounts, price changes, selling below cost or minimum price, voids, returns, write-offs, large stock corrections, large cash-outs and purchase orders. Nobody can approve their own request, and every approval goes into the activity log.

**Default access in brief**

| Area | Cashier | Supervisor | Stock Mgr | Accountant | Manager | Admin | Owner |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Sell, hold, reprint, add customers | ✓ | ✓ | ✓ |  | ✓ | ✓ | ✓ |
| Discounts, price changes, voids, returns |  | ✓ |  |  | ✓ | ✓ | ✓ |
| Cash in/out, shift hand-over, X report |  | ✓ |  |  | ✓ | ✓ | ✓ |
| Receive stock, stock takes, products, POs |  |  | ✓ |  | ✓ | ✓ | ✓ |
| Approve POs and large adjustments |  |  |  |  | ✓ | ✓ | ✓ |
| Promotions and loyalty settings |  |  |  |  | ✓ | ✓ | ✓ |
| Profit, expenses, payables (finance) |  |  |  | ✓ |  |  | ✓ |
| Staff management, activity log |  |  |  |  |  | ✓ | ✓ |
| Role permissions, restore, tax settings |  |  |  |  |  |  | ✓ |

## 4. Selling at the till

**Adding items.** Items go into the cart by:

- a USB barcode scanner or the phone scanner;
- typing a code or a name;
- quick-item buttons;
- category browsing.

One scan understands several kinds of barcode:

- the product’s own code or any of its extra barcodes;
- a **case barcode** (for example, one scan of a carton adds 12 pieces);
- a **weighing-scale label** (EAN-13 starting with 2, with the weight or price inside).

Quantities can be decimals for loose goods (0.25 kg).

**Prices.** Each product has cash, credit and wholesale prices, and the cashier picks the price tier. A customer can have **special prices**, which appear as soon as they are chosen. A line’s price can be **changed** with a reason (a dented tin, a price match). This needs permission or a manager’s PIN, and both the list price and the reason are kept on the invoice.

**Price safety.** Every product can have a **minimum selling price**, and going below it always needs approval. Selling below cost shows a warning, and the shop can choose to block it without approval.

**Discounts.**

- Research offers and promotion rules apply by themselves (section 7), and the savings show beside the total.
- A cashier can give a discount up to their limit; above that a manager approves.
- A **bill discount** (LKR or %) is saved on the invoice with its reason. It is also shared across the lines, so returns refund what was really paid.

**Paying.** Cash (with change shown), card, cheque, credit (on the customer’s account, within their credit limit), bank transfer and LankaQR. A sale can also be **split** across several of these. Card, transfer, LankaQR and cheque each take a reference number. **Loyalty points** and **vouchers** can pay part or all of the bill. Card payments are recorded only: there is no card-terminal link.

**Every sale is all-or-nothing.** Stock, invoice, payments, credit, points and vouchers are written in one step. If anything fails (not enough stock, credit limit, a changed voucher balance), nothing is saved. Stock is reduced by “take away n”, never overwritten, so two tills selling the last item at the same moment can’t both succeed. Money is rounded in exact decimals to the cent.

**Other till actions.**

- **Hold and recall** a cart (for example, a customer who forgot their wallet).
- **Returns:** part or all of a sale. The system refunds the price actually paid, issues a credit note (CN0000001…) and puts stock back. Points earned on the returned part are taken back, and any points or voucher money used goes back to the customer.
- **Voids** need the Owner’s approval. They record who, when and why, put stock back, reverse credit, points, vouchers and promotion usage, and never change the original figures.
- **Receipts** go to a thermal ESC/POS printer (USB/Windows or network), which can also open the cash drawer. Each receipt shows the shop name, address, footer, payments, VAT (when registered) and points earned and balance. Reprints say DUPLICATE COPY and voided sales say VOIDED.
- **Customer display:** an optional second window for a screen facing the customer. It shows the last item, the running total, the savings and the change.

## 5. Cash drawer, shifts and day end

- **Open the day.** At login the first person counts the opening float. One drawer session runs for the whole shop until the day is closed.
- **Expected cash** is worked out at all times as:
  - the opening float;
  - plus cash taken in sales and cash collected from credit customers;
  - plus cash put in;
  - minus cash refunds, expenses paid from the drawer, and cash taken out.

  Refunds that went back onto points, a voucher or a customer’s credit account are correctly left out.
- **Cash in / cash out.** A float top-up, petty cash or a bank deposit is recorded with a reason. Cash-out above a limit the shop sets needs a manager’s approval, and nobody can take out more than is in the drawer.
- **Shift hand-over.** The outgoing cashier counts the drawer, and the system records their over/short against their name. The next cashier’s shift starts straight away.
- **X report.** A mid-day summary any time, without closing anything. It shows:
  - sales count, gross, discounts and net;
  - totals for each payment type;
  - returns, voids, cash in and cash out;
  - expected cash, and sales by cashier.
- **Close the day (Z report).** Count the drawer; the system shows expected, counted and over/short, ends the last shift, and prints the Z report. Past Z reports can be reopened and reprinted at any time.
- **Expenses.** Rent, bills, wages, transport and so on, by category. Each is marked as paid from the drawer, the bank or the owner. Expenses are never deleted, only cancelled with a reason, and they feed the profit-and-loss report.

## 6. Customers, loyalty points, tiers and vouchers

**Customers.** A customer’s phone number is their loyalty ID. Any cashier can register a customer at the till in seconds. Each customer record holds:

- name, phone and address, plus category (Retail, Wholesale, Hotel / Restaurant, Staff, Other);
- birthday, email, and marketing consent with the date it was given;
- a **member code** with a check digit (M0000123x), printed on a member card with a QR code. Scanning the card at the till picks the customer.

The customer summary shows visits, lifetime and 12-month spend, last visit, tier and points.

**Credit accounts.** Each customer can have a credit limit (or the shop default). The system includes:

- a credit-limit check on every credit sale;
- settlements by cash, card or cheque;
- a statement per customer;
- an ageing list of what is owed and for how long;
- a list of customers over their limit.

**Loyalty points** (off until the Owner switches them on). The shop sets:

- points earned per LKR;
- a minimum bill;
- how many points make one redemption and what it is worth;
- a maximum redemption per bill;
- how long points last.

The suggested start is 1 point per Rs. 100 and 100 points = Rs. 50, with points lasting a year. Points are earned on the money actually paid, not on the part paid with points or a voucher. Redemption uses whole steps only, so spare points are kept. Every movement (earn, redeem, bonus, reversal) is a line in a ledger linked to its invoice, and a sale can never earn twice.

**Tiers.** Silver, Gold and Platinum are set by spending over the last 12 months (defaults Rs. 25,000 / 100,000 / 300,000). Each tier has a points multiplier (1× / 1.25× / 1.5×) and birthday points (50 / 100 / 200, given once a year on the birthday). Tiers are recalculated automatically a few times a day. A promotion can be limited to a minimum tier.

**Vouchers.**

- Issued for any amount with a reason and an optional expiry date. Codes look like SG-ABCDE-FGHJKx, with no easily confused characters and a check digit, so mistyped codes are caught.
- Printed as a slip with a QR code.
- Can be spent in part, with the rest staying on the voucher.
- Money goes back onto the voucher when a sale is returned or voided.
- Can be cancelled with a reason.
- Points can be turned into a voucher and a voucher back into points.

The Loyalty screen shows how much the shop owes in unspent voucher balances and points.

## 7. Promotions and research offers

There are two separate systems, so the research work stays exactly as published.

**Research offers** (Offers screen) are percentage discounts on a product or category, optionally for loyalty members only. They come from the thesis work. The **Promotions** and **Bundles** screens show research *suggestions* (for example, discount items near expiry, or pair items often bought together). Nothing is applied until a person decides.

**Promotion rules engine** (Promo Rules screen, new in 3.0) applies automatically at checkout when a rule matches.

| Type | Example |
| --- | --- |
| Buy one get one free | Every second soap free |
| Buy X get Y | Buy 2 rice, get tea at 50% off (same item or a different one; free or a % off) |
| Bundle price | Rice + tea + sugar for Rs. 550 |
| % off | 10% off all biscuits |
| LKR off each | Rs. 20 off each juice |
| Happy hour | 20% off bakery from 6 pm to 8 pm |

Each rule can have:

- start and end dates, days of the week and hours (including across midnight);
- a priority;
- a total use limit and a per-customer limit;
- “named customers only” and a minimum tier.

**Stacking rules are simple:** rules run in priority order. A normal rule only applies to a line with no discount yet, and then locks that line. A “stackable” rule may add on top, but never to a locked line. A line’s discount can never be more than the line itself. The cheapest qualifying items are the free ones.

Usage is counted per sale, and a voided sale frees its use again. The results report shows, for each promotion, the number of sales, the discount given and the revenue those sales brought in.

## 8. Products and inventory

**Products.** Each product has:

- a code (barcode) and extra barcodes;
- English and Sinhala names;
- a category and sub-category, and a brand;
- a unit (pcs, kg, l…) and pack size;
- cost, cash, credit and wholesale prices, and a minimum price;
- reorder level and maximum stock;
- whether it is perishable or a staple;
- pack units with their own barcodes (case of 12, and so on).

Prices imported as placeholders are flagged “CHECK PRICE” until someone confirms them. Removing a product deactivates it; its history is kept.

**Prices over time.** Every change to a cost or selling price is recorded automatically with the old and new value, and a reason when given. **Bulk price update** changes a whole category by %, by LKR or to a set price, rounded to the nearest 1/5/10. You see a preview before anything changes, and the update is logged.

**Product import.** Load an Excel or CSV list. A dry run first shows how many items will be added or updated and lists every problem row by row. Nothing is imported until the file is clean, and then it all goes in at once. New items start with zero stock.

**Stock in batches.** Every delivery becomes a batch with its cost, expiry date, manufacture date and supplier. Sales take from the oldest batch first (FIFO), and expiry alerts come from the batches.

**Stock ledger.** Every stock change is written to a ledger by the database itself (sale, void, return, receive, supplier return, count, adjust, waste). “Stock on hand” can always be proved against it: the dashboard’s “stock checks” card shows OK or the exact batches that disagree.

**Stock control.**

- **Stock take:** count a category at a time; see the differences and their value; apply them or keep them as a report.
- **Write off:** expired, damaged, spoiled or stolen stock, with its value at cost.
- **Corrections:** each needs a reason. Corrections worth more than a limit the shop sets wait for approval by someone else.
- **Reorder list:** items at or under their reorder level, with the quantity to order to reach maximum stock and the estimated cost.
- **Turnover and ageing:** how many times stock turned in the period, days of cover, and stock value by how long it has sat (0–30, 30–60, 60–90, 90–180, 180+ days).
- **Labels:** shelf labels and barcode stickers as a PDF (A4 sheets of 24 or 40, or 50×30 / 40×25 label rolls). This includes “reprint labels for items whose price changed this week”.

### The real shelf: packs taken from the back, old and new prices (added in 3.3)

The system books each sale against the batch that expires first. In a real grocery, customers often take the newest pack from the back of the shelf, and after a price rise packs with the old and the new printed price sit side by side. Then the records say the old batch is sold while old packs are still on the shelf, where they could expire unnoticed or be charged the wrong price. SmartGrocer handles this in four ways:

- **Rotation reminder at receiving.** When a delivery arrives and older stock is still in the shop, the receiving screen says how many older packs are left and their earliest expiry, and asks staff to put them in front of the new ones.
- **The till notices a mismatch.** If the pack’s QR code gives a lot or expiry date, or the cashier picks the price printed on the pack, and the records show that batch as sold out, the sale still goes through and the item is flagged. When the QR code’s lot is in stock, the sale is booked to that exact batch.
- **Shelf Check list** (Inventory → Shelf Check, also on the till dashboard, in the owner’s alerts and as a report). It lists items flagged by the till, items whose oldest batch expires within 14 days while newer stock is also in the shop, and items with packs at two printed prices.
- **Count by date / price.** Staff count the packs on the shelf for each expiry date and printed price. The system moves the quantities between batches to match, recorded in the stock ledger as a shelf check. If the total is different, the difference is recorded as a normal stock count.

**Printed prices.** Each delivery can record the price printed on its packs (MRP). The till never charges more than the printed price. When packs at two prices are in stock, the till asks with one tap “Which price is on the pack?” and books the matching batch. Without a choice, older packs are charged their own printed price. If a delivery arrives with a higher printed price, the shelf price can be raised while the packs already in the shop keep their old price until they are sold. When the Owner raises a price in Edit Item, the system asks whether the packs already in the shop show the old price; for loose items with no printed price, the answer is no and the new price applies to everything. Lines charged a printed price are marked “price printed on the pack” and need no minimum-price approval.

## 9. Suppliers and purchasing

- **Suppliers.** Contact details, what is owed to each supplier (payables), payments, post-dated cheques with “cheques due” reminders, and returns to supplier, which reduce the payable and the stock.
- **Purchase orders.**
  - Create by hand or straight from the reorder list.
  - Orders below the shop’s approval limit are approved at once. Larger ones wait for someone else with “approve purchase orders”.
  - Print or send the order.
  - Receive it in one delivery or several, each with quantities, expiry and manufacture dates. Receiving more than ordered is refused.
  - The status moves Draft → Approved → Part received → Received (or Cancelled).
- **Deliveries (GRN).** A multi-item delivery is booked as one document (GRN0000001…), paid in cash, by cheque or on credit. A delivery is saved all-or-nothing, and **the same supplier invoice number can’t be entered twice** for one supplier. Each line becomes a stock batch, and the cost history per product shows how buying prices have moved.
- **Supplier price comparison** (3.1). For every item, it shows what each supplier charged last time and on average, how often, who is cheapest, and how far the others are above. A “cheaper elsewhere” list shows items last bought from a dearer supplier and the saving per unit. The reorder list names the cheapest supplier for each item. It’s on Purchase Orders → Supplier Prices and the dashboard’s Purchasing page.

## 10. Owner dashboard and reports

The dashboard opens from Network → Owner Dashboard on the Main Till. It works in a browser on any phone or laptop on the shop Wi-Fi. Owners, Administrators, Managers and Accountants log in with their till PIN, and each sees only the pages their role allows. It can never change shop data: it reads the database in read-only mode. It logs you out after 30 minutes without use, and it is protected against cross-site requests.

**Layout.**

- A sidebar menu (it slides out on phones).
- An **alert bell** for:
  - low stock, and batches expiring within 7 days;
  - a large cash variance at the last close;
  - approvals waiting, and customers over their credit limit;
  - tax submissions needing attention, and repeated wrong PINs;
  - **unusual sales** (3.1): spikes, quiet daily sellers, a day’s drop or jump, and cashier void or discount patterns.
- Every table can be searched, sorted by any column and paged.
- Every chart shows exact values when you point at it.
- New in 3.1: the Loyalty page shows customer segments and live personal offers, and the Purchasing page shows “cheaper elsewhere” items.

| Page | What it shows |
| --- | --- |
| Today | Today’s sales, basket, profit, same day last week, cash expected, low stock, expiring, stock checks, hourly sales, top items, payment mix |
| Sales | Any date range: sales, profit and margin, daily trend, categories, payment types, cashier performance |
| Stock | Stock value, running low, expiring soon, dead stock (no sale in 60 days), waste, stock takes |
| Products | Best and worst sellers by sales, profit or quantity |
| Purchasing | Open purchase orders, reorder list with cost, adjustments waiting for approval |
| Loyalty | Members per tier, member share of sales, points earned and redeemed, what is owed in points and vouchers, top customers, birthdays this week |
| Promotions | Discount given and revenue for each promotion, all rules |
| Insights | Research results: forecasts with ranges, purchase list, bundles, promotion and slow-mover suggestions, plain-language insights |
| Accounts | Customer credit ageing, supplier payables |
| Finance | Monthly profit and loss, expenses, cash sessions, VAT summary |
| Reports | Download any report as Excel, PDF or CSV |
| Staff | Cashier performance, activity log, wrong-PIN count, backup age, database size and version |

**21 reports**, each available as Excel (with a totals row), PDF or CSV, from the till (Reports → Export) or the dashboard:

- **Sales:** sales by day; sales by product; payments by type; unusual sales today.
- **Money:** profit and loss (sales, refunds, cost of goods, gross profit and margin, expenses by category, write-offs, net result); discounts and price changes (who, what, why); cashier shifts; cash in / out.
- **Customers and promotions:** customer segments; personal offers; loyalty points; vouchers; promotion results.
- **Stock and buying:** inventory turnover; stock ageing; reorder list (with the cheapest supplier); supplier price comparison; price changes; purchase orders.
- **Other:** demand forecast; activity log.

There are also CSV downloads on the dashboard pages, and X/Z reports printed at the till.

**REST API.** If FastAPI is installed, read-only JSON endpoints serve sales, top products and inventory with token login, for future apps. Its documentation pages are hidden unless switched on.

## 11. Research and analytics modules

These come from the final-year research and are kept unchanged. They run in the background (about every 20 hours), so the till never waits for them, and their results are stored for the dashboard and the till screens.

| Module | What it does |
| --- | --- |
| Forecasting (`forecasting.py`) | Daily demand forecasts per product with SARIMA/ARIMA-family time-series models and prediction ranges, using the Sri Lankan holiday and festival calendar (`calendar_sl.py`) |
| Purchase list | Turns the forecasts and current stock into suggested order quantities |
| Association rules (`association.py`) | Market-basket analysis (support, confidence, lift) to find items bought together, used for bundle suggestions |
| Promotions (`promotions.py`) | Suggests discounts for stock near expiry or overstocked, to cut waste |
| Clearance (`clearance.py`) | Finds slow movers and dead stock and suggests clearing them |
| Insights (`rag_insights.py`) | Writes short plain-language findings from the numbers (“weekend sales of X are rising”) |
| Synthetic data (`data_generator.py`) | Builds realistic test shops for experiments and automated tests |

The results tagged `thesis-results-2026-12` in git are the ones used for the thesis. The 3.0 promotion engine, loyalty and reports are separate modules and do not change any research algorithm.

### Customer intelligence and smart alerts (added in 3.1)

These four modules live in the intelligence layer (`smartgrocer/intelligence/`). They read shop data and never change a sale.

**Customer segments.** Every named customer is placed in one group, with the reason shown, from how recently, how often and how much they bought over the last 12 months.

| Segment | Rule (in order) | What to do |
| --- | --- | --- |
| No purchases | Registered but never bought on their account | Invite them in |
| Inactive | Nothing for more than 90 days | Consider a win-back message (when SMS is chosen) |
| At risk | 4+ visits this year, but none for 45–90 days | Win them back – they get a come-back offer |
| New | First purchase in the last 30 days | Turn them into regulars |
| High value | Top 20% by 12-month spend, and 6+ visits | Look after them |
| Regular | 6+ visits in the year | Keep them coming |
| Occasional | Everyone else still active | – |

Segments appear as a column on the Customers screen, on Loyalty → Customer Segments (with the at-risk list), on the dashboard’s Loyalty page, and in the Customer segments report. The thresholds can be changed in one place.

**Automatic personal offers.** One offer per customer, chosen from their segment and their own buying:

- **At risk:** 10% off the item they buy most (“We miss you”).
- **High value and Regular:** 5% off an item often bought with their favourite. This comes from the research bundle results, or else from items found on the same bills.
- **New:** 5% off their first item again.

Each offer is saved as a normal promotion rule that only that customer can use: once, within 14 days. The till applies it by itself when the customer is chosen, and their receipt reminds them (“Your offer: 10% off Rice, until …”). A customer who already holds a live offer isn’t given another. The Owner previews and creates offers from Loyalty → Personal Offers, and can switch on an automatic weekly run (off by default). The Personal offers report shows whether each offer was used and the discount it cost.

**Unusual-sales alerts.** These are checked every time the dashboard opens and shown in the alert bell and the Unusual sales report, each with what was seen and what is normal:

- a product selling far more today than usual: 3+ standard deviations above its 28-day daily average, and at least 5 units (a price mistake, a bulk buyer, or a shelf about to run empty);
- a product that normally sells every day selling nothing yesterday (out of stock, mis-shelved or a barcode problem);
- yesterday’s shop sales 40% below or 60% above the average of the same weekday over the last 4 weeks;
- a cashier with 3 or more voids today, or discounts over 10% of their sales today.

**Supplier price comparison** is described in section 9.

## 12. Tax (VAT) and IRD RAMIS readiness

- **VAT engine** (off by default; switch on in Reports → Tax / VAT Settings once the shop is VAT-registered):
  - VAT categories per product, with rates that start on a given date;
  - prices that include or exclude VAT;
  - VAT on each invoice line and a VAT summary on receipts;
  - the customer’s TIN on the invoice;
  - a monthly VAT summary and debit notes.
- **RAMIS.** There is an adapter interface and a submission queue, ready for the Inland Revenue Department’s RAMIS e-invoicing. Only a **mock** adapter exists today. No real IRD endpoints, fields or rules have been invented, and the software must not be described as IRD-approved until official specifications and onboarding are in place. Failed or queued submissions appear in the dashboard’s alert bell.

## 13. Security, data safety and backups

- **Logins:** hashed PINs, lockout after 5 wrong tries, a record of every attempt, and forced change of weak PINs.
- **Till network:** HTTPS with the shop’s own certificate, 6-digit pairing code, limits on pairing attempts, and an allow-list of database commands (a Cashier till can’t drop tables or attach files).
- **Records that can’t be quietly changed:** voids, returns, discounts, price changes, permission changes, approvals, stock corrections and staff changes are all logged with who, when and why. Invoices are never edited after the sale.
- **Secrets:** email and SMS passwords are kept in Windows Credential Manager, not in files or code. The dashboard’s signing key is generated per install.
- **Backups:**
  - an automatic daily backup using SQLite’s safe online-backup method, checked after writing, with the last 30 kept;
  - manual backups whenever you want;
  - **encrypted** backups (password-protected) for USB or cloud;
  - each daily backup also copied to a folder you choose (a USB stick or a synced folder). Only the finished file is copied; the live database never runs from a cloud folder.
- **Restore** (Owner only) checks the backup first and keeps a safety copy of the current data before replacing it.
- **Error log:** problems are written to a log file for support, instead of crashing the till.

## 14. Installing, upgrading and settings

- **Installing:** a Windows installer (`SmartGrocer-Setup-3.0.0.exe`, built by `installer\build_windows.bat`, which runs all tests first) puts the program in Program Files. Shop data lives in `%LOCALAPPDATA%\SmartGrocer` and is never touched when installing, updating or uninstalling. A developer copy runs from the source folder with a Python virtual environment.
- **First run:** a brand-new shop gets a setup screen to enter the shop name, address, phone and receipt footer, set a new Owner PIN (replacing the default) and turn loyalty points on or off. These can be changed later in Network → Shop Details.
- **Upgrading:** the database upgrades itself on first start. It only ever *adds* tables and columns, and each step is recorded with a schema version (now 7). `scripts\rehearse_upgrade.py` tries the upgrade on a copy first and compares invoices, sales total, stock and credit before and after. On a copy of the real shop data (16,732 invoices, Rs. 50,203,300.79, stock 2,455) every figure stayed the same. The step-by-step guide is `docs/UPGRADE_GUIDE.md`.
- **Updates:** “Check for Updates” reads a small version file from an address the shop sets. Nothing downloads or installs itself, so a till never changes in the middle of a sale.
- **Settings screens:**
  - receipt printer (Windows or network, cash drawer on cash sales);
  - scale-label format;
  - customer display, and backup copy folder;
  - tax / VAT, loyalty settings and tier settings;
  - role permissions, and default credit limit;
  - approval limits (cash-out, stock adjustment, purchase orders) and “block below-cost sales”.

## 15. Technical reference

**Code layout** (repository `SmartGrocer`, branch `core-hardening`, version 3.0.0):

| Area | Modules |
| --- | --- |
| Checkout and money | `pos.py` (sales, returns, voids, holds, price rules), `money.py` (exact decimal rounding), `receipts.py`, `printing.py`, `vouchers_print.py` |
| Cash | `cash_drawer.py` (sessions, cash in/out, shifts, X/Z), `expenses.py` |
| Customers and loyalty | `customers.py`, `customers_ext.py`, `loyalty.py` (points, tiers, birthdays, vouchers) |
| Promotions | `promotions_engine.py` (rules), `offers.py` (research offers) |
| Products and stock | `catalog.py`, `catalog_ext.py` (brands, price history, bulk prices, units, scale labels, approvals, import, turnover), `inventory.py`, `stock_take.py`, `ledger.py`, `labels.py`, `import_products.py` |
| Buying | `suppliers.py`, `purchases.py` (GRN), `purchase_orders.py` |
| People and security | `staff.py`, `permissions.py`, `audit.py`, `notifications.py`, `logsetup.py` |
| Network | `netserver.py`, `netclient.py`, `offline_sync.py`, `mobile_scan.py`, `till_config.py` |
| Reports and dashboard | `reports.py`, `report_catalog.py`, `exports.py`, `dashboard/` (app, kpis, extra, analytics, charts, templates), `api/` |
| Tax | `tax.py`, `ramis/` (adapter, queue) |
| Research | `forecasting.py`, `association.py`, `promotions.py`, `clearance.py`, `rag_insights.py`, `calendar_sl.py`, `data_generator.py` |
| Set-up | `db.py`, `schema_v3.py`, `settings_store.py`, `updates.py`, `backup_tool.py`, `gui/` (app, screens, theme, customer\_display), `main.py` |

New in 3.1:

- `intelligence/` holds `segments.py`, `personal_offers.py`, `anomalies.py` and `supplier_prices.py`.
- `layers.py` lists every module’s layer, and `core/`, `intelligence/` and `management/` are the layer entry points (for example, `from smartgrocer.intelligence import forecasting`).
- `schema_shared.py` lets core create the dashboard-cache and RAMIS tables without importing those layers.

**Database.** SQLite, about 60 tables, with write-ahead logging and foreign keys on.

| Area | Main tables |
| --- | --- |
| Sales | `invoices`, `invoice_items`, `invoice_payments`, `invoice_voids`, `returns`, `credit_notes`, `held_invoices` |
| Stock | `products`, `stock_batches`, `stock_movements`, `product_barcodes`, `product_units`, `price_history`, `brands`, `product_categories`, `stock_takes`, `stock_adjustment_requests` |
| Buying | `suppliers`, `supplier_payments`, `supplier_returns`, `purchases`, `purchase_items`, `purchase_orders`, `purchase_order_items` |
| Customers | `customers`, `credit_settlements`, `customer_prices`, `loyalty_ledger`, `loyalty_tiers`, `vouchers`, `voucher_transactions` |
| Promotions | `offers`, `promotion_rules`, `promotion_usage` |
| Cash | `cash_sessions`, `cashier_shifts`, `cash_movements`, `expenses`, `expense_categories` |
| People | `staff`, `role_permissions`, `permission_changes`, `audit_log`, `login_events` |
| System | `shop_settings`, `app_settings`, `schema_version`, `analytics_cache`, `tax_rates`, `ramis_submissions`, `businesses`, `branches` |

**Quality.** There are 282 automated tests (pytest), run on GitHub Actions under Windows with Python 3.13 and 3.14. They cover:

- money rounding, all-or-nothing checkout, offline replay and the stock ledger;
- loyalty, vouchers, promotions and personal offers;
- roles, cash, purchasing and reports in every format;
- customer segments, unusual-sales alerts and supplier prices;
- dashboard pages over real HTTP;
- a full sale through a real Main Till network connection;
- upgrading an old database;
- the layer rule: core never imports intelligence or management, and intelligence never imports management.

Every bug fixed in 2.0 and 3.0 has a test that failed on the old code.

## 16. Added in 3.4 (from the software review)

A software review recommended a list of features. About a third of the list already existed (stock ageing, units, first-expiring-first-out selling, supplier returns, expenses, profit and loss, credit limits, part-paying with vouchers, points and vouchers converting into each other, voucher liability, birthday points, basket analysis, forecasting, clearance). Version 3.4 adds the rest that a single shop can use now.

| Area | What was added | Where |
| --- | --- | --- |
| Stock | Store room / warehouse locations and transfers (the shop floor holds the rest), refill list | Inventory → Store Room / Transfers |
| Stock | Customer orders that reserve stock; the till warns before selling reserved stock; “Ring Up at Till” releases the reservation when the bill is saved | Inventory → Customer Orders |
| Stock | Consignment stock: nothing owed at receiving, the cost of each unit sold is owed, settlements pay it | Receive Delivery (payment “consignment”), Inventory → Consignment |
| Stock | “Missing” write-off reason; weighted-average-cost valuation next to batch cost | Write Off; Reports |
| Money | Customers who owe and what the shop owes suppliers, by age (0–30, 31–60, 61–90, over 90 days) | Expenses → Money Checks; Reports |
| Money | Supplier invoice total checked against the goods received | Receive Delivery, Money Checks |
| Money | Card / bank / LankaQR money paid in, checked against till takings, and days not yet settled | Money Checks |
| Money | Closing accounting periods: sales, voids and expenses dated in a closed period are refused; Owner only; reopening needs a reason | Money Checks |
| Money | Cash counts that differ by more than a set amount, with repeat shortages by the same person | Money Checks, owner alerts |
| Money | SSCL estimate: 2.5% on 50% of retail turnover, quarter threshold LKR 9 million; all three are settings and the report says to confirm with the accountant | Money Checks, Reports |
| Insights | Similar in-stock items shown at the till when an item shows no stock | Till |
| Insights | Price sensitivity from the shop’s own price changes; product profitability ranking; reorder for next week with the money needed by supplier; customer lifetime value; customer retention by first-purchase month | Reports |
| Insights | The owner’s question box answers in **Sinhala and English** (sales, profit, reorder and money needed, low stock, expiry, money owed, best sellers). It works offline from keywords; no online AI service is used | Dashboard question box |
| Customers | Referral bonus points (once the new customer buys); feedback with ratings and topics; receipts on WhatsApp through a link the cashier sends, only with the customer’s consent | Customers → Referral / WhatsApp, Feedback |
| Vouchers | Bulk and company vouchers with a batch reference; balance changes approved by a second person; voucher money held, kept apart from loyalty points | Loyalty → Voucher Tools |
| Reliability | Weekly automatic restore check of the newest backup (in a temporary folder, never over the live database) and a “Check Latest Backup Now” button | Network → Background Jobs & Backup Check |
| Reliability | Crash recovery: an unexpected shutdown is detected at start-up, the database is checked, and the bill being rung up is offered back | Automatic |
| Reliability | Background job monitor: the daily backup, restore check, research refresh and loyalty jobs record each run; failures appear in the owner’s alerts | Network |

The 3.4 screens are in a separate file (`gui/screens_ext.py`), the first step towards splitting the large screens file.

**Not in 3.4 (most of this was added in 3.5–3.7, see section 17).** Cloud service, several branches, a mobile app and subscriptions need the Owner’s approval and servers. Live RAMIS needs the IRD’s official specifications. Card terminals and self-checkout need the actual hardware. Storing money as whole cents, and splitting the whole screens file, are large rewrites of working code; they are planned as separate steps. Amounts are already calculated exactly and rounded to cents at every step (`money.py`).

## 17. Added in 3.5 – 3.8

### 3.5 – screens split into modules (no change in behaviour)

The 9,522-line `gui/screens.py` is now 12 smaller files in `gui/views/`: shared parts, dashboard, till, inventory, analytics, reports, customers, offers, suppliers, staff, network and cash. The largest file has about 2,150 lines. `screens.py` re-exports every name, so nothing that uses it changed. A script moved the code, and each of the 71 classes and functions was checked to be identical to the original.

### 3.6 – money in integer cents (stage 1 of 2)

Every money column (67 columns in 31 tables) now has an exact whole-cents twin, for example `invoices.net_total_cents`. Database triggers keep it exact on every write, whichever part of the program writes the row. Totals (cash-up, X and Z reports, profit and loss, reports, VAT, money checks) are added up from the cents columns, so they are exact over any number of bills. `cents.audit()` compares every amount with its twin. It runs in the upgrade rehearsal (which now stops on a mismatch) and in the check after a crash. On the shop copy it checked 331,934 amounts and found no mismatch and no fraction of a cent; total sales stayed LKR 50,203,300.79. Stage 2, removing the decimal columns, comes later, after a few weeks of clean checks in real use. The research modules are unchanged.

### 3.7 – cloud, branches, owner app, subscriptions, devices

| Part | What it does |
| --- | --- |
| SmartGrocer Cloud | A separate server program (`smartgrocer_cloud/`) that runs on any server with Docker. Caddy provides automatic HTTPS. It receives summaries only: daily sales in cents, sales per product, stock levels and alerts. No customer or staff personal data is sent. |
| Branches | The owner sees every branch, can search stock across branches and can request transfers. The sending till takes the stock out (recorded in the stock ledger) and marks it shipped; the receiving till receives it as a batch. |
| Owner app | An installable web app at `/app`. It can be added to the home screen on Android or iPhone without an app store. |
| Subscriptions | Each shop has a signed licence (Ed25519) that the till checks offline. It is renewed by bank transfer (recorded on the admin page) or by PayHere card payment, once or monthly, following PayHere’s documented Checkout and Recurring API. The till never stops selling: reminders start 14 days before the end, then 14 days of grace, then cloud features pause. |
| Card terminal | Standalone mode, with an optional rule that every card sale needs the terminal’s approval code, so card sales can be matched to bank settlements. Devices plugged into the PC are listed. Integrated mode waits for a bank’s ECR specification; no bank protocol is guessed. |
| Self-checkout | A full-screen kiosk where customers scan their own items. Items whose QR code says they have expired are refused. The bill is held and paid at the counter. Leaving the kiosk needs a staff PIN. |
| RAMIS | The IRD has not published the Web API technical specification; the notice gives only the contact address ramis.webapi@ird.gov.lk. The RAMIS adapter stays off until the specification arrives. |

Guides: `docs/HOSTING_GUIDE.md` (part B, the cloud server) and `docs/HARDWARE_AND_RAMIS.md`.

### 3.8 – research objectives evaluated automatically

Every week the till re-evaluates each thesis objective on its own live sales, using the unchanged research models. You can also run it at any time: Network → Research → Research Results, or Reports → Research results, which exports to Excel or PDF. Each objective shows one of three statuses: *result*, *collecting data* or *pending*. It also shows the result so far and what is still needed.

| Objective | Evaluated automatically | On the shop copy (Dec 2025 – Sep 2026) |
| --- | --- | --- |
| 1 – Forecasting | nRMSE of every model on the top sellers, using rolling-origin evaluation, compared with Seasonal Naive | Result: Holt-Winters chosen for 11 of 12 products; it beat Seasonal Naive on 11 of 12 (median nRMSE 0.545 against 0.699) |
| 2 – Expiry urgency | Urgency score against expiry only, on real batches (AUC and permutation test) | Collecting data: only 22 batches so far; at least 20 wasted and 20 not-wasted batches are needed |
| 3 – Basket analysis | Association rules on live baskets | Result: 18 rules |
| 4 – Promotions | Measured uplift and offer tests with control groups | Collecting data: no tests have been run yet |
| 6b – Offline field test | The saved field-test result | Pending until the test is done at the shop |

### 3.9 – research findings built into the software

The research is complete (25 months of Pack & Save sales). 3.9 makes every finding something the shop uses:

| Finding | In the software |
| --- | --- |
| Per-product model choice beats any single model (forecasting) | Each product's purchase-list forecast uses its own best model |
| Croston and SBA match SARIMA on slow, irregular sellers | They compete for products with no sales on 30% or more of days |
| Urgency score 0.5/0.3/0.2 beats expiry alone | Promotions & Expiry → **Create markdown offer** (ends on the expiry date) |
| 12 significant Apriori bundles | Bundles → **Create bundle offer** (14 days, never below cost) |
| Bundling beat discounting for slow movers; discounts raised revenue but not profit | Bundles → **Slow movers**: bundle / markdown / hold for each slow mover with stock |
| Offline-first selling | Local database and sale outbox on every till |

Network → Research → **Research Results** first shows this list with checks that the running code still matches each finding (also Reports → "Research findings built into the software").

## 18. Data for future research (added in 3.2)

The thesis results come from the Pack & Save data (25 months, November 2024 to November 2026), and the software is built from those findings. Some analyses had to use assumptions or simulated data because the shop did not record what they needed. Version 3.2 records it from now on, so each analysis can be repeated on real data later. The research algorithms themselves are unchanged.

| Thesis gap | What 3.2 records | Ready to analyse |
| --- | --- | --- |
| Objective 2: expiry and waste were simulated | Expiry date and where it came from, lot, manufacture date, write-offs with who found them | about 3 months for short-life items, 6 months for medium-life |
| Objective 2: one flat 18% margin | Real cost per batch and price history | already |
| Objective 1: zero-sales days may be stock-outs | Day-by-day stock from the stock ledger | from the 2.0 upgrade onwards |
| Objective 4: bundle uplift assumed 0–20% | Offer tests with control groups, before/during uplift | after 2–3 tests of 14 days |
| Objective 6b: field test pending | Offline queue with timings and checks | after the field test |

### Expiry dates when the shop doesn’t type them

Most shops scan a normal barcode and type only the quantity. Every batch now still gets an expiry date, and the system records where it came from (best first):

- **QR code** – a GS1 QR / DataMatrix code (or GS1 Digital Link) carries the GTIN, expiry, manufacture date and lot. Scanning it at receiving fills them in; at the till it finds the item by its normal barcode and warns if the code says it has expired. The shop is ready for when suppliers move to QR codes.
- **Typed from the pack** – as before.
- **Manufacture date + shelf life** – staff type the manufacture date; the product’s shelf life (new field, in days) gives the expiry.
- **Period** – no date on the pack: staff pick how long it keeps (3 days, 1 week, 2 weeks, 1 month, 3 or 6 months, 1 year, 18 months, 2 or 3 years).
- **Product shelf life** – nothing given, but the product has a shelf life set once in Inventory.
- **Default guess** – nothing known: a starting guess by kind of item (bread 3 days, milk 7, rice 1 year, soap 3 years…, editable in Inventory → Shelf-life Defaults), otherwise 1 year.

**Perishable items must have a real date, a manufacture date, a period or a product shelf life** – a guess is refused for them. Default guesses never trigger urgency discounts or near-expiry alerts, and research can leave them out. Batches from before 3.2 that have an expiry were typed by staff, so they count as real dates. Sales now take good stock first and expired batches last, so what stays in an expired batch is real waste.

### Waste: staff write-offs and the automatic check

Both ways are used. **Staff write-offs** (expired, damaged, spoiled, theft, other) stay the main record. The **automatic expired-stock check** lists every batch past its expiry that still has stock, with its value. So that the items are really taken off the shelf, the list appears at the first login of the day on each till, on the till dashboard, and in the owner dashboard’s alert bell. In Inventory → Expired Stock, staff remove the items and press *Removed – write off* (recorded as found by the expiry check), or *Correct date* when the pack shows a later date (common when the date was only a guess). Each batch then gets the thesis outcome label: sold out, wasted (more than 10% of what was received was written off or left at expiry), ok, or still open.

### Out-of-stock days

The stock ledger shows each item’s stock day by day, so days when it was **out all day** or **ran out** are marked: their zero sales are not low demand. A report estimates the sales lost. Forecasts for the reorder list can replace those days with the item’s usual sales before fitting (Network → Research → Forecast: out-of-stock days). It is **off by default**, so the thesis forecasts are reproduced exactly.

### Control groups for promotions

Loyalty → Offer Test picks the customers eligible for a personal offer and splits them at random within each customer segment, so both groups have the same mix. One group gets the offer, the other (the control group) gets nothing; who got what, and the random seed, are saved before the test starts. Offer Test Results compares units, spend and basket per customer, with a permutation test (for example: offer group 1.5 units each, control 1.0 → the offer added about 0.5 units per customer). For shop-wide promotions and bundles, the Promotion uplift report compares sales per day during the promotion with the days just before and the same days last year – the real-shop measurement of Objective 4’s assumed uplift, though not a controlled test.

### Repeating Objective 2 on real batches

`scripts/research/evaluate_objective2_real.py` compares Method 1 (expiry only) with Method 2 (the urgency score U = 0.5·Se + 0.3·Sv + 0.2·Sm, unchanged from `promotions.py`) on real batch outcomes. Scores are worked out as they would have been 7 days before expiry, using only sales up to that day. It reports the AUC for both and a paired permutation test, uses real dates only by default, and warns while there are fewer than 20 wasted or 20 not-wasted batches. A trial on the old shop copy ran correctly but had only 22 usable batches, so it needs months of 3.2 records first.

### Offline field test

The physical test (cutting the network during real sales) must be done at the shop, as planned with the research team: three outages of different kinds, at least 10 offline sales. Network → Research → Offline Field Test Report then measures it: sales made offline, how many reached the Main Till, wait before sync, duplicates, missing sales, and quantity and total checks, with a pass/fail result.

### Batch numbers and real shelves (3.3)

Because customers pick from the back, quantities per batch (and so batch outcomes and waste labels) are approximate until a shelf check corrects them; product totals are always exact. Shelf counts are kept in the stock ledger and the till’s mismatch flags in their own table, so a study can measure how often it happens. Sales scanned from a pack’s QR code are booked to the exact batch. For Objective 2, prefer items with regular shelf checks or QR codes, and state this limit.

### Research export and personal data

Network → Research → Research Export makes an anonymised copy of the database (names, phone numbers, addresses, PINs and the activity log removed) with CSV files and a data dictionary, without changing the live database. For the Personal Data Protection Act (No. 9 of 2022), the Customers screen can export everything held about a customer, erase a customer’s details (sales are kept without the name; refused while credit or voucher money is outstanding; Owner only), and print a short privacy notice for the counter.

## 19. Limitations and what is not included yet

| Not included | Why / what it needs |
| --- | --- |
| Live IRD RAMIS e-invoicing | IRD's official API specification and onboarding (ask ramis.webapi@ird.gov.lk); only the interface and a mock exist |
| Integrated card terminal | The bank's terminal integration (ECR) specification; today the terminal is used standalone and its approval code is recorded |
| SMS / WhatsApp / email to customers | A provider to be chosen; marketing consent is already recorded (WhatsApp receipts open WhatsApp on the PC) |
| Pole displays and serial scales driven directly | Model-specific commands; a second screen and scale-label barcodes work today |
| Bank reconciliation | Settlements are matched to sales; importing bank statements is not built |
| Money stage 2 | Exact cents columns are in use; removing the old decimal columns comes after a few weeks of clean checks |
| Head-office price changes to branches, online ordering, app-store app | Not built; the owner app is an installable web app |

**Before a new version goes to the shop:** run the tests on the Windows PC, rehearse the upgrade on a copy of today's database, and follow `UPGRADE_GUIDE.md` at closing time.
