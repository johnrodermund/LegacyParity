# Spike results: can OFBiz be the reference, and what does one purchase really do?

Date: 2026-11-22. Result: **go**. OFBiz runs here and completes purchases, and its ledger entries can be captured.

## How it ran

- OFBiz commit `ed7d8095d378beb8f81285f69e8890bb8bc1fd74`, demo data, H2 database, in `gradle:9.8.2-jdk17` with a 4 GB memory limit. Docker Desktop has 5.8 GB in total.
- First build and data load: 11 min 7 s. Each scenario run: 1 min 14 s to 2 min 28 s.
- A throwaway Groovy test ran inside OFBiz's own test harness and wrote JSON lines. It was deleted on 2026-11-22, with the owner's approval, once `recorder/` had reproduced its six scenarios. All calls run as the `system` user, so permission checks are not exercised. Each scenario is one order of 10 x GZ-1000 at $20 from DemoSupplier to Company, with a purchase shipment unless noted.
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

## Explained

Both were open after the spike. Line numbers are for the pinned commit.

**Why the price variance posts to 214000: the code overrides it.** It isn't configuration or a missing default.

- `createAcctgTransForPurchaseInvoice` adds an entry of type `PURCHASE_PRICE_VAR` with the invoice's product (`applications/accounting/minilang/ledger/GeneralLedgerServices.xml`, lines 2026 to 2041).
- `getGlAccountFromAccountType` treats every debit on a `PURCHASE_INVOICE` transaction as an invoice item (lines 466 to 487). It looks for an invoice item type called `PURCHASE_PRICE_VAR`, finds none, and because there is a product it replaces the account type with `UNINVOICED_SHIP_RCPT` (line 503), which is 214000 for Company. It returns there, so the account mapped to `PURCHASE_PRICE_VAR` is never read (line 527).
- The same applies when the variance is negative. The entry is still marked debit when the account is looked up (line 266), and becomes a credit afterwards (line 298).
- **Experiment:** scenario 12 in a scratch container, with `PURCHASE_PRICE_VAR` mapped to 515000 for Company. The variance still posted to 214000. As a control, the lookup returned 515000 for the same type with no invoice, and 214000 with an invoice, a product and a debit.
- A product, product category or supplier account mapping is checked earlier, and wasn't tested.

**Why an over-receipt leaves the shipment shipped: the check runs before the shipment is raised, and never again.**

- Creating the receipt runs `updatePurchaseShipmentFromReceipt` (`applications/product/servicedef/secas_shipment.xml`, lines 164 to 167). It marks the shipment received only if shipped and received quantities are equal (`ShipmentServices.java`, line 772). At that moment they are 10 and 12.
- When the whole receive call commits, `updateIssuanceShipmentAndPoOnReceiveInventory` raises the shipment item to 12 (`applications/product/servicedef/secas.xml`, lines 129 to 133, and `ShipmentReceiptServices.groovy`, line 351). Now they match, but nothing checks again.
- The container log of scenario 06 shows that order, 4.6 seconds apart. The recording has accepted quantity 12, shipment item quantity 12 and status `PURCH_SHIP_SHIPPED`.
- The purchase invoice is created when a shipment becomes received (`secas_shipment.xml`, lines 54 to 60), so there is none. In 07 the second receipt fails the same check, 10 against 12.

## Not tested

- Behavior as a normal user, or with other costing methods (the demo company uses LIFO).

## Recorded three times

Date: 2026-11-22. `uv run python -m legacy_parity.record` ran 20 scenarios in three new containers, with the second pass in reverse order: **20 stable, 0 unstable, 0 missing**, in 29 minutes. The results are in `recordings/`. The five holdout scenarios were compared by script and sealed, and nobody has read them. The rest of this section is about the 15 open ones.

- Every ledger transaction balances. The six spike scenarios gave the same results again, this time from a clean database.
- Receiving before approval (18) is **accepted**: the order goes from created straight to completed and the receipt posts. Only the shipment is refused. Receiving zero (20) is refused.
- Setting an invoice ready a second time (19) is accepted and posts nothing.
- Over-receipt leaves no invoice whether it comes at once (06) or in two receipts (07), so setting it ready is refused in both: there is nothing to set.
- 3 x 33.333 (16) posts 100.00, although the ledger setting is 4 decimals. The order total is 100.00 too. The stored entry has 2 decimals: `AcctgTransEntry.amount` is a `currency-amount`, `NUMERIC(18,2)` on H2 (`accounting-entitymodel.xml` line 1886, `fieldtypeh2.xml` line 33).
- A lower receipt cost (10) posts the variance as a debit to 214000, the mirror of 09.

**Traps, now guarded.** The first run recorded `approve_order` as refused. OFBiz's transactions time out after 60 seconds (`GeronimoTransactionFactory.java` line 43), and the first approval of a cold start took longer on a busy machine, so it was rolled back. The recorder now gives its own calls 30 minutes, and stops in two cases:

- A refusal that took 50 seconds or more, so a slow machine isn't recorded as a refusal.
- A service that throws. OFBiz returns its business refusals as errors and rethrows the rest (`framework/service/src/main/java/org/apache/ofbiz/service/engine/GroovyEngine.java`, lines 122 to 136), so an exception is technical.

After that second rule was added, all 20 scenarios were recorded again, three passes: 20 stable, nothing thrown, and every result file byte-identical to the first recording, holdout included (compared by hash). A run in between was stopped in its third pass because the laptop had gone to sleep, and wrote nothing.

`recordings/inputs.json` holds a hash of each scenario's inputs, and a test fails if a scenario file changes without a new recording. `recordings/reference.json` also holds the invoice item account mapping, since OFBiz clears that type on the ledger entry: the debit to 214000 at invoice comes from `PINV_FPROD_ITEM`.

## Not verified

Payment, tax, returns, foreign currency and multiple warehouses are out of scope and weren't run. OFBiz wasn't started as a web server; the test harness was enough.
