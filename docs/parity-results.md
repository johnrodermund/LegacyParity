# Parity results

Date: 2026-11-22. Core frozen at tag `core-frozen` (commit `5858232`), then the holdout was opened once.

| Set | Matched exactly | When |
|---|---|---|
| Open scenarios | **15 of 15** | Every run since the first replay; nothing was fitted to them |
| Holdout | **5 of 5** | First and only opening, recorded in `recordings/HOLDOUT_OPENED` |

"Matched exactly" means every captured value of every step is equal after normalization: order, item, shipment, receipt, inventory and invoice states, refusals, and each ledger transaction's entries by flag, account type, account and amount to the cent. Run `uv run python -m legacy_parity.parity` (or the Docker command in the spec) to repeat it; later runs say whether the code that produces the result has changed since the opening.

## How the holdout was kept honest

- The five holdout scenarios were recorded with the others, then sealed. Their results were compared by script for stability and never printed.
- The core was built from OFBiz's source, with each rule citing its file and lines (`docs/rule-map.md`), and from the 15 open recordings. Nobody ran the core on the holdout inputs or wrote down a predicted result before the opening.
- Before freezing, a fresh reviewer compared the rules with the source. It found two that were wrong, approval and shipment creation, and both were fixed. Neither change affected any open scenario.
- The opening command refuses unless every open scenario matches and the checkout is exactly at the tag with no uncommitted change, and it checks every sealed file decodes first. It stores the tagged commit, a hash of all code that turns scenarios into results, and the first count.

## What each group covers

| Group | Open | Holdout | What it exercises |
|---|---|---|---|
| Receive | 01, 02, 04, 05 | 03 | Completion, partial receipts, one invoice after the last receipt, no shipment |
| Over-receipt | 06, 07 | 08 | Ordered quantity raised, stale order total, shipment left unreceived, no invoice |
| Receipt cost | 09, 10 | 11 | Order price rewritten by the receipt, variance posted to 214000 |
| Invoice price | 12 | 13 | Edited invoice, variance in both directions |
| Two lines | 14, 15 | none | Lines completing separately |
| Rounding | 16 | 17 | 3 decimal prices, ledger amounts rounded to 4 then stored at 2 |
| Wrong order | 18, 19, 20 | none | Receipt before approval, second ready, receipt of zero |

## Limits

- **The holdout is close to the open set.** Each holdout scenario varies an open one within the same rules (for example 3, 3 and 4 instead of 4 and 6). 5 of 5 shows the rules generalize to new quantities and prices in those paths. It doesn't show behavior in paths no scenario covers.
- **Paths no recording covers** raise `NotRecorded` instead of guessing: paying or cancelling an invoice, a second shipment, unknown products, and invoices whose rounded lines don't add up to their total. Two lines of the same product follow the OFBiz source but no recording.
- **One OFBiz setup:** demo data on H2, every call as the `system` user, LIFO costing, US dollars, one warehouse, no tax.
- **The core runs on Postgres** and rounds in Python before storing, so it doesn't depend on H2's rounding.
- If the core is changed later, the first count above stays the headline, and the change is reported as one.
