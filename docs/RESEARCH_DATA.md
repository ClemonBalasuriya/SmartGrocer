# Data for future research (SmartGrocer 3.2)

The thesis results come from the Pack & Save data (25 months, Nov 2024 to Nov 2026). The software is
built from those findings. Some analyses had to use assumptions or simulated data because the shop
did not record what they needed. Version 3.2 records it from now on, so the analyses can be repeated
on real data later.

| Thesis gap | What 3.2 records | Where | When it is useful |
|-----------|------------------|-------|-------------------|
| Obj. 2: expiry and waste simulated | Expiry + where it came from, lot, manufacture date, write-offs with who found them | `stock_batches.expiry_source`, `waste_events.found_by` | ~3 months for short-life items, ~6 months for medium-life |
| Obj. 2: flat 18% margin | Real cost per batch and price history | `stock_batches.cost_price`, `price_history` | already |
| Obj. 1: zero-sales days could be stock-outs | Daily stock from the ledger | `stock_movements`, `intelligence/availability.py` | from the 2.0 upgrade onwards |
| Obj. 4: bundle uplift assumed 0-20% | Offer tests with control groups; before/during uplift | `offer_experiments`, `offer_assignments`, `promotion_usage` | after 2-3 tests of 14 days |
| Obj. 6b: field test pending | Offline outbox with timings | Cashier Till `offline_mirror.db` | after the field test |

## Expiry sources

`qr`, `entered`, `mfg+shelf_life` = real dates (batches from before 3.2 have no source; they were
typed by staff and also count as real). `period`, `product_shelf_life`, `default` = estimates. Use
real dates only for Objective 2, or report the two groups separately. Default guesses are never used
for discounts.

## Batch-level numbers and real shelves (3.3)

Sales are booked against the first-expiring batch, but customers often take newer packs from the back.
Until a shelf check corrects it, per-batch quantities (and so batch outcomes and waste labels) are
approximate; product totals are exact. Shelf counts are in the ledger (reason `count`, ref starting
`shelf check`) and till mismatches in `shelf_signals`, so analysis can measure how often it happens.
Sales scanned from a pack's QR code with a lot number are booked to the exact batch. For Objective 2,
prefer products with regular shelf checks or QR codes, and report this limit.

## How to get the data

Network → Research → **Research Export (anonymised)** writes a copy with names, phone numbers,
addresses, PINs and the activity log removed, plus CSV files and a data dictionary (`README.txt`).
Make it on the Main Till, to a folder outside OneDrive.

## Repeating Objective 2 on real batches

```
python scripts/research/evaluate_objective2_real.py path/to/research_export/smartgrocer_research.db
```

Method 1 = expiry only (Se); Method 2 = urgency score U = 0.5·Se + 0.3·Sv + 0.2·Sm, exactly as in
`promotions.py`. Scores are worked out as they would have been 7 days before expiry, using sales up to
that day. Outcome: wasted = more than 10% of the received quantity written off or left at expiry. The
script reports AUC for both and a paired permutation test, and warns while there are fewer than 20
wasted or 20 not-wasted batches.

## Measuring promotion uplift

- **Customer offers**: Loyalty → Offer Test (control group). Customers are split at random within each
  segment; the seed is stored. After the test: Offer Test Results (offer vs control, p-value).
- **Shop-wide promotions and bundles**: Reports → Promotion uplift compares units per day during the
  promotion with the same number of days before it, and the same days last year. This is not a
  controlled test (festivals, weather and stock-outs also move sales), so report it as indicative.

## Limits to state in any write-up

Data is from one shop. Expiry dates depend on staff entering them until most suppliers use QR codes.
Write-offs depend on staff using the screens. Experiments need enough named customers (5 or more per
group, ideally 30). Masking out-of-stock days is off by default; turn it on only for the shop's
reorder list, not when reproducing the thesis.
