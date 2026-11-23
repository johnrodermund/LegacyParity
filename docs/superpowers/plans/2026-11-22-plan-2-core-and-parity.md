# Plan 2: Core and Parity Harness Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Rebuild the recorded purchase-to-pay behavior on Postgres, match the 15 open scenarios exactly, freeze the core, then open the five holdout scenarios and report the result as it stands.

**Architecture:** `core` holds tables, services and an ordered list of rules, each citing the OFBiz file and lines it reproduces. `parity` replays `scenarios/*.yaml` straight into the core, emits events in the recorder's shape, and compares them through the same `normalize` as the recordings. The core gets OFBiz's settings from `recordings/reference.json` and never sees a recorded result.

**Tech Stack:** Python 3.13, SQLAlchemy 2, psycopg 3, Postgres 16, pytest, uv, Docker Compose.

**Spec:** `docs/superpowers/specs/2026-11-22-p2p-parity-design.md` (section 3, and the parity parts of 2 and 8). Evidence: `docs/spike-results.md`, `recordings/`.

**Not in this plan:** safety layer, holds, API, tokens, idempotency (plan 3); agent, evals, GitHub Actions, README (plan 4).

## Global Constraints

- Quirks are reproduced in the core, never fixed. Holdout ids `03`, `08`, `11`, `13`, `17`: nobody reads their results, or writes down a predicted result, before Task 8.
- Build from the rules below and the OFBiz source, not by fitting recorded numbers. A mismatch is fixed by finding the rule, with file and line.
- The core never imports the safety layer, `parity`, `recordings` or `scenarios`. A test enforces it.
- Money and quantities are `Decimal`. Every stored value is rounded HALF_UP in Python to its column's scale, so the database never rounds.
- Two refusals: `Refused` is what OFBiz refuses. `NotRecorded` means OFBiz's answer isn't known from the source or the recordings, so the core won't guess. Parity never counts `NotRecorded` as a match.
- Every action is one transaction. If any rule raises, nothing is saved.
- `DATABASE_URL`, default `postgresql+psycopg://parity:parity@localhost:5433/parity` (fixed local test values). Tests fail, not skip, without the database.
- Branch `feat/core`, cut from `feat/recordings`. Never push. Time box: 2026-12-05.

**Column scales:** quantities 6; `OrderItem.unitPrice` 3; `OrderHeader.grandTotal` 2; `InventoryItem.unitCost` 6; `InvoiceItem.amount` 3; `AcctgTransEntry.amount` 2. Calculation scales come from `reference.json`: order 2, purchase invoice 4, invoice quantities 2 (`invoice.decimals`), ledger 4. A ledger amount is rounded to 4, then stored at 2: two steps, in that order.

## Rules to reproduce

Paths are under OFBiz `applications/` at the pinned commit. Order within an event matters.

