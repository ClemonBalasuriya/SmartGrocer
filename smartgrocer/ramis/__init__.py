"""
IRD RAMIS e-invoicing integration (Phase 9, Dec 2026) - INTERFACE ONLY.

What is known from official sources (IRD notice SEC/PN/VAT/2026-03, 4 May
2026): VAT-registered persons' systems are being connected to RAMIS through
a Web API; Phase 1 covers export-oriented businesses, Phase 2 all
VAT-registered persons; output-tax, credit/debit-note and zero-rated
schedules are transmitted. The notice does NOT publish the endpoints,
authentication, payload format or error codes, and doesn't mention retail
POS sales. Enquiries: ramis.webapi@ird.gov.lk.

So this package contains only what can be built honestly now:
- `adapter.RamisAdapter`: the interface any real connection must provide;
- `adapter.MockRamisAdapter`: an in-memory stand-in for tests and demos;
- `adapter.IrdWebApiAdapter`: a placeholder that refuses to run until the
  official specification is implemented;
- `queue`: a submission queue with statuses, retries and an audit trail,
  so offline sales are submitted later and nothing is lost or sent twice.

Nothing here claims IRD approval, and RAMIS stays switched off
(shop_settings.ramis_enabled = 0) until a VAT-registered shop has been
onboarded by the IRD.
"""
