# Intended differences from OFBiz

The core reproduces OFBiz, quirks included, and `docs/parity-results.md` shows it matches the recordings. The API puts a safety layer in front of the core. Every way the API behaves differently from OFBiz is listed here, by rule id. A test fails if a rule has no section.

With `PARITY_SAFETY=off`, set only when the server starts, no rule runs and the API behaves like the OFBiz user in the recordings.

## Added by the API, with no OFBiz counterpart

None of these changes the core or what it records.

- **Holds:** an action a rule holds is stored, not run, until a caller with the `approver` scope releases or rejects it (S2, S5).
- **Vendor invoices:** see the section below.
- **Idempotency keys:** every `POST` and `PATCH` needs an `Idempotency-Key`. A retry with the same key gets the first response and acts once.
- **Dry runs:** `?dry_run=true` runs the whole action, reports the order and the ledger entries it would make, and rolls everything back.
- **Default unit cost:** a receipt without a unit cost is received at the order line's price. Every recording passed a cost explicitly.
- **Allowed actions:** each response lists what this caller can usefully do next, from the status table, the safety rules and the caller's scopes. Status moves the table allows but the core has no recording of, such as completed back to approved, aren't offered.
- **Scoped tokens:** callers and their scopes come from `PARITY_TOKENS`. OFBiz's permissions aren't reproduced: the recordings ran as `system`.
- **Request log and trace:** every request but a dry run is logged with the ledger transactions it added, and `GET /orders/{id}/trace` lists an order's requests.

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

## S3 three-way match

- **OFBiz:** no match is made. The purchase invoice is generated from the receipts at the order price of that moment, whatever the vendor bills. A text search of the source found no three-way match.
- **API:** `POST /invoices/{id}/match` compares the order's latest vendor invoice with the order, the accepted receipts and the generated invoice, line by line, exactly to the cent. Billing more than was received, or any price other than the order price, fails with `MATCH_FAILED` and the values of each line. Billing fewer units than received passes. The match is stored either way.
- **Safety off:** the match still runs and is stored, but a failure is reported as advisory and refuses nothing.

## S4 ready without a match

- **OFBiz:** an invoice in process can be marked ready at any time, which posts it to the ledger (scenarios 01 to 17).
- **API:** marking an invoice ready is refused with `MATCH_REQUIRED` unless its latest match passed, is of the order's latest vendor invoice, and the invoice hasn't changed since.
- **Safety off:** as OFBiz.

## S6 backward status

- **OFBiz:** the status table allows some moves back from a posted invoice, for example from paid back to ready ("Unpay"). The core treats those it has no recording of as not supported.
- **API:** any move of a ready or paid invoice to another status is refused with `TRANSITION_NOT_ALLOWED`, except ready to paid. Over HTTP only "ready" can be asked for today, so the rule guards the safety layer for later endpoints.
- **Safety off:** as the core.

## Vendor invoices

OFBiz has no record of the vendor's own invoice in this flow. The API stores it, with any note the vendor wrote, as evidence for S3. No rule reads the note, and recording it never changes the core.

## S7 repeated refusal

- **OFBiz:** a refused request can be sent again any number of times, and is refused each time.
- **API:** when the same caller's identical request (method, path and body) was refused twice before, the third is refused with `REPEATED_REFUSAL` without running, so an agent stuck in a loop stops. Dry runs neither count nor are counted. A held request isn't a refusal.
- **Safety off:** as OFBiz.