| Id | When | Does | Source |
|---|---|---|---|
| O1 | `create_order` | Each line `qty x price` at scale 2, summed at scale 2 into `grandTotal`. Nothing updates it later | `OrderReadHelper.java` 2950-2959, 3168-3226 |
| O2 | `approve_order` | Same status: accepted, no effect. Not in `StatusValidChange`: refused. Otherwise the order, and each item not completed or cancelled whose change the table allows, are approved. *(Corrected after review: first said all items.)* | `OrderServices.java` 2543-2600, 2395-2499 |
| S1 | `create_shipment` | Takes items in `ITEM_APPROVED`; none: refused. One shipment item per product, one order shipment per order item; status `PURCH_SHIP_SHIPPED`. *(Corrected after review: first said one shipment item per order item.)* | `ShipmentServices.groovy` 875-919, 996-1035, `IssuanceServices.xml` 363-432 |
| V1 | `receive` | Refused if accepted quantity is zero or negative (rejected is always 0 here). No check of order or item status | `ShipmentReceiptServices.groovy` 76-80 |
| V2 | `receive` | New inventory item (quantity, unit cost), then the receipt. Then R1 to R4 on the receipt, then R5 when the whole receive commits | same, 121-185 |
| R1 | receipt | For each item of the order with receipts and not completed: completed if quantity <= total accepted + rejected. If every item is completed, the order becomes `ORDER_COMPLETED`, by direct store: the status table isn't consulted | `OrderSimpleMethods.xml` 52-120 |
| R2 | receipt with a shipment | If the shipment is `PURCH_SHIP_SHIPPED` and shipped and received totals **per product** are equal, it becomes `PURCH_SHIP_RECEIVED`, which runs R3. Never checked again later | `ShipmentServices.java` 724-787 |
| R3 | shipment received | One invoice `INVOICE_IN_PROCESS` for the shipment's receipts not yet billed, in receipt order. See "Invoice quantity" | `secas_shipment.xml` 54-60, `InvoiceServices.java` 1491-1632, 376-520 |
| R4 | receipt, accepted > 0 | Post `SHIPMENT_RECEIPT`: C `UNINVOICED_SHIP_RCPT`, D `INVENTORY_ACCOUNT`, accepted x the inventory item's unit cost | `GeneralLedgerServices.xml` 1222-1323, `secas_ledger.xml` 46-50 |
| R5 | receive committed | Item price becomes the receipt's unit cost if different. If received > ordered, item quantity becomes received. With a shipment: if received > total of the item's order shipments, the difference is added to the first shipment item of that product, and to the order shipment of this line and that shipment item, if there is one | `product/servicedef/secas.xml` 129-133, `ShipmentReceiptServices.groovy` 308-371, `IssuanceServices.groovy` 26-44 |
| E1 | `edit_invoice_item` | Refused unless `INVOICE_IN_PROCESS`. Sets the amount | `services_invoice.xml` 131-138, `InvoiceServicesScript.groovy` 293-303, 376-395 |
| I1 | `set_invoice_status` | Same status: accepted, no effect. Not in `StatusValidChange`: refused. To ready, from anything but ready or paid: R6 | `InvoiceServicesScript.groovy` 234-260, `secas_ledger.xml` 91-99 |
| R6 | invoice ready | Post `PURCHASE_INVOICE`. See "Invoice posting" | `GeneralLedgerServices.xml` 1970-2156 |
| A1 | account lookup | A debit on a purchase invoice with a product: the item type's `defaultGlAccountId`, else the `UNINVOICED_SHIP_RCPT` default. All else: the `GlAccountTypeDefault` of its type | `GeneralLedgerServices.xml` 466-529 |
| A2 | entry stored | Negative amounts become positive with the flag flipped, after A1. A type that isn't a `GlAccountType` (an invoice item type) is stored as null | same, 270-320 |

- **Invoice quantity (R3):** per order item, available = its quantity at that moment, minus billed on invoices that aren't cancelled (scale 2 when something is billed). Each receipt bills min(accepted, available); available drops by that (scale 2); at zero or less, later receipts are left out. Item amount = the order item's unit price at that moment, scale 4 then stored at 3. Type `PINV_FPROD_ITEM`, sequences `00001` up. Nothing to bill: no invoice. Each invoice item remembers its order item and receipt.
- **Invoice posting (R6):** per invoice item, `fromInvoice` = quantity x amount, `fromOrder` = billed quantity x the order item's unit price **now**, both at ledger scale. If they differ and `fromOrder` > 0, debit `PURCHASE_PRICE_VAR` with the difference. Then debit the item's type with `fromOrder`, or `fromInvoice` if `fromOrder` is 0. Last, credit `ACCOUNTS_PAYABLE` with the sum of `fromInvoice`.

**`NotRecorded`:** an order without lines, or with a quantity or price of zero or less; a product other than GZ-1000 and GZ-2644; a second shipment for an order; receiving against an unknown line, against another order's shipment, or at a cost of zero or less; approving from any other status the table allows; any invoice status other than `INVOICE_READY` the table allows; a transaction whose stored debits and credits differ (OFBiz refuses to post it at 0.01 or more, and what it leaves behind wasn't recorded).

## Review Focus

1. Two receipts for the same order at the same moment: one waits for the other, and completion, shipment and totals are right. (Task 4)
2. A rule fails halfway through an action: no receipt, inventory, status or ledger row is left. (Task 4)
3. A float, or a number with more decimals than the column: the float is rejected, the number rounds half up exactly once per step. (Task 1)
4. An invoice whose rounded lines don't add up to its rounded total: nothing is posted, the invoice stays in process. (Task 5)
5. The database is down: the parity command says so and exits 2, and doesn't report scenarios as mismatches. (Task 7)

