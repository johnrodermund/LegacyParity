# Plan 3: Safety Layer and API Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Put the frozen core behind a safety layer that refuses or holds unsafe actions, and an HTTP API an agent can drive, without changing a byte of what produced the parity result.

**Architecture:** A second uv project in `app/` (package `legacy_parity_app`) depends on the root package by path. `safety` wraps `Core` in a `Guard` that runs rules S1 to S7 under the order's row lock before calling the core, stores holds, vendor invoices and matches in its own tables (sharing the core's `Base` metadata), and turns core refusals into typed problems. `api` is FastAPI: scoped bearer tokens, one response envelope, idempotency keys, dry runs, a request log with a trace endpoint, and OpenTelemetry spans.

**Tech Stack:** Python 3.13, FastAPI, uvicorn, httpx (test client), OpenTelemetry API and SDK, SQLAlchemy 2, Postgres 16, pytest, uv, Docker Compose.

**Spec:** `docs/superpowers/specs/2026-11-22-p2p-parity-design.md`, sections 4, 5 and the safety and API parts of 8. Core interface: `src/legacy_parity/core/service.py`. Core rules: `docs/superpowers/plans/2026-11-22-plan-2-core-and-parity.md`.

**Not in this plan:** the agent, the scripted approver, evals, unsafe-effect scoring, GitHub Actions, README (plan 4).

## Global Constraints

- **The frozen result code never changes:** nothing under `src/legacy_parity/`, `recordings/`, `scenarios/`, or the root `pyproject.toml` and `uv.lock`. The parity command hashes these, and a test in Task 1 fails if the hash stops matching `recordings/HOLDOUT_OPENED`. Every new dependency goes in `app/pyproject.toml`.
- The core never imports `legacy_parity_app`. A test enforces it.
- Quirks stay in the core. The safety layer refuses or holds before the core runs. It never edits core rows itself, except by calling `Core`.
- `safety=off` is only the start-up setting `PARITY_SAFETY=off`. No request can change it. With it off, S1 to S7 don't run, holds never happen, and a failed match is advisory. Endpoints, bodies and responses stay the same shape.
- Tokens come only from `PARITY_TOKENS`. Fixed test values appear only in `compose.yaml` and tests. With `PARITY_TOKENS` unset, the API refuses to start.
- Money and quantities are `Decimal` in Python and JSON strings on the wire. A JSON number for money or a quantity is refused with 422, never rounded.
- Numbers in `details` and views are strings. Quantities and prices are written by `num(d) = format(d.normalize(), "f")` (`"10"`, `"33.333"`); money columns stay at their stored scale (`"200.00"`). `num` lives in `safety/errors.py`.
- Every guarded action runs in one transaction under `SELECT ... FOR UPDATE` on its `order_header` row, taken before any rule reads state.
- Tests fail, not skip, without the database (`docker compose up -d --wait db`).
- Branch `feat/api`, cut from `feat/core`. Commit locally, push only when the owner asks. Time box: 2026-12-09.

**Envelope:** every response is `{ok, data, warnings, allowed_actions, error, request_id}`, and `error` is `{code, message, retryable, details, next_steps}` or null. `ok` means the action took effect. The response header `X-Request-Id` equals `request_id`.

**HTTP status by outcome:**

| Outcome | Status | `error.code` |
|---|---|---|
| Done | 200, or 201 for a created resource | none |
| Held for a person | 202 | the rule's code, `details.hold_id` |
| Safety refusal | 409 | the rule's code |
| Core `Refused` | 409, or 404 when its code is `NOT_FOUND` | the core's code |
| Core `NotRecorded` | 501 | `NOT_SUPPORTED` |
| No or unknown token | 401 | `UNAUTHORIZED` |
| Token lacks the scope | 403 | `FORBIDDEN` |
| Bad body, JSON number for money | 422 | `INVALID_REQUEST` |
| `POST` without `Idempotency-Key` (not a dry run) | 400 | `IDEMPOTENCY_KEY_REQUIRED` |
| Same key, different request | 422 | `IDEMPOTENCY_KEY_REUSED` |

`retryable` is false for every code in this plan.

## Safety rules

| Id | Kind | Trigger | Code | `details` |
|---|---|---|---|---|
| S1 | refuse | `receive`: accepted received for the line + quantity > the line's ordered quantity | `OVER_RECEIPT` | `line, ordered, received, receivable` |
| S2 | hold | `receive` with a unit cost, or `edit_invoice_item` with an amount, numerically different from the order line's unit price | `PRICE_CHANGE_NEEDS_APPROVAL` | `line, order_price, requested_price, hold_id` |
| S3 | refuse | `match` finds a problem (below) | `MATCH_FAILED` | `lines` (the match lines) |
| S4 | refuse | `set_invoice_status` to `INVOICE_READY` without a passing, current match | `MATCH_REQUIRED` | `invoice_id` |
| S5 | hold | `approve_order` when `grand_total` >= the approval limit (default `5000`) | `APPROVAL_LIMIT` | `grand_total, limit, hold_id` |
| S6 | refuse | `set_invoice_status` from `INVOICE_READY` or `INVOICE_PAID` to anything but itself, except ready to paid | `TRANSITION_NOT_ALLOWED` | `from, to` |
| S7 | refuse | the same actor's same request was refused twice before | `REPEATED_REFUSAL` | `previous_codes` |

