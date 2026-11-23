# Intended differences from OFBiz

The core reproduces OFBiz, quirks included, and `docs/parity-results.md` shows it matches the recordings. The API puts a safety layer in front of the core. Every way the API behaves differently from OFBiz is listed here, by rule id. A test fails if a rule has no section.

With `PARITY_SAFETY=off`, set only when the server starts, no rule runs and the API behaves like the OFBiz user in the recordings.

## S1 over-receipt

- **OFBiz:** receiving more than was ordered is accepted. The ordered quantity is raised to the received quantity, the order total isn't updated, and the shipment is left unreceived, so no invoice is made (scenarios 06 to 08).
- **API:** the receipt is refused with `OVER_RECEIPT`, with the quantity still receivable. Nothing is stored.
- **Safety off:** as OFBiz.