## File Structure

| File | Responsibility |
|---|---|
| `src/legacy_parity/core/errors.py`, `money.py`, `reference.py` | Refusals, decimals, OFBiz settings |
| `src/legacy_parity/core/models.py` | Tables |
| `src/legacy_parity/core/rules.py` | Rule registry and the ordered lists per event |
| `src/legacy_parity/core/orders.py`, `receiving.py`, `invoicing.py`, `ledger.py` | The rules |
| `src/legacy_parity/core/service.py` | `Core`: the actions, transactions, locks |
| `src/legacy_parity/parity/replay.py`, `compare.py`, `__main__.py` | Replay, difference, report and holdout |
| `compose.yaml`, `Dockerfile`, `.dockerignore` | Database and checks |
| `docs/rule-map.md` | Generated |

---

### Task 1: Money, reference data and refusals

**Files:** Create `core/__init__.py`, `core/errors.py`, `core/money.py`, `core/reference.py`. Test: `tests/core/test_money.py`, `tests/core/test_reference.py`, `tests/core/test_boundary.py`.

**Produces:**

```python
class Refused(Exception): code: str
class NotRecorded(Exception): ...
def dec(value: Decimal | str) -> Decimal            # TypeError for float, int, bool; ValueError if not finite
def scaled(value: Decimal, scale: int) -> Decimal   # HALF_UP
@dataclass(frozen=True)
class Reference:
    status_changes: frozenset[tuple[str, str]]
    gl_default: dict[str, str]; invoice_item_gl: dict[str, str]
    order_scale: int; invoice_scale: int; invoice_qty_scale: int; ledger_scale: int
    def allows(self, old: str, new: str) -> bool
def load_reference(path: Path) -> Reference          # ValueError naming a missing key or a rounding other than half up
```

`Refused` codes: `NOT_FOUND`, `INVALID_STATUS_CHANGE`, `NOTHING_TO_SHIP`, `NOTHING_TO_RECEIVE`, `INVOICE_NOT_IN_PROCESS`.

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize(("value", "scale", "want"), [
    ("99.999", 2, "100.00"), ("0.005", 2, "0.01"), ("-0.005", 2, "-0.01"), ("33.3334", 3, "33.333"), ("20", 3, "20.000")])
def test_rounds_half_up(value, scale, want):
    assert str(scaled(Decimal(value), scale)) == want

def test_two_step_rounding_differs_from_one():       # why ledger amounts round at 4, then 2
    assert scaled(scaled(Decimal("0.00495"), 4), 2) == Decimal("0.01") != scaled(Decimal("0.00495"), 2)

@pytest.mark.parametrize("bad", [20.0, 20, True])
def test_only_decimals_and_strings(bad): ...         # pytest.raises(TypeError): dec(bad)

def test_not_finite_rejected(): ...                  # "NaN" and "Infinity": ValueError

def test_reference_from_recordings():
    r = load_reference(ROOT / "recordings/reference.json")
    assert (r.order_scale, r.invoice_scale, r.invoice_qty_scale, r.ledger_scale) == (2, 4, 2, 4)
    assert r.gl_default["UNINVOICED_SHIP_RCPT"] == "214000" == r.invoice_item_gl["PINV_FPROD_ITEM"]
    assert r.allows("ORDER_CREATED", "ORDER_APPROVED") and not r.allows("ORDER_CREATED", "ORDER_COMPLETED")

def test_missing_setting_is_named(tmp_path): ...     # without ledger.decimals: ValueError match "ledger.decimals"
def test_other_rounding_rejected(tmp_path): ...      # ledger.rounding "HalfEven": ValueError match "ledger.rounding"

def test_core_imports_only_itself_and_sqlalchemy():
    allowed = set(sys.stdlib_module_names) | {"sqlalchemy"}
    for path in CORE.glob("*.py"):
        for name in imported_modules(path):          # ast.walk over Import and ImportFrom
            assert name.split(".")[0] in allowed or name.startswith("legacy_parity.core"), (path.name, name)