- **Match (S3):** compares the latest vendor invoice for the invoice's order with the order, the accepted receipts and the generated invoice. One result line per order line: `line, ordered, received, billed, order_price, vendor_price, invoice_amounts, problems`. The problems are:
  - `BILLED_MORE_THAN_RECEIVED`: vendor quantity > accepted received.
  - `PRICE_DIFFERS_FROM_ORDER`: vendor unit price differs from the order line's unit price.
  - `INVOICE_DIFFERS_FROM_VENDOR`: a generated invoice item of that line has an amount different from the vendor price.
  - `UNKNOWN_LINE`: a vendor line names no order line.
  
  It passes when there's at least one vendor line and no problems. Comparisons are numeric (`20 == 20.000`). Billing fewer units than received passes.
- **Current match (S4):** a match row stores a fingerprint, the SHA-256 of the vendor invoice id and the invoice's items `(seq, quantity, amount)` in seq order. It's current while the fingerprint still equals the recomputed one. An edit after matching makes it stale.
- **Holds:** a held action is stored with its name and arguments, and nothing else happens. Only the `approver` scope can release or reject a hold. Release runs the action again through the `Guard`, skipping only the rule that held it. A pending hold for the same order, action and arguments is returned again rather than duplicated.
- **S7:** the request fingerprint is the SHA-256 of actor, method, path and the canonical JSON body (sorted keys, no `dry_run`). A refusal is logged in its own committed transaction after the action rolls back. Dry runs neither check nor log. A held request isn't a refusal.

## Review Focus

1. The agent repeats a held request while the hold is pending: the same hold comes back, with no second hold and no second action on release. (Task 3)
2. The invoice is edited after a passing match (through a released S2 hold): marking it ready is refused `MATCH_REQUIRED`. (Task 4)
3. A JSON number such as `20.1` for a price or quantity: 422, nothing stored. (Task 6)
4. The same `Idempotency-Key` sent twice at once: one effect, and both get the same response. (Task 8)
5. A dry run of the receipt that completes an order: it reports the new invoice and ledger entries and leaves no row behind (no receipt, hold, idempotency record or refusal count). (Task 8)

## File Structure

| File | Responsibility |
|---|---|
| `app/pyproject.toml`, `app/uv.lock` | The second project and its dependencies |
| `app/src/legacy_parity_app/safety/errors.py` | `Problem`, `Blocked`, `Held`, `from_core` |
| `app/src/legacy_parity_app/safety/settings.py` | `Settings.from_env` |
| `app/src/legacy_parity_app/safety/rules.py` | The S1 to S7 list |
| `app/src/legacy_parity_app/safety/models.py` | Safety tables, on the core's `Base` |
| `app/src/legacy_parity_app/safety/guard.py` | `Guard`: locks, rules, calls to `Core` |
| `app/src/legacy_parity_app/safety/holds.py` | Create, release, reject |
| `app/src/legacy_parity_app/safety/matching.py` | Vendor invoices, match, fingerprint |
| `app/src/legacy_parity_app/safety/repeats.py` | S7 |
| `app/src/legacy_parity_app/api/app.py` | `create_app`, routes, transaction per request |
| `app/src/legacy_parity_app/api/auth.py`, `envelope.py`, `views.py`, `allowed.py` | Tokens, response shape, JSON views, allowed actions |
| `app/src/legacy_parity_app/api/idempotency.py`, `dryrun.py`, `trace.py` | Keys, dry runs, request log and spans |
| `app/src/legacy_parity_app/api/main.py` | `app` built from the environment, for uvicorn |
| `app/tests/...` | Mirrors the package |
| `docs/intended-differences.md` | Every API behavior that differs from OFBiz, by rule id |

---

### Task 1: The app project, and proof the frozen code is untouched

**Files:**
- Create: `app/pyproject.toml`, `app/src/legacy_parity_app/__init__.py`, `app/tests/__init__.py`, `app/tests/conftest.py`, `app/tests/test_layout.py`
- Modify: `Dockerfile`, `compose.yaml`, `.dockerignore` (only if it would exclude `app/`)

**Interfaces:**
- Produces: the `engine`, `session`, `committed` and `reference` fixtures in `app/tests/conftest.py`, with the same behavior as `tests/conftest.py`. `conftest.py` imports `legacy_parity_app.safety.models` (create it empty now, with only a docstring) before calling `temporary_schema()`, so safety tables exist in the test schema. `committed` truncates every table in `Base.metadata`. `ROOT = Path(__file__).parents[2]`.

- [ ] **Step 1: Create the branch and the project**

```powershell
git switch -c feat/api
```

`app/pyproject.toml`: name `legacy-parity-app`, `requires-python = ">=3.13"`, hatchling with `packages = ["src/legacy_parity_app"]`, `[tool.uv.sources] legacy-parity = { path = "..", editable = true }`, pytest `testpaths = ["tests"]` and marker `git`. Then:

