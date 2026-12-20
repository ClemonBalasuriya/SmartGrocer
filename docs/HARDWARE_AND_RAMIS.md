# Hardware that is plugged in, and RAMIS (3.7)

## What works when you plug it in

| Device | Plug in and use? | Notes |
|---|---|---|
| USB barcode / QR / DataMatrix scanner | **Yes** | It types like a keyboard. GS1 QR codes fill in the expiry and lot (3.2). |
| Thermal receipt printer, cash drawer | **Yes**, after choosing the printer once | Network → Printer settings. The drawer opens through the printer. |
| Customer display (second screen) | **Yes** | Network → Customer display. |
| Weighing-scale labels (price-embedded barcodes) | **Yes** | Network → Scale settings. |
| Label printer | **Yes** (prints PDF labels) | Inventory → Labels. |
| **Bank card terminal** | **Partly** | See below. |
| **Self-checkout kiosk** | **Yes, pay at the counter** | See below. |

### Card terminals

A bank card terminal only understands its **bank's own protocol** (called "ECR integration"). If you plug
it into the PC, Windows sees a device and **Network → Card Terminal** lists it. But SmartGrocer can only
send it the amount once the bank provides that protocol and approves the integration. SmartGrocer does
not guess a bank's protocol.

Until then, use the terminal **standalone**:

1. The cashier types the amount on the terminal.
2. The customer pays.
3. The cashier enters the slip's **approval code** in the till (optionally followed by `/` and the last 4 card digits).

Turn on "require approval code" so every card sale can be matched to the bank's settlement
(Expenses → Money Checks → Settlements).

**To integrate a terminal:** ask your bank (for example Commercial Bank, Sampath, HNB or BOC) for the ECR
integration specification and a test terminal. A driver is a small class registered in
`card_terminal.DRIVERS`.

### Self-checkout

**Network → Start Self-Checkout** opens a full-screen kiosk.

1. Customers scan their own items. Items whose QR code says they have expired are refused.
2. They press **Finish – pay at the counter** and get a bill number.
3. The cashier opens that bill (Resume Held) and takes cash, card or LankaQR.
4. Leaving the kiosk needs a staff PIN.

Two things the kiosk can't do yet:
- **Payment at the kiosk itself:** needs an integrated card terminal or a LankaQR provider API.
- **A weight-check bagging area:** needs a scale integration.

## RAMIS (IRD e-invoicing)

**Status (December 2026):** the IRD's public notice on the Web API (SEC/PN/VAT/2026-03) describes the
system only in general terms. It publishes no endpoints, fields or authentication, and it says the API is
being rolled out in phases. The technical specification goes to approved taxpayers and their software
providers. The contact address in the notice is **ramis.webapi@ird.gov.lk**.

**What SmartGrocer already does:**
- VAT invoice fields.
- A RAMIS submission queue that stores each invoice ready to send (`smartgrocer/ramis/`).
- The adapter is switched off until the real specification is in hand.

**Next step:** the VAT-registered business (or Balasuriya Group as the software provider, on its behalf)
writes to ramis.webapi@ird.gov.lk. Ask for:
1. Web API onboarding.
2. The technical specification and sandbox access.
3. Confirmation of what applies to retail POS systems.

When the specification arrives, the adapter is written against it and tested in the IRD sandbox. Do not
claim IRD approval before the IRD confirms it.
