# Spike results: can OFBiz be the reference, and what does one purchase really do?

Date: 2026-11-22. Result: **go**. OFBiz runs here and completes purchases, and its ledger entries can be captured.

## How it ran

- OFBiz commit `ed7d8095d378beb8f81285f69e8890bb8bc1fd74`, demo data, H2 database, in `gradle:9.8.2-jdk17` with a 4 GB memory limit. Docker Desktop has 5.8 GB in total.
- First build and data load: 11 min 7 s. Each scenario run: 1 min 14 s to 2 min 28 s.
- `spike/P2PSpikeTest.groovy` runs inside OFBiz's own test harness and writes `spike/spike.jsonl`. All calls run as the `system` user, so permission checks are not exercised. Each scenario is one order of 10 x GZ-1000 at $20 from DemoSupplier to Company, with a purchase shipment unless noted.
- One successful run of the six scenarios. Repeatability was tested later (see "Recorded three times"). Two earlier runs were discarded for mistakes in the test: ledger looked up by the wrong key, and a Groovy naming clash.

## What happened

| # | Scenario | Result |
|---|---|---|
| 1 | Receive 10 at $20 | Order completes by itself. A purchase invoice (10 x $20, in process) is created by itself. Receipt posts D inventory 140000 / C uninvoiced receipts 214000, $200. Marking the invoice ready posts D 214000 / C accounts payable 210000, $200. |
| 2 | Receive 4, then 6 | $80 then $120 posted at receipt. The order stays approved after the first. One invoice with two lines (4 and 6) appears only after the last receipt. |
| 3 | Receive 12 against 10 | **Accepted.** Order quantity becomes 12, order total stays $200, $240 of inventory posts, the order completes. The shipment stays "shipped" and no invoice appears. |
| 4 | Receive 10 at $25 against $20 | **Accepted.** The order's unit price becomes $25, order total stays $200, $250 of inventory posts, yet the generated invoice is $200. Marking it ready posts D 214000 $250 / C payable $200 / C price variance $50. |
| 5 | Edit the invoice from $20 to $25, then mark ready | **Accepted.** Payable is $250 for goods received at $200, and $50 goes to price variance. Nothing stopped it. |
| 6 | Receive 10 with no shipment | Order completes and the receipt posts $200, but no invoice is created. |

## What this means

- **Confirmed:** two postings (receipt and invoice-ready); over-receipt raises the ordered quantity; a receipt can rewrite the purchase price; a higher invoice isn't blocked by a three-way match on this path.
- **Cause found in source:** `applications/product/servicedef/secas.xml` line 129 runs `updateIssuanceShipmentAndPoOnReceiveInventory` after every `receiveInventoryProduct` call that has an order and a facility.
- **Design change:** in OFBiz the purchase invoice is generated from the receipt, not entered from the vendor. The rebuild's core has to reproduce that. A vendor invoice submitted by an agent belongs in the safety layer.
- **Parity must cover:** order status, item quantity and price, order total (even when stale), shipment status, invoices, and ledger entries by account and amount.

## Not explained yet

- In 4 and 5 the variance posts to account 214000, the same as uninvoiced receipts. The demo data has no default account for `PURCHASE_PRICE_VAR` for Company that I found, so this may be a fallback or configuration. Don't call it a bug until traced.
- Why 3 leaves the shipment unreceived. `updatePurchaseShipmentFromReceipt` compares shipped and received quantities, so the order in which rules run is the likely cause, but it isn't traced.
- Behavior as a normal user, with other costing methods (the demo company uses LIFO), or with several lines.

## Recorded three times

Date: 2026-11-22. `uv run python -m legacy_parity.record` ran 20 scenarios in three new containers, with the second pass in reverse order: **20 stable, 0 unstable, 0 missing**, in 29 minutes. The results are in `recordings/`. The five holdout scenarios were compared by script and sealed, and nobody has read them. The rest of this section is about the 15 open ones.

- Every ledger transaction balances. The six spike scenarios gave the same results again, this time from a clean database.
- Receiving before approval (18) is **accepted**: the order goes from created straight to completed and the receipt posts. Only the shipment is refused. Receiving zero (20) is refused.
- Setting an invoice ready a second time (19) is accepted and posts nothing.
- Over-receipt leaves no invoice whether it comes at once (06) or in two receipts (07), so setting it ready is refused in both: there is nothing to set.
- 3 x 33.333 (16) posts 100.00, although the ledger setting is 4 decimals. The order total is 100.00 too. Why isn't traced: the stored entry may have 2 decimals.
- A lower receipt cost (10) posts the variance as a debit to 214000, the mirror of 09.

**A trap, now guarded.** The first run recorded `approve_order` as refused. OFBiz's transactions time out after 60 seconds (`GeronimoTransactionFactory.java` line 43), and the first approval of a cold start took longer on a busy machine, so it was rolled back. The recorder now gives its own calls 30 minutes, and aborts if a refusal took 50 seconds or more, so a slow machine isn't recorded as a refusal.

## Not verified

Payment, tax, returns, foreign currency and multiple warehouses are out of scope and weren't run. OFBiz wasn't started as a web server; the test harness was enough.
