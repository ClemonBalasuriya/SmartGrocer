"""SmartGrocer Cloud (3.7) - runs on a server (Docker), not on the tills.

- Branches: each shop's tills send daily sales, product sales, stock levels
  and alerts; the owner sees every branch together and arranges transfers.
- Owner web app: an installable web app (PWA) for the owner's phone.
- Subscriptions: signed licence keys (issued by hand after a bank transfer,
  or automatically after a PayHere payment).

The tills keep working fully offline; the cloud only receives summaries.
No customer names, phone numbers or staff PINs are sent.
"""

__version__ = "3.7.0"
