# Offline field test protocol (Objective 6b)

The offline-first Cashier Till is already tested automatically (`tests/test_offline_sync*`). This
protocol is the **real-shop** test the thesis needs: a Cashier Till loses its network during
trading, keeps selling, and reconciles when the network comes back. The software measures the
result (Network → Research → Offline Field Test Report); the physical steps must be done at the shop.

## Before the test

1. Main Till and Cashier Till both on SmartGrocer 3.2, same network. Note both version numbers.
2. Back up the Main Till's database (Reports → Backup Database). Never test a restore on the live
   database.
3. Agree a quiet trading period (for example a weekday afternoon) and tell the cashier what will
   happen. The owner or the researcher stays at the counter.
4. Write down the start time. On the Cashier Till, check Network shows "Connected" and "0 queued".

## Test runs

Do at least **three** outages, each a different way, with **at least 10 real sales in total**
(30 or more is better for the thesis):

| Run | How the network is cut | Length | Sales during the outage |
|----|------------------------|--------|--------------------------|
| A | Unplug the Cashier Till's network cable / turn off its Wi-Fi | 10 minutes | 3 or more |
| B | Turn off the router / switch | 20 minutes | 5 or more, including one credit or loyalty sale |
| C | Close SmartGrocer on the Main Till | 5 minutes | 2 or more, then restart the Main Till |

During each outage, the cashier keeps selling as normal. Record on paper: time cut, time restored,
the receipt numbers printed, and anything that looked wrong.

Optional stress check (run B): sell the same item on the Main Till and the Cashier Till during the
outage, so stock is reduced from both sides.

## After the network returns

1. The Cashier Till reconnects by itself within about a minute (or press Sync Now). Wait until it
   shows "0 queued".
2. On the Cashier Till: Network → Research → **Offline Field Test Report**, enter the test start
   date, save the JSON file. (On the Main Till, choose the Cashier Till's `offline_mirror.db` copied
   over on a USB stick.)
3. Check by hand: count the paper receipts against "Sales made while offline"; open two of the
   synced invoices on the Main Till and compare items and totals with the paper receipts; check the
   stock of the stress-check item.

## Pass criteria

- every sale made offline reached the Main Till (`waiting = 0`, `review = 0`);
- `duplicates = 0`, `missing = 0`, `quantity mismatches = 0`;
- stock on the Main Till equals opening stock minus all sales from both tills;
- `total mismatches` are explained (a price or offer changed on the Main Till during the outage).

Report for the thesis: number of outages and their length, sales made offline, median and maximum
wait before sync, the checks above, and any problem and how it was fixed.

## Honest limits

Changes other than sales (new customers, stock receiving, settings) are refused on a Cashier Till
while it is offline, by design. Two tills in one shop on a local network is the tested setup; more
tills or branches over the internet have not been tested.