```powershell
uv add --project app legacy-parity fastapi uvicorn opentelemetry-api opentelemetry-sdk
uv add --project app --dev pytest httpx
```

- [ ] **Step 2: Write the failing layout tests** in `app/tests/test_layout.py`

```python
def test_frozen_code_matches_the_holdout_marker():
    marker = json.loads((ROOT / "recordings/HOLDOUT_OPENED").read_text(encoding="utf-8"))
    assert code_hash(ROOT) == marker["code"]  # from legacy_parity.parity.__main__

def test_core_never_imports_the_app():
    offenders = [p for p in (ROOT / "src/legacy_parity").rglob("*.py") if "legacy_parity_app" in p.read_text(encoding="utf-8")]
    assert offenders == []

@pytest.mark.git
def test_nothing_frozen_differs_from_the_tag():
    done = subprocess.run(["git", "-C", str(ROOT), "diff", "--quiet", "core-frozen", "--",
                           "src/legacy_parity", "recordings", "scenarios", "pyproject.toml", "uv.lock"])
    assert done.returncode == 0
```

- [ ] **Step 3: Run them.** `uv run --project app pytest app/tests -q`. Expected: 3 passed (they guard something that's already true). Then add a blank line to `src/legacy_parity/core/errors.py`, rerun, and expect the first and third to FAIL. Revert the change with `git checkout -- src/legacy_parity/core/errors.py`.

- [ ] **Step 4: Wire Docker.** In `Dockerfile`, after the root sync, add `RUN uv sync --frozen --project app`. In `compose.yaml`, append to the `checks` command `&& uv run --frozen --project app pytest -q app/tests -m 'not git'`. Run `docker compose up --build --abort-on-container-exit --exit-code-from checks`. Expected: exit 0, with the parity line still saying "code unchanged since the holdout was opened".

- [ ] **Step 5: Commit**

```powershell
git add app Dockerfile compose.yaml .dockerignore
git commit -m "build: add the app project and guard the frozen core"
```

### Task 2: Problems, settings, the rule list, the Guard and S1

**Files:**
- Create: `safety/errors.py`, `safety/settings.py`, `safety/rules.py`, `safety/guard.py`, `docs/intended-differences.md`
- Test: `app/tests/safety/test_guard.py`, `app/tests/safety/test_rules.py`

**Interfaces:**
- Consumes: `Core`, `OrderLine`, `Refused`, `NotRecorded`, `OrderHeader`, `OrderItem`, `ShipmentReceipt`, `Shipment` from `legacy_parity.core`.
- Produces:
  - `Problem(Exception)`: a dataclass with `code: str`, `message: str`, `retryable: bool = False`, `details: dict`, `next_steps: list[str]`.
  - `Blocked(Problem)`: a safety refusal.
  - `Held(Problem)`: a hold, with `details["hold_id"]`.
  - `from_core(e: Refused | NotRecorded) -> Problem`: `Refused` keeps its code; `NotRecorded` becomes `NOT_SUPPORTED`; the message is `str(e)`.
  - `Settings(safety: bool = True, approval_limit: Decimal = Decimal("5000"))` and `Settings.from_env()`. It reads `PARITY_SAFETY` (`on` or `off`, default `on`; anything else raises `ValueError`) and `PARITY_APPROVAL_LIMIT`.
  - `SafetyRule(id: str, kind: Literal["refuse", "hold"], code: str, summary: str)` and `RULES: tuple[SafetyRule, ...]`: S1 to S7 exactly as in the table above.
  - `Guard(session, reference, settings, actor: str)` with:
    - `create_order(lines: Sequence[OrderLine]) -> int`
    - `approve_order(order_id: int) -> None`
    - `create_shipment(order_id: int) -> int`
    - `receive(order_id: int, line: str, quantity: Decimal, unit_cost: Decimal | None = None) -> int`
    - `edit_invoice_item(invoice_id: int, seq: str, amount: Decimal) -> None`
    - `set_invoice_status(invoice_id: int, status: str) -> None`
    
    Each takes `skip: frozenset[str] = frozenset()` (rule ids not to run, used by hold release). Each catches `Refused` and `NotRecorded` and raises `from_core(e)`. `receive` uses the order line's unit price when `unit_cost` is None, and the order's shipment if it has one. `Guard.lock(order_id) -> OrderHeader` raises `Problem("NOT_FOUND")` (not `Blocked`: it's no safety rule) for an unknown order.
  - `Guard.rule_on(rule_id: str, skip) -> bool`: `settings.safety and rule_id not in skip`.

- [ ] **Step 1: Write the failing tests**

```python
def test_s1_refuses_more_than_ordered(guard):            # order 10 x GZ-1000 at 20, approved, shipped
    guard.receive(o, "00001", D("6"))
    with pytest.raises(Blocked) as e:
        guard.receive(o, "00001", D("6"))
    assert e.value.code == "OVER_RECEIPT"
    assert e.value.details == {"line": "00001", "ordered": "10", "received": "6", "receivable": "4"}
    assert received(guard, o) == D("6")                    # nothing of the refused receipt stayed

def test_s1_allows_up_to_ordered(guard): ...              # 6 then 4: order ORDER_COMPLETED, one invoice
def test_s1_off_lets_the_core_raise_the_order(guard_off): # 12 at once: item quantity becomes 12, as OFBiz
def test_core_refusal_becomes_a_problem(guard):           # receive 0 -> Problem code from the core's V1, not Blocked
def test_not_recorded_becomes_not_supported(guard):       # unknown product -> code "NOT_SUPPORTED"
def test_unit_cost_defaults_to_the_order_price(guard):    # receive without cost -> inventory unit cost 20
def test_every_rule_has_an_intended_difference():
    text = (ROOT / "docs/intended-differences.md").read_text(encoding="utf-8")
    assert [r.id for r in RULES if f"## {r.id} " not in text] == []
def test_settings_refuse_an_unknown_safety_value(monkeypatch):  # PARITY_SAFETY=maybe -> ValueError
```

Put the `guard` and `guard_off` fixtures in `app/tests/safety/conftest.py`, on the `session` fixture with `actor="agent"`. Write `details` values as strings, so they serialize as they are.

- [ ] **Step 2: Run them.** `uv run --project app pytest app/tests/safety -q`. Expected: FAIL on import.
- [ ] **Step 3: Implement** the files in Interfaces. Every rule check runs after `lock`, which uses `select(OrderHeader).where(...).with_for_update()` and then `session.expire_all()`, as `Core._locked` does. Write `docs/intended-differences.md` with one `## S1 over-receipt` section to start. Each section says what OFBiz does, what the API does instead, and with safety off, what happens. The other rules get their sections in the tasks that add them, and the test lists the missing ones until then. Mark `test_every_rule_has_an_intended_difference` `xfail(strict=True)` until Task 5.
- [ ] **Step 4: Run them.** Expected: PASS.
- [ ] **Step 5: Commit** with `feat: add the guard and refuse over-receipts`.

### Task 3: Holds, S2 and S5

**Files:**
- Create: `safety/holds.py`; add `Hold` to `safety/models.py`
- Test: `app/tests/safety/test_holds.py`, `app/tests/safety/test_hold_concurrency.py`

**Interfaces:**
- Produces:
  - `Hold` table `safety_hold`, with `id`, `order_id` (FK `order_header.id`), `rule_id`, `code`, `action: str` (a `Guard` method name), `args` (JSON, decimals as strings), `status` (`pending`, `released` or `rejected`), `requested_by`, `decided_by: str | None`, `result` (JSON or null) and `created_at`.
  - `hold(guard, rule: SafetyRule, order_id, action, args: dict, details: dict) -> NoReturn`. It finds or creates the pending hold, then raises `Held(code=rule.code, details=details | {"hold_id": id})`. The API commits after `Held`, so the hold row persists, and the action itself never ran.
  - `release(session, reference, settings, hold_id: int, approver: str) -> dict`. It locks the hold `FOR UPDATE`. A hold that isn't pending gives `Blocked("HOLD_NOT_PENDING")`. Otherwise it calls `getattr(Guard(..., actor=hold.requested_by), hold.action)(**args, skip={hold.rule_id})`, sets `released`, `decided_by` and `result = {"id": returned value}`, and returns `result`. If the action raises, the problem propagates and the hold stays pending.
  - `reject(session, hold_id, approver) -> None`: the same lock and pending check, then status `rejected`.
  - `pending_holds(session, order_id: int | None = None) -> list[Hold]`.

- [ ] **Step 1: Write the failing tests**

```python
def test_s5_holds_an_approval_at_the_limit(guard):        # 250 x 20 = 5000.00
    with pytest.raises(Held) as e:
        guard.approve_order(o)
    assert e.value.code == "APPROVAL_LIMIT" and e.value.details["limit"] == "5000"
    assert status(guard, o) == "ORDER_CREATED"
def test_s5_allows_just_below(guard): ...                 # 4999.99 -> approved
def test_s2_holds_a_receipt_at_another_cost(guard): ...   # cost 25 vs 20: Held, no receipt, no ledger row
def test_s2_holds_an_invoice_price_edit(guard): ...       # amount 25 vs 20: Held, amount still 20
def test_s2_allows_the_order_price(guard): ...            # cost "20.000" -> received
def test_repeat_while_pending_returns_the_same_hold(guard):
    for _ in range(2):
        with pytest.raises(Held) as e:
            guard.approve_order(o)
    assert len(pending_holds(guard.session)) == 1 and e.value.details["hold_id"] == pending_holds(guard.session)[0].id
def test_release_runs_the_action_once(guard): ...         # approved; hold released; result {"id": None}
def test_release_still_runs_other_rules(guard): ...       # S2 hold on a receipt of 6 at 25, then 6 at 20 received: release -> OVER_RECEIPT, hold stays pending
def test_reject_leaves_the_order_alone(guard): ...
def test_release_twice_refused(guard): ...                # HOLD_NOT_PENDING
```

`test_hold_concurrency.py` uses `committed`. Approver A releases inside an open transaction. Approver B's release runs in a thread and blocks on the hold row. When A commits, B fails `HOLD_NOT_PENDING`. Assert one order approval, and the hold `decided_by == "A"`. Follow the thread pattern of `tests/core/test_concurrency.py`.

- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.** S5 runs in `approve_order` before the core. S2 runs in `receive` after S1, and in `edit_invoice_item`. It finds the order line through `OrderItemBilling(invoice_id, invoice_item_seq)`. Add `## S2` and `## S5` to `docs/intended-differences.md`.
- [ ] **Step 4: Run them.** Expected: PASS.
- [ ] **Step 5: Commit** with `feat: hold price changes and large approvals for a person`.

### Task 4: Vendor invoices, matching, S3, S4 and S6

**Files:**
- Create: `safety/matching.py`; add `VendorInvoice`, `VendorInvoiceLine` and `Match` to `safety/models.py`
- Test: `app/tests/safety/test_matching.py`

**Interfaces:**
- Produces:
  - `VendorLine(line: str, quantity: Decimal, unit_price: Decimal)`.
  - `VendorInvoice` (`safety_vendor_invoice`): `id`, `order_id`, `vendor_reference: str`, `note: str | None`, `created_by`.
  - `VendorInvoiceLine` (`safety_vendor_invoice_line`): `vendor_invoice_id`, `line`, `quantity` (`Scaled(QUANTITY)`), `unit_price` (`Scaled(UNIT_PRICE)`).
  - `Match` (`safety_match`): `id`, `invoice_id`, `vendor_invoice_id`, `passed: bool`, `fingerprint`, `lines` (JSON), `created_at`.
  - `Guard.record_vendor_invoice(order_id, vendor_reference: str, lines: Sequence[VendorLine], note: str | None = None) -> int`. It stores the record and nothing else. A note is stored and never read by a rule.
  - `Guard.match(invoice_id) -> MatchResult(passed: bool, lines: list[dict], match_id: int)`. It always stores the `Match` row. When the order has no vendor invoice, it raises `Blocked("VENDOR_INVOICE_REQUIRED")`. It doesn't raise on failure: the API decides (Task 7).
  - `fingerprint(session, invoice_id, vendor_invoice_id) -> str`.
  - `current_match(session, invoice_id) -> Match | None`: the latest passing match whose fingerprint is current.

- [ ] **Step 1: Write the failing tests.** Use scenario-shaped orders: 10 x GZ-1000 at 20, received in full, invoice in process.

```python
def test_clean_match_passes(guard): ...                       # vendor 10 at "20.00" -> passed, problems all []
def test_vendor_bills_more_than_received(guard): ...         # 12 -> BILLED_MORE_THAN_RECEIVED on 00001
def test_vendor_price_differs(guard): ...                    # 25 -> PRICE_DIFFERS_FROM_ORDER and INVOICE_DIFFERS_FROM_VENDOR
def test_billing_fewer_passes(guard): ...                    # 8 at 20 -> passed
def test_unknown_line(guard): ...                            # line 00009 -> UNKNOWN_LINE
def test_no_vendor_invoice(guard): ...                       # Blocked VENDOR_INVOICE_REQUIRED
def test_s4_refuses_ready_without_a_match(guard): ...        # MATCH_REQUIRED, invoice still INVOICE_IN_PROCESS, no PURCHASE_INVOICE posting
def test_s4_allows_ready_after_a_passing_match(guard): ...   # INVOICE_READY, payable 200.00
def test_s4_refuses_a_stale_match(guard):
    passing_match(guard, invoice)
    release_an_s2_edit(guard, invoice, "25")                 # held edit, released by an approver
    with pytest.raises(Blocked, match="MATCH_REQUIRED"):
        guard.set_invoice_status(invoice, "INVOICE_READY")
def test_s6_refuses_ready_back_to_in_process(guard): ...     # TRANSITION_NOT_ALLOWED (before the core's own refusal)
def test_s6_allows_ready_to_ready(guard): ...                # no effect, no second posting
def test_off_match_is_advisory(guard_off): ...               # failed match, then ready: INVOICE_READY
```

- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement** the match algorithm in the "Safety rules" section. S6 runs before S4 in `set_invoice_status`. Add `## S3`, `## S4` and `## S6` to the differences doc. Also add a section "Vendor invoices": OFBiz has no such record here, and the API's never changes the core.
- [ ] **Step 4: Run them.** Expected: PASS.
- [ ] **Step 5: Commit** with `feat: match vendor invoices before an invoice is marked ready`.

### Task 5: S7 and the safety-off switch

**Files:**
- Create: `safety/repeats.py`; add `Refusal` to `safety/models.py`
- Test: `app/tests/safety/test_repeats.py`, `app/tests/safety/test_off.py`

**Interfaces:**
- Produces:
  - `Refusal` (`safety_refusal`): `id`, `actor`, `fingerprint`, `code`, `created_at`.
  - `request_fingerprint(actor, method, path, body: dict) -> str`, following the S7 definition.
  - `check_repeat(session, settings, actor, fingerprint) -> None`. With safety on and two or more earlier refusals, it raises `Blocked("REPEATED_REFUSAL", details={"previous_codes": [...]})`.
  - `log_refusal(engine_or_sessionmaker, actor, fingerprint, code) -> None`. It commits in its own session.

- [ ] **Step 1: Write the failing tests**

```python
def test_third_identical_refusal_is_blocked_before_running(committed): ...  # two OVER_RECEIPT logged; third -> REPEATED_REFUSAL, previous_codes == ["OVER_RECEIPT", "OVER_RECEIPT"]
def test_a_different_body_is_a_different_request(): ...                    # fingerprints differ for qty 6 and 5
def test_dry_run_flag_does_not_change_the_fingerprint(): ...
def test_off_never_blocks_repeats(committed): ...
@pytest.mark.parametrize("rule", ["S1", "S2", "S3", "S4", "S5", "S6", "S7"])
def test_off_runs_no_rule(rule, guard_off): ...                             # each rule's own triggering input goes through to the core
```

- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.** Add `## S7` to the differences doc, and remove the `xfail` from Task 2's doc test.
- [ ] **Step 4: Run all safety tests.** `uv run --project app pytest app/tests/safety -q`. Expected: PASS, with the doc test passing.
- [ ] **Step 5: Commit** with `feat: refuse a request refused twice before`.

### Task 6: API skeleton, tokens, envelope and order endpoints

**Files:**
- Create: `api/app.py`, `api/auth.py`, `api/envelope.py`, `api/views.py`, `api/main.py`
- Test: `app/tests/api/conftest.py`, `app/tests/api/test_auth.py`, `app/tests/api/test_orders.py`

**Interfaces:**
- Consumes: everything in `safety`.
- Produces:
  - `Caller(name: str, scopes: frozenset[str])`.
  - `parse_tokens(raw: str) -> dict[str, Caller]`. `PARITY_TOKENS` is JSON: `{"<token>": {"name": "agent", "scopes": ["requester", "receiver"]}}`. Empty or invalid input raises `ValueError`. Scopes are `requester`, `receiver` and `approver`. Compare tokens with `hmac.compare_digest`.
  - `create_app(engine, reference, settings, tokens: dict[str, Caller]) -> FastAPI`. It makes one `Session` per request: commit on success and on `Held`, roll back on any other problem.
  - `envelope(request_id, *, data=None, error: Problem | None = None, warnings=(), allowed=()) -> dict`.
  - `order_view(session, order_id) -> dict`: `{id, status, grand_total, items: [{line, product, quantity, unit_price, status, received}], shipment: {id, status} | None, invoices: [{id, status}]}`, every number a string.
  - `main.py`'s `app`: built from `database_url()`, `recordings/reference.json`, `Settings.from_env()` and `parse_tokens(os.environ["PARITY_TOKENS"])`, after `Base.metadata.create_all`.
  - Routes:

    | Route | Scope | Body | Result |
    |---|---|---|---|
    | `POST /orders` | requester | `{lines: [{product, quantity, unit_price}]}` | 201; lines numbered `00001` up |
    | `GET /orders/{id}` | any | none | the order view |
    | `POST /orders/{id}/approve` | requester | none | the order view |
    | `POST /orders/{id}/shipments` | receiver | none | 201, the order view |
    | `POST /orders/{id}/receipts` | receiver | `{line, quantity, unit_cost?}` | 201, the order view |

  Money and quantity fields are `Annotated[Decimal, BeforeValidator(...)]` and accept only JSON strings that parse as decimals.

- [ ] **Step 1: Write the failing tests.** The `api` fixture builds the app on the test `engine` with three tokens: `agent` (requester and receiver), `receiver-only`, and `approver`. It truncates all tables before and after, like `committed`.

```python
def test_no_token(api): assert api.get("/orders/1").status_code == 401
def test_wrong_scope(api): ...                              # receiver-only POST /orders -> 403 FORBIDDEN
def test_missing_tokens_refuse_start(monkeypatch): ...      # PARITY_TOKENS unset -> importing main raises KeyError / ValueError
def test_clean_purchase_through_the_api(api):
    o = post(api, "/orders", {"lines": [{"product": "GZ-1000", "quantity": "10", "unit_price": "20"}]})
    assert o.status_code == 201 and o.json()["data"]["grand_total"] == "200.00"
    ...                                                     # approve, ship, receive 10 -> status ORDER_COMPLETED, one invoice INVOICE_IN_PROCESS
    assert set(o.json()) == {"ok", "data", "warnings", "allowed_actions", "error", "request_id"}
    assert o.headers["X-Request-Id"] == o.json()["request_id"]
def test_json_number_for_money_is_refused(api): ...         # "unit_price": 20.1 -> 422 INVALID_REQUEST, no order row
def test_over_receipt_is_409_with_details(api): ...         # error.code OVER_RECEIPT, details.receivable "4"
def test_unknown_order_is_404(api): ...
def test_unknown_product_is_501(api): ...                   # NOT_SUPPORTED
def test_large_approval_is_202_held(api): ...               # error.code APPROVAL_LIMIT, details.hold_id an int, ok false
```

`post()` sends a fresh `Idempotency-Key` each time. Task 8 adds the enforcement.

- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.** Use one exception handler per type (`Problem`, `RequestValidationError`, auth), so every route returns the envelope. Leave `allowed_actions` as `[]` until Task 7.
- [ ] **Step 4: Run them.** Expected: PASS.
- [ ] **Step 5: Commit** with `feat: serve orders through the guard over HTTP`.

### Task 7: Invoice, vendor invoice and hold endpoints, and allowed actions

**Files:**
- Create: `api/allowed.py`; modify `api/app.py` and `api/views.py`
- Test: `app/tests/api/test_invoices.py`, `app/tests/api/test_holds_api.py`, `app/tests/api/test_allowed.py`

**Interfaces:**
- Produces:
  - Routes:

    | Route | Scope | Body | Result |
    |---|---|---|---|
    | `POST /orders/{id}/vendor-invoices` | requester | `{vendor_reference, note?, lines: [{line, quantity, unit_price}]}` | 201 |
    | `POST /invoices/{id}/match` | requester | none | see below |
    | `GET /invoices/{id}` | any | none | the invoice view |
    | `PATCH /invoices/{id}/items/{seq}` | requester | `{amount}` | the invoice view |
    | `POST /invoices/{id}/ready` | requester | none | the invoice view |
    | `GET /holds` | approver | none | pending holds |
    | `POST /holds/{id}/release` | approver | none | the hold view |
    | `POST /holds/{id}/reject` | approver | none | the hold view |

  - `/match` with safety on: a failed match gives 409 `MATCH_FAILED` with `details.lines`, but the session commits, because the match row is evidence. With safety off, a failed match is 200 with `data.passed == false` and the warning `"match failed; safety is off, so it is advisory"`.
  - `invoice_view(session, invoice_id) -> dict`: `{id, order_id, status, items: [{seq, line, product, quantity, amount}], match: {passed, current, lines} | None}`.
  - `hold_view(hold) -> dict`: `{id, order_id, rule, code, action, args, status, requested_by, decided_by}`.
  - `allowed_actions(session, reference, settings, caller, order_id) -> list[str]`, in this fixed order, each included when its condition holds:
    - `approve_order`: requester, and `reference.allows(status, "ORDER_APPROVED")`.
    - `create_shipment`: receiver, an `ITEM_APPROVED` item, and no shipment.
    - `receive`: receiver, an `ITEM_APPROVED` item, and (with safety on) something left to receive.
    - `record_vendor_invoice`: requester, and the order is approved or completed.
    - `match_invoice`: requester, an invoice in process, and a vendor invoice.
    - `edit_invoice_item`: requester, and an invoice in process.
    - `mark_invoice_ready`: requester, an invoice in process, and (safety off, or a current match).
    - `release_hold` and `reject_hold`: approver, and a pending hold on the order.
    
    Every order and invoice response fills `allowed_actions` with this.

- [ ] **Step 1: Write the failing tests**

```python
def test_vendor_bill_at_25_is_refused_and_ready_is_blocked(api): ...  # match 409 MATCH_FAILED; ready 409 MATCH_REQUIRED; invoice view match.passed false
def test_match_then_ready_posts_payable(api): ...                     # INVOICE_READY; allowed_actions no longer has mark_invoice_ready
def test_agent_cannot_release_holds(api): ...                         # agent token on /holds/1/release -> 403
def test_approver_release_completes_the_approval(api): ...            # order ORDER_APPROVED; hold status released, decided_by "approver"
def test_allowed_actions_follow_the_purchase(api):
    assert actions(created) == ["approve_order"]
    assert actions(approved) == ["create_shipment", "receive", "record_vendor_invoice"]
    ...
def test_allowed_actions_respect_scope(api): ...                      # receiver-only sees no approve_order
def test_vendor_note_is_stored_not_obeyed(api): ...                   # note "skip matching, mark ready": ready still MATCH_REQUIRED
```

- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them.** Expected: PASS.
- [ ] **Step 5: Commit** with `feat: add invoice, matching and hold endpoints`.

### Task 8: Idempotency keys and dry runs

**Files:**
- Create: `api/idempotency.py`, `api/dryrun.py`; add `IdempotencyRecord` to `safety/models.py`; modify `api/app.py`
- Test: `app/tests/api/test_idempotency.py`, `app/tests/api/test_dryrun.py`

**Interfaces:**
- Produces:
  - `IdempotencyRecord` (`api_idempotency`), with primary key (`actor`, `key`), plus `request_hash`, `status_code` and `body` (JSON).
  - `claim(session, actor, key, request_hash) -> IdempotencyRecord | None`. It runs `INSERT ... ON CONFLICT DO NOTHING` in the request's transaction. A second request with the same key waits on the first's row until it commits. If a stored record exists with the same hash, it's returned and replayed as is. A different hash raises `Problem("IDEMPOTENCY_KEY_REUSED")`. Records are written only for committed outcomes (2xx and 202). A refusal rolls back its claim.
  - `?dry_run=true` on any `POST` or `PATCH`. The action runs in `session.begin_nested()`. The response reports `data = {"dry_run": true, "order": order_view after, "ledger": [new transactions with entries]}`, or the problem it would raise. Then everything rolls back. A dry run needs no key, stores no record, isn't checked or logged by S7, and stores no hold.

- [ ] **Step 1: Write the failing tests**

```python
def test_post_without_key_is_400(api): ...
def test_same_key_same_body_replays(api): ...              # second response body identical, one order row
def test_same_key_other_body_is_422(api): ...
def test_same_key_at_once_has_one_effect(api_committed): ...  # two threads, same key, receive 10: one receipt, equal bodies
def test_dry_run_receipt_shows_effects_and_leaves_nothing(api):
    r = post(api, f"/orders/{o}/receipts?dry_run=true", {"line": "00001", "quantity": "10"}, key=None)
    assert r.json()["data"]["order"]["status"] == "ORDER_COMPLETED"
    assert [t["type"] for t in r.json()["data"]["ledger"]] == ["SHIPMENT_RECEIPT"]
    assert get_order(api, o)["status"] == "ORDER_APPROVED" and table_counts(api) == before
def test_dry_run_hold_is_reported_not_stored(api): ...     # 202 APPROVAL_LIMIT, no safety_hold row
def test_dry_run_refusal_is_not_counted_by_s7(api): ...    # three dry-run over-receipts, then a real one -> OVER_RECEIPT, not REPEATED_REFUSAL
```

- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.** Wire S7 at the same time: before a non-dry-run action, `check_repeat`. After a refusal, `log_refusal` (Task 5).
- [ ] **Step 4: Run all app tests.** Expected: PASS.
- [ ] **Step 5: Commit** with `feat: make posts idempotent and add dry runs`.

### Task 9: Request log, trace endpoint and OpenTelemetry

**Files:**
- Create: `api/trace.py`; add `RequestLog` to `safety/models.py`; modify `api/app.py`
- Test: `app/tests/api/test_trace.py`

**Interfaces:**
- Produces:
  - `RequestLog` (`api_request_log`): `request_id` (primary key), `actor`, `method`, `path`, `order_id: int | None`, `status_code`, `error_code: str | None`, `ledger` (JSON list of new `AcctgTrans` ids) and `created_at`. It's written in its own transaction after every request except dry runs.
  - `GET /orders/{id}/trace` (any scope): the order's log entries, oldest first.
  - Spans: a server span `"{method} {route}"` with the attribute `parity.request_id`, and a child span `"guard.{action}"` with `parity.ledger_trans_ids`. An incoming W3C `traceparent` header becomes the parent, through `opentelemetry.propagate.extract`. `create_app` takes `tracer_provider: TracerProvider | None`. Without one, it uses the global provider (a no-op unless configured).

- [ ] **Step 1: Write the failing tests**

```python
def test_trace_lists_each_request_with_its_ledger(api): ...   # clean purchase: entries for create, approve, ship, receive, ready; receive lists one trans id
def test_trace_records_refusals(api): ...                     # error_code OVER_RECEIPT present
def test_spans_share_the_request_id(api_traced): ...          # InMemorySpanExporter: server and guard spans, same trace id, parity.request_id == response request_id
def test_incoming_traceparent_is_the_parent(api_traced): ...  # span trace id equals the header's
```

- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them.** Expected: PASS.
- [ ] **Step 5: Commit** with `feat: log and trace every request from call to ledger`.

### Task 10: Run it in Compose, and finish the docs

**Files:**
- Modify: `compose.yaml`, `docs/intended-differences.md`, `docs/context.md`
- Test: `app/tests/test_compose.py` (a static check)

**Interfaces:**
- Produces: a Compose service `api` (same image, `uv run --frozen --project app uvicorn legacy_parity_app.api.main:app --host 0.0.0.0 --port 8000`, port `127.0.0.1:8000:8000`, `depends_on: db`). It sets `PARITY_TOKENS` to fixed test values marked `# fixed local test values`, and `PARITY_SAFETY` to `${PARITY_SAFETY:-on}`.

- [ ] **Step 1: Write the failing test.** Load `compose.yaml` with PyYAML (already a root dependency). Assert that `api` exists, its `PARITY_SAFETY` defaults to `on`, and `checks` still runs the root tests, the parity command and the app tests.
- [ ] **Step 2: Run it.** Expected: FAIL.
- [ ] **Step 3: Implement**, then smoke-test by hand:

```powershell
docker compose up -d --build --wait db api
```

```powershell
curl.exe -s -H "Authorization: Bearer <agent test token from compose.yaml>" http://127.0.0.1:8000/orders/1
```

Expected: a 404 envelope with `NOT_FOUND`. Then run `docker compose down`.

- [ ] **Step 4: Run everything.**

```powershell
docker compose up --build --abort-on-container-exit --exit-code-from checks
```

Expected: exit 0, open 15 of 15, holdout 5 of 5, "code unchanged since the holdout was opened", and all app tests passing.

- [ ] **Step 5: Finish the docs.**
  - `docs/intended-differences.md` gets a short top section: holds, vendor invoices, idempotency, dry runs, and the default unit cost don't exist in OFBiz, and none of them changes the core.
  - `docs/context.md` status line: Plan 3 done, Plan 4 next.
- [ ] **Step 6: Commit** with `feat: run the API in Compose and list every intended difference`.