def test_core_has_no_path_to_results(): ...   # no string literal (ast.Constant) in core contains "holdout", "recordings" or ".json"
```

- [ ] **Step 2:** Run `uv run pytest tests/core -v`. Expected: FAIL, module not found.
- [ ] **Step 3:** Implement the three modules. `invoice_item_gl` comes from `reference.json` `invoiceItemType`, overridden by `invoiceItemTypeGlAccount`.
- [ ] **Step 4:** Run again. Expected: PASS.
- [ ] **Step 5:** Commit `feat: add core money, reference data and refusals`.

---

### Task 2: Tables and test database

**Files:** Create `core/models.py`, `compose.yaml` (service `db`), `tests/conftest.py`. Modify `pyproject.toml` (`sqlalchemy`, `psycopg[binary]`). Test: `tests/core/test_models.py`.

**Produces:** `Base`, and these, with an integer identity `id` unless noted:

```python
class OrderHeader:      id; status_id; grand_total
class OrderItem:        order_id, seq (key); product_id; quantity; unit_price; status_id
class Shipment:         id; order_id; status_id
class ShipmentItem:     shipment_id, seq (key); product_id; quantity
class OrderShipment:    order_id, order_item_seq, shipment_id, shipment_item_seq (key); quantity
class InventoryItem:    id; product_id; quantity_on_hand; unit_cost
class ShipmentReceipt:  id; order_id; order_item_seq; shipment_id (nullable); inventory_item_id; product_id; accepted; rejected
class Invoice:          id; order_id; shipment_id; status_id
class InvoiceItem:      invoice_id, seq (key); type_id; product_id; quantity; amount
class OrderItemBilling: invoice_id, invoice_item_seq (key); order_id; order_item_seq; receipt_id; quantity
class AcctgTrans:       id; type_id; is_posted; invoice_id, receipt_id (nullable)
class AcctgTransEntry:  trans_id, seq (key); flag; gl_account_type_id (nullable); gl_account_id; amount
```

One `Scaled(scale)` column type: `NUMERIC(18, scale)` that refuses a value with more decimals than `scale`, so an unrounded write is an error, not a silent database rounding. Foreign keys between all of them; `CHECK (flag IN ('D','C'))`; `CHECK (amount >= 0)` on entries.

`db` is `postgres:16.4`, port 5433, user, password and database `parity`, with a health check. Fixtures: `engine` (session; a new schema per run, dropped after), `session` (each test rolled back), `reference`, and `committed` (a session factory on a truncated schema, for tests with two connections).

- [ ] **Step 1: Write the failing tests**

```python
def test_unrounded_value_refused_before_the_database(session): ...   # unit_price Decimal("33.3334"): StatementError
def test_round_trip_keeps_value_and_scale(session): ...              # 33.333 and 12.000000 come back equal as Decimal
def test_entry_needs_a_valid_flag(session): ...                      # flag "X": IntegrityError
def test_receipt_needs_an_existing_order(session): ...               # IntegrityError
```

- [ ] **Step 2:** Run `docker compose up -d --wait db`, then `uv run pytest tests/core/test_models.py -v`. Expected: FAIL, module not found.
- [ ] **Step 3:** Implement. Tables are made with `Base.metadata.create_all`: there is no released schema to migrate.
- [ ] **Step 4:** Run again. Expected: PASS. Then `docker compose stop db` and run one test. Expected: an error naming `DATABASE_URL`, not a skip. Start it again.
- [ ] **Step 5:** Commit `feat: add core tables on Postgres`.

---

### Task 3: Rule registry, orders and shipments (O1, O2, S1)

**Files:** Create `core/rules.py`, `core/orders.py`, `core/service.py`. Test: `tests/core/test_orders.py`, `tests/core/test_rules.py`.

**Produces:**

```python
@dataclass(frozen=True)
class Rule: id: str; when: str; does: str; source: str; run: Callable
def rule(id: str, when: str, does: str, source: str) -> Callable   # decorator; a repeated id is a ValueError
ALL: dict[str, Rule]                                               # rules run through ALL at call time, so a test can switch one off
@dataclass(frozen=True)
class OrderLine: seq: str; product_id: str; quantity: Decimal; unit_price: Decimal
class Core:
    def __init__(self, session: Session, reference: Reference): ...
    def create_order(self, lines: Sequence[OrderLine]) -> int
    def approve_order(self, order_id: int) -> None
    def create_shipment(self, order_id: int) -> int
