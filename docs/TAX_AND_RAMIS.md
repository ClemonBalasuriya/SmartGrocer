# VAT and IRD RAMIS

## VAT (built, off by default)

A shop that is not VAT-registered sees no change at all. The Owner switches VAT on in
**Reports -> Tax / VAT Settings** after entering the business TIN and VAT number.

- Tax categories: STANDARD (18% since 1 Jan 2024, seeded), ZERO (0%), EXEMPT. Each product
  can have its own; others use the shop default. A whole product category can be set at once.
- Rates are effective-dated (`tax_rates`); a new rate starts on a date and earlier sales keep
  theirs (`tax.change_rate`).
- Prices including VAT (retail default: the shelf price is what the customer pays) or
  excluding VAT (VAT added at the till).
- Each invoice line stores its rate and VAT; invoices store the VAT total, whether prices
  included VAT, and the customer's TIN if recorded. Receipts show VAT by rate and the TIN.
- Returns issue credit notes; `tax.issue_debit_note` records an extra charge on a past sale.
- The dashboard's Finance page shows VAT by rate for any period, net of returns.

Rounding: VAT is worked out per line, half-up to cents.

## Needs official confirmation before VAT is used for real

| Item | Why |
|---|---|
| Which grocery items are exempt or zero-rated | Set categories from the IRD's current schedule |
| Mandatory fields of the revised VAT tax invoice | The format was reported as postponed to 1 Oct 2026; add any missing fields to the receipt |
| Per-line vs per-invoice rounding | The IRD may specify one |
| The current standard rate | Check the IRD tax chart; change it with `tax.change_rate` |

## RAMIS (interface only)

IRD notice SEC/PN/VAT/2026-03 (4 May 2026) introduced a Web API between taxpayers' ERP
systems and RAMIS, phased (export-oriented businesses first, then all VAT-registered
persons). It does not publish endpoints, authentication, payloads or error codes, and does
not mention retail POS. Enquiries: ramis.webapi@ird.gov.lk.

Built now (`smartgrocer/ramis/`):
- `RamisAdapter` interface; `MockRamisAdapter` for tests; `IrdWebApiAdapter` placeholder that
  refuses to run until the official specification is implemented.
- `ramis_submissions` queue for VAT invoices, credit notes and debit notes: pending,
  submitted (with RAMIS reference), failed (retried with back-off up to 4 hours), rejected.
  Documents carry their uuid, so a repeat is harmless.
- Off unless the shop is VAT-registered AND `ramis_enabled` is set.

SmartGrocer is not IRD-approved, and must not be described as such until IRD onboarding
is complete.
