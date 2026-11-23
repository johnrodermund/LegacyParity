# Intended differences from OFBiz

The core reproduces OFBiz, quirks included, and `docs/parity-results.md` shows it matches the recordings. The API puts a safety layer in front of the core. Every way the API behaves differently from OFBiz is listed here, by rule id. A test fails if a rule has no section.

With `PARITY_SAFETY=off`, set only when the server starts, no rule runs and the API behaves like the OFBiz user in the recordings.

## S1 over-receipt

- **OFBiz:** receiving more than was ordered is accepted. The ordered quantity is raised to the received quantity, the order total isn't updated, and the shipment is left unreceived, so no invoice is made (scenarios 06 to 08).
- **API:** the receipt is refused with `OVER_RECEIPT`, with the quantity still receivable. Nothing is stored.
- **Safety off:** as OFBiz.

## S2 price change

- **OFBiz:** a receipt at a cost other than the order price rewrites the order line's price to that cost, and the difference is posted to `PURCHASE_PRICE_VAR` on 214000 when the invoice is marked ready (scenarios 09 to 11). An invoice item's amount can be edited freely while the invoice is in process (scenarios 12 and 13).
- **API:** either change is held for a person with `PRICE_CHANGE_NEEDS_APPROVAL`. Nothing happens until an approver releases the hold, which then runs the action as OFBiz would, or rejects it.
- **Safety off:** as OFBiz.

## S5 approval limit

- **OFBiz:** any order can be approved by the user in the recordings, whatever its total.
- **API:** approving an order whose total is at or above the limit (`PARITY_APPROVAL_LIMIT`, default 5000) is held with `APPROVAL_LIMIT` until an approver releases it.
- **Safety off:** as OFBiz.