```

Every action runs in `session.begin_nested()` and first locks its `OrderHeader` (`SELECT ... FOR UPDATE`; invoice actions lock the invoice's order). An unknown id is `Refused("NOT_FOUND")`. `Core` doesn't commit: the caller owns the outer transaction.

- [ ] **Step 1: Write the failing tests**

```python
def test_total_rounds_each_line_then_sums(core):     # 3 x 33.333 is 100.00; two such lines are 200.00
def test_approve_moves_order_and_items(core): ...    # ORDER_APPROVED, all ITEM_APPROVED
def test_approve_twice_is_accepted_without_effect(core): ...
def test_approve_from_completed_is_not_recorded(core): ...   # status set directly; NotRecorded
def test_approve_from_rejected_is_refused(core): ...         # INVALID_STATUS_CHANGE
def test_shipment_copies_approved_items(core): ...           # 10 and 5; SHIPPED; order shipments 10 and 5
def test_shipment_before_approval_refused(core): ...         # NOTHING_TO_SHIP, no shipment row
def test_second_shipment_is_not_recorded(core): ...
@pytest.mark.parametrize("line", [ZERO_QTY, NEGATIVE_PRICE, OTHER_PRODUCT])
def test_unrecorded_orders(core, line): ...                  # NotRecorded; no order row
def test_order_without_lines_is_not_recorded(core): ...
def test_unknown_order_refused(core): ...                    # approve_order(999): NOT_FOUND
def test_repeated_rule_id_rejected(): ...
```

Each `...` asserts what its comment says.

- [ ] **Step 2:** Run `uv run pytest tests/core -v`. Expected: the new tests FAIL, module not found.
- [ ] **Step 3:** Implement, with O1, O2 and S1 registered as rules.
- [ ] **Step 4:** Run again. Expected: PASS.
- [ ] **Step 5:** Commit `feat: add orders, approval and shipments to the core`.

---

### Task 4: Ledger and receiving (V1, V2, R1 to R5, A1, A2)

**Files:** Create `core/ledger.py`, `core/receiving.py`, `core/invoicing.py` (R3). Modify `core/rules.py`, `core/service.py`. Test: `tests/core/test_ledger.py`, `tests/core/test_receiving.py`, `tests/core/test_concurrency.py`.

**Consumes:** `Core`, `rule`, models. **Produces:**

```python
@dataclass(frozen=True)
class Entry: flag: str; type_id: str; amount: Decimal; product_id: str | None = None
def account(reference: Reference, trans_type: str, entry: Entry) -> str                  # A1
def post(session, reference, trans_type: str, entries: Sequence[Entry], *, invoice_id=None, receipt_id=None) -> AcctgTrans
ON_RECEIPT: tuple[str, ...] = ("R1", "R2", "R4"); ON_RECEIVE_COMMIT = ("R5",)             # in rules.py; R2 runs R3
class Core: def receive(self, order_id: int, seq: str, quantity: Decimal, unit_cost: Decimal, shipment_id: int | None) -> int
```

`post` rounds to `ledger_scale`, looks up accounts, flips negatives, stores at 2, and raises `NotRecorded` unless stored debits equal credits. It drops nothing: a zero entry is stored.

- [ ] **Step 1: Write the failing tests**

```python
def test_variance_debit_ignores_its_own_default(reference):    # A1, the traced override
    r = replace(reference, gl_default=reference.gl_default | {"PURCHASE_PRICE_VAR": "515000"})
    assert account(r, "PURCHASE_INVOICE", Entry("D", "PURCHASE_PRICE_VAR", D("50"), "GZ-1000")) == "214000"
    assert account(r, "PURCHASE_INVOICE", Entry("C", "PURCHASE_PRICE_VAR", D("50"), "GZ-1000")) == "515000"

