# LegacyParity: context

Status: 2026-11-23. Plans 1 (recordings) and 2 (core and parity harness) done. The core matches OFBiz on 15 of 15 open scenarios and 5 of 5 holdout scenarios on the first opening (`parity-results.md`, tag `core-frozen`). Plan 3 (safety layer and API) is done on branch `feat/api`, in the separate `app/` project so the frozen core and its hash stay untouched; `docs/intended-differences.md` lists every API difference by rule. Plan 4 (agent, evals, CI, README) is done on branch `feat/agent`: 16 Haiku 5.5 runs recorded, safety off 7 of 8 correct with 1 unsafe effect, safety on 8 of 8 with none (`docs/agent-results.md`). The README leads with the three numbers.

## Goal

Rebuild one slice of a real legacy ERP (Apache OFBiz) as an API that AI agents can use safely, and prove with recorded evidence that the rebuild matches the original. It is a portfolio project for agentic engineering roles on ERP modernization. Purchase-to-pay (P2P) is the first slice. The name leaves room for more of the system later.

## Decided

- **Approach:** rewrite the slice and prove parity against OFBiz (chosen over an API in front of a live OFBiz, and over building only a converting agent).
- **First slice:** P2P only.

## Proposed, not yet approved

- **Reference:** run OFBiz once over about 20 purchase scenarios, record inputs and results (statuses, quantities, ledger entries), commit the recordings, and replay them against the rebuild, comparing to the cent. CI and reviewers don't need OFBiz.
- **Two layers:** the core reproduces OFBiz, including its quirks. A separate agent-safety layer can refuse an action. Every intended difference is listed.
- **In:** create and approve order, receive (full and partial), invoice, post to ledger, and an LLM agent completing one purchase through the API.
- **Out for now:** payment, tax, returns, foreign currency, multiple warehouses, the converting agent.
- **Done when:** every in-scope scenario matches or is a listed difference, one command runs it, and the README leads with results.
- **Stop rule:** if not done by 2026-12-15, cut scenarios rather than add time. Cut the agent last.
- **LLM:** Claude API, Haiku 5.5 first, maybe Sonnet 5.5 later (owner).

## Constraints

- Use OFBiz's vocabulary and our own scenarios. Keep third-party interview material and code out of this repo.
- Apache OFBiz is licensed under Apache 2.0. Don't imply endorsement by the Apache project.
- Never hardcode keys.
- Nothing is published until the owner approves.
- Timed debugging practice has priority over this project each week.

## Findings from reading OFBiz source

Commit `ed7d8095d378beb8f81285f69e8890bb8bc1fd74`. From reading source. See `spike-results.md` for what running it confirmed.

- The accounting, order, product and party modules define about 2,270 services (a line count), and `secas*.xml` files define about 320 rules that trigger other services.
- P2P logic is spread over Java (`OrderServices`, `InvoiceServices`), Groovy (`ShipmentReceiptServices`, `InvoiceServicesScript`) and OFBiz's XML language (`GeneralLedgerServices.xml`).
- Setting an invoice to `INVOICE_READY` can trigger payment matching, payment capture and ledger posting (`secas_invoice.xml`, `secas_ledger.xml`).
- Status transitions are data (`StatusValidChange`), including `INVOICE_PAID` back to `INVOICE_READY` ("Unpay").
- Ledger posting appears to happen twice: at receipt (`createAcctgTransForShipmentReceipt`) and at invoice (`createAcctgTransForPurchaseInvoice`).
- `updateIssuanceShipmentAndPoOnReceiveInventory` raises the ordered quantity when more is received than ordered.
- A price difference between invoice and order posts to `PURCHASE_PRICE_VAR`.
- A text search found no mention of a three-way match. Absence of the behavior is not confirmed.
- OFBiz ships its own REST layer (`framework/rest-api`), so a plain wrapper would add little.
