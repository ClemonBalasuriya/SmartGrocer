# How every dashboard figure is calculated

All figures come from `smartgrocer/dashboard/kpis.py`. A date range "A to B" includes
every sale from the start of day A to the end of day B. Voided sales are never counted.
Amounts are Sri Lankan rupees, rounded to cents (half-up) with decimal arithmetic.

| Figure | Calculation | Data |
|---|---|---|
| Net sales | Sum of `net_total` of sales in the range − refunds paid in the range | invoices, returns |
| Refunds | Sum of `refund_amount` of returns in the range (the price the customer actually paid) | returns |
| Sales (count) | Number of sales in the range | invoices |
| Average basket | Sum of `net_total` ÷ number of sales | invoices |
| Cost of goods sold (COGS) | Σ quantity sold × cost of the stock batch it came from (product cost if sold without a batch) − cost of items returned | invoice_items, stock_batches, returns |
| Gross profit | Net sales − COGS | derived |
| Margin % | Gross profit ÷ net sales × 100 | derived |
| Previous period | The same number of days immediately before the range | derived |
| Daily sales / profit (chart) | Per day: Σ line totals and Σ (line total − quantity × batch cost); refunds not deducted per day | invoice_items |
| Payment methods | Σ amounts in invoice_payments by method; older sales with no payment rows use their payment type and total | invoice_payments, invoices |
| Stock value | Σ quantity remaining × batch cost price | stock_batches |
| Low stock | Active products whose quantity on hand is below their reorder level | products, stock_batches |
| Expiring | Batches with stock left whose expiry date is within N days; value at batch cost | stock_batches |
| Dead stock | Active products with stock on hand but no sale in the last 60 days; value at cost | stock_batches, invoices |
| Waste value / waste rate | Σ `value_lost` (at cost) in the range; ÷ COGS × 100 | waste_events |
| 80% of profit | Fewest products whose gross profit adds up to 80% of the total (profitable products only) | invoice_items |
| Customer credit / age | Each customer's `credit_balance`; age = days since their oldest credit sale (0–30, 31–60, over 60) | customers, invoices |
| Supplier balances | Each supplier's `payable_balance` | suppliers |
| Cheques to cover | Supplier cheques with status "pending" | supplier_payments |
| Expenses | Σ non-cancelled expenses whose expense date is in the range | expenses |
| Net operating result | Gross profit − expenses − waste | derived |
| Cash expected in drawer | Opening float + cash taken + cash credit settlements − cash refunds − expenses paid from the drawer, since the day was opened | cash_drawer.expected_cash |
| Drawer over/short | Counted cash − expected cash at day close | cash_sessions |
| Cashier performance | Per staff member in the range: sales count and total, discounts given, sales voided, drawer over/short | invoices, cash_sessions |
| Stock checks | Number of batches whose stock ledger total differs from their quantity (0 = fully explained) | stock_movements |

Insights (forecasts, purchase list, bundles, expiry discounts, slow movers) come from the
research modules unchanged (`forecasting.py`, `association.py`, `promotions.py`,
`clearance.py`, `rag_insights.py`), computed in the background and shown with the time
they were computed. The urgency score's margin part uses a placeholder until real cost
data exists, as documented in the thesis.