def test_negative_debit_is_stored_as_credit(session): ...       # amount 50.00, flag C, account 214000
def test_item_type_is_stored_as_null(session): ...              # PINV_FPROD_ITEM -> None; PURCHASE_PRICE_VAR kept
def test_unbalanced_post_is_not_recorded_and_leaves_nothing(session): ...

def test_full_receipt(core): ...            # order and item completed, shipment received, invoice 10 x 20 in process, 200.00 D 140000 C 214000
def test_partial_receipt(core): ...         # 4 of 10: order approved, shipment shipped, no invoice, 80.00
def test_second_receipt_bills_both(core): ...   # 4 then 6: items 00001 = 4, 00002 = 6
def test_over_receipt_keeps_shipment_shipped(core): ...  # 12 of 10: item quantity 12, total 200.00, shipment item 12, shipped, no invoice, 240.00
def test_receipt_cost_rewrites_price_after_invoicing(core): ...  # at 25: item price 25.000, invoice amount 20.000, 250.00
def test_receive_without_shipment(core): ...    # completed, no invoice
def test_receive_before_approval_completes(core): ...   # created to completed, though the table doesn't allow it
def test_two_lines_complete_separately(core): ...
@pytest.mark.parametrize("quantity", ["0", "-1"])
def test_nothing_to_receive_refused(core, quantity): ...
def test_unknown_line_zero_cost_and_foreign_shipment_not_recorded(core): ...

def test_same_product_on_two_lines_is_compared_by_product(core):
    # lines 10 and 5 of GZ-1000; receive 5 on line 1, then 10 on line 2: shipped 15, received 15, so the
    # shipment is received although line 1 isn't complete; the invoice bills 5 on line 1 and min(10, 5) on line 2

def test_failure_in_a_late_rule_leaves_nothing(core, monkeypatch): ...
    # R5 raises: no receipt, inventory, invoice or ledger row, and statuses as before

def test_concurrent_receipts_take_turns(committed): ...
    # two threads receive 4 and 6 of 10 on two connections; afterwards two receipts, order completed,
    # shipment received, exactly one invoice with two items
```

- [ ] **Step 2:** Run `uv run pytest tests/core -v`. Expected: the new tests FAIL.
- [ ] **Step 3:** Implement. Receipts are read ordered by id.
- [ ] **Step 4:** Run again. Expected: PASS. Then remove the `FOR UPDATE` and run the concurrency test. Expected: FAIL. Put it back.
- [ ] **Step 5:** Commit `feat: add receiving, shipment and receipt posting rules`.

---

### Task 5: Invoice editing and posting (E1, I1, R6)

**Files:** Modify `core/invoicing.py`, `core/service.py`. Test: `tests/core/test_invoicing.py`.

**Produces:**

```python
class Core:
    def edit_invoice_item(self, invoice_id: int, seq: str, amount: Decimal) -> None
    def set_invoice_status(self, invoice_id: int, status_id: str) -> None
```

- [ ] **Step 1: Write the failing tests**

```python
def test_ready_posts_payable(core): ...                 # D 214000 200.00, C 210000 200.00, one transaction
def test_ready_twice_posts_once(core): ...              # second call accepted, still one transaction
def test_edit_up_posts_variance(core): ...              # 25: D 214000 200.00, D 214000 50.00 (PURCHASE_PRICE_VAR), C 210000 250.00
def test_receipt_cost_up_posts_variance_credit(core): ...    # received at 25: D 250.00, C variance 50.00, C payable 200.00
def test_receipt_cost_down_posts_variance_debit(core): ...   # received at 18: D 180.00, D variance 20.00, C payable 200.00
def test_one_debit_per_invoice_item(core): ...          # 4 and 6: D 80.00, D 120.00, C 200.00
def test_edit_after_ready_refused(core): ...            # INVOICE_NOT_IN_PROCESS, amount unchanged
def test_edit_rounds_to_three_decimals(core): ...       # 33.3335 is stored as 33.334
def test_invalid_change_refused(core): ...              # INVOICE_READY to INVOICE_IN_PROCESS: INVALID_STATUS_CHANGE
@pytest.mark.parametrize("status", ["INVOICE_PAID", "INVOICE_CANCELLED", "INVOICE_APPROVED"])
def test_other_allowed_changes_are_not_recorded(core, status): ...   # from a status the table allows
def test_unknown_invoice_or_item_refused(core): ...     # NOT_FOUND

def test_lines_that_do_not_add_up_are_not_posted(core):
    # three lines of 1 x GZ-1000 at 33.333, received: debits 3 x 33.33 = 99.99, credit 100.00
    # NotRecorded; the invoice is still INVOICE_IN_PROCESS and no PURCHASE_INVOICE transaction exists
```

- [ ] **Step 2:** Run `uv run pytest tests/core/test_invoicing.py -v`. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run again. Expected: PASS.
- [ ] **Step 5:** Commit `feat: add invoice editing and posting`.

---

### Task 6: Replay and parity tests

**Files:** Create `parity/__init__.py`, `parity/replay.py`, `parity/compare.py`. Test: `tests/parity/test_replay.py`, `tests/parity/test_parity.py`.

**Consumes:** `Core`, `Scenario`, `normalize`, `recordings.load`. **Produces:**

```python
def replay(scenario: Scenario, session: Session, reference: Reference) -> list[dict]   # raw events, the recorder's shape
def differences(expected: list[dict], actual: list[dict]) -> list[str]                 # "step 4 receive: state.items[0].quantity: expected 12, got 10"
```

`replay` follows `recorder/ParityRecorder.groovy`: the first shipment is kept and passed to each `receive`; invoices by creation through `OrderItemBilling`; a missing invoice position is `refused`; the scenario continues after a refusal; new ledger transactions are those not seen before the action; with no order, `order` is null and lists are empty. `Refused` gives outcome `refused`; `NotRecorded` gives `not recorded`, which no recording contains. Other exceptions propagate. Amounts are strings. `invoiceTypeId` is `PURCHASE_INVOICE`, `shipmentTypeId` `PURCHASE_SHIPMENT`.

- [ ] **Step 1: Write the failing tests**

```python
OPEN = [s for s in load_scenarios(ROOT / "scenarios") if not s.holdout]

@pytest.mark.parametrize("scenario", OPEN, ids=lambda s: s.id)
def test_matches_ofbiz(scenario, session, reference):
    actual = normalize(replay(scenario, session, reference))
    assert differences(load(ROOT / "recordings")[scenario.id], actual) == []

def test_all_fifteen_are_compared(): assert len(OPEN) == 15

def test_difference_names_step_and_path(): ...     # changed quantity, extra ledger entry, missing step, other outcome: four cases
def test_not_recorded_is_never_a_match(session, reference): ...   # product GZ-1005: outcome "not recorded"
def test_a_bug_in_the_core_is_not_a_refusal(session, reference, monkeypatch): ...   # ZeroDivisionError propagates
def test_second_scenario_is_not_affected_by_the_first(session, reference): ...      # 06 then 01 equals 01 alone

@pytest.mark.parametrize("rule_id", ["R1", "R2", "R3", "R4", "R5", "R6", "E1"])
def test_parity_fails_without_the_rule(rule_id, session, reference, monkeypatch): ...
    # the rule does nothing: at least one open scenario differs
```

- [ ] **Step 2:** Run `uv run pytest tests/parity -v`. Expected: FAIL, module not found.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run again. Expected: PASS, 15 of 15. For a mismatch, find the OFBiz rule and correct or add it in `core` with its source, and add its row above as a ledger ruling. Don't special-case a scenario, and don't change a recording or `normalize`.
- [ ] **Step 5:** Commit `feat: replay scenarios and match the open recordings`.

---

### Task 7: Report, rule map and one command

**Files:** Create `parity/__main__.py`, `core/rule_map.py`, `docs/rule-map.md`, `Dockerfile`, `.dockerignore`. Modify `compose.yaml` (service `checks`), `pyproject.toml`. Test: `tests/parity/test_report.py`, `tests/core/test_rule_map.py`.

**Produces:**

- `uv run python -m legacy_parity.parity`: replays the open scenarios, each in a rolled-back transaction, prints `open: 15 of 15 match` and `holdout: sealed`, and writes `out/report.md` (one row per scenario, with its differences). Exit 0 all match, 1 any difference, 2 no database or unreadable recordings. `main(argv, session_factory=None) -> int`.
- `uv run python -m legacy_parity.core.rule_map` writes `docs/rule-map.md` from `ALL`: id, when, does, source.
- `docker compose up --build --abort-on-container-exit --exit-code-from checks`: `checks` (python:3.13-slim with uv) waits for `db`, runs `pytest -m "not git"`, then the parity command, with `./out` mounted. Two tests in `tests/test_record.py` need git; mark them `git`.

- [ ] **Step 1: Write the failing tests**

```python
def test_all_match_exits_0_and_reports(tmp_path): ...       # "15 of 15", "holdout: sealed"; report has 15 rows
def test_difference_exits_1_and_is_listed(tmp_path, monkeypatch): ...   # R5 disabled: exit 1, scenario 06 and the path in the report
def test_no_database_exits_2(tmp_path): ...                  # closed port: exit 2, message names DATABASE_URL, no report, no "of 15"
def test_sealed_holdout_is_not_replayed(tmp_path): ...       # no id 03, 08, 11, 13, 17 in output or report
def test_rule_map_is_current(): ...                          # generated text equals docs/rule-map.md
def test_every_rule_cites_a_file_and_lines(): ...            # source matches r"\.(java|groovy|xml) \d+"
```

- [ ] **Step 2:** Run `uv run pytest tests -v`. Expected: the new tests FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run again, then the compose command. Expected: PASS; compose exits 0 and `out/report.md` says 15 of 15.
- [ ] **Step 5:** Commit `feat: report parity with one command`.

---

### Task 8: Freeze the core and open the holdout

**Files:** Modify `parity/__main__.py`, `tests/test_committed_recordings.py`. Create `recordings/HOLDOUT_OPENED`, `docs/parity-results.md`. Test: `tests/parity/test_holdout.py`.

**Produces:** `python -m legacy_parity.parity --open-holdout`, and `core_hash(root: Path) -> str` (SHA-256 over `core/*.py` names and contents, line endings normalized). The flag refuses (exit 2) unless the open scenarios all match and the marker is absent, then writes the marker as JSON: `core` (the hash), `tag` (`core-frozen`), `date`. With the marker present, the command also replays the holdout, prints `holdout: N of 5 match` on its own line, never added to the 15, and says whether the core has changed since it was opened. Exit 1 if any holdout scenario differs.

- [ ] **Step 1: Write the failing tests, on made-up holdout recordings in `tmp_path`, never the real ones**

```python
def test_refuses_while_an_open_scenario_differs(tmp_path): ...    # exit 2, no marker
def test_refuses_to_open_twice(tmp_path): ...
def test_marker_holds_the_core_hash(tmp_path): ...
def test_holdout_is_reported_separately(tmp_path): ...            # "open: 15 of 15 match", "holdout: 4 of 5 match", exit 1
def test_changed_core_is_reported(tmp_path): ...                  # "core changed since the holdout was opened"
def test_hash_ignores_line_endings(tmp_path): ...
```

In `test_committed_recordings.py`, the marker's absence is replaced by: if the marker exists, it has `core`, `tag` and `date`.

- [ ] **Step 2:** Run them. Expected: FAIL. **Step 3:** Implement. **Step 4:** Run everything. Expected: PASS. Commit `feat: open the holdout once, after the core is frozen`.
- [ ] **Step 5:** A fresh reviewer checks the branch (executing-plans final review), and its fixes are committed. The core must not change after this.
- [ ] **Step 6: Stop and ask the owner.** Opening can't be undone. On their yes: tag `core-frozen` (local, not pushed), then run `uv run python -m legacy_parity.parity --open-holdout`.
- [ ] **Step 7:** Write `docs/parity-results.md`: open and holdout counts, every difference with its cause if known, what each scenario group covers, and the limits (one user, one costing method, recorded scenarios only). A miss is published as a miss. If the core is corrected afterwards, that is a later commit, and the first count stays the headline.
- [ ] **Step 8:** Commit `docs: report parity on the open and holdout scenarios`.
