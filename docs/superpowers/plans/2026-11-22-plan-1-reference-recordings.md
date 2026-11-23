# Plan 1: Reference Recordings Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Record 20 purchase scenarios from OFBiz, three times each, and commit the stable results as the reference the rebuild is compared with.

**Architecture:** Scenarios are YAML. Python turns them into JSON for a Groovy recorder that runs inside OFBiz's test harness in Docker and writes raw JSON lines. Python normalizes three passes, keeps scenarios whose passes agree, and seals the five holdout scenarios.

**Tech Stack:** Python 3.13, uv, pytest, PyYAML; Docker; OFBiz at a pinned commit on `gradle:9.8.2-jdk17`, Groovy.

**Spec:** `docs/superpowers/specs/2026-11-22-p2p-parity-design.md` (sections 1, 2 and the trace in 3). Evidence: `docs/spike-results.md`.

**Later plans, written when the one before is done:** 2 core and parity harness, 3 safety layer and API, 4 agent, evals and README. The core's variance and shipment rules depend on what Task 6 finds.

## Global Constraints

- OFBiz commit: `ed7d8095d378beb8f81285f69e8890bb8bc1fd74`. All OFBiz calls run as user `system`.
- Base order: 10 x GZ-1000 at $20, DemoSupplier to Company, facility `WebStoreWarehouse`, with a shipment. Second product: GZ-2644.
- Money and quantities are decimal strings in JSON, never floats. Compare by value (`20.000` equals `20`).
- OFBiz arithmetic settings seen in source: ledger 4 decimals HalfUp, purchase invoice 4, order 2. Record them, don't assume them.
- Holdout ids: `03`, `08`, `11`, `13`, `17`. Nobody reads their results before the core is frozen. No script prints them.
- No OFBiz source is copied into the repo. Docker run limit 4 GB.
- Work on branch `feat/recordings`. Never push. Everything in `spike/` stays throwaway and unimported.
- Time box: done by 2026-11-29. Late: drop 14, 15, 16 first.

## Review Focus

1. The OFBiz run stops partway: the missing scenario is reported by id, never treated as stable. (Task 3)
2. A misspelled action or missing field in a YAML file: an error naming the file and field, before Docker starts. (Task 1)
3. Ledger entries come back in a different order between passes: still equal. (Task 2)
4. Scale differs (`20.000` and `20.00`): still equal, while `20.00` and `20.01` aren't. (Task 2)
5. Windows line endings in `run.sh` break the container: forced to LF. (Task 4)

## File Structure

| File | Responsibility |
|---|---|
| `pyproject.toml`, `.python-version`, `.gitattributes` | Package `legacy_parity`, tools, LF for `*.sh` and `*.groovy` |
| `scenarios/NN-name.yaml` | One scenario each |
| `src/legacy_parity/scenarios.py` | Load, validate, export for the recorder |
| `src/legacy_parity/normalize.py` | Raw events to comparable steps |
| `src/legacy_parity/recordings.py` | Stability check, files, holdout seal |
| `src/legacy_parity/record.py` | Command line: build, run three passes, write |
| `recorder/Dockerfile`, `run.sh`, `OrderTest.xml`, `ParityRecorder.groovy` | OFBiz image and recorder |
| `recordings/ofbiz/*.json`, `recordings/holdout/*.sealed`, `recordings/reference.json` | Output |

---

### Task 1: Scenarios

**Files:** Create `pyproject.toml`, `.python-version`, `.gitattributes`, `src/legacy_parity/__init__.py`, `src/legacy_parity/scenarios.py`, `scenarios/*.yaml` (20). Test: `tests/test_scenarios.py`.

**Interfaces — Produces:**

```python
class ScenarioError(ValueError): ...
@dataclass(frozen=True)
class Line:   seq: str; product: str; qty: str; price: str
@dataclass(frozen=True)
class Action: do: str; args: dict[str, str]
@dataclass(frozen=True)
class Scenario: id: str; title: str; group: str; holdout: bool; lines: tuple[Line, ...]; actions: tuple[Action, ...]
def load_scenarios(directory: Path) -> list[Scenario]            # sorted by id
def to_recorder_json(scenarios: list[Scenario], reverse: bool) -> str
```

Allowed actions and their args: `create_order` (none), `approve_order` (none), `create_shipment` (none), `receive` (`line`, `qty`, optional `cost`, default the line's price), `edit_invoice_item` (`invoice`, `item`, `price`), `set_invoice_status` (`invoice`, `status`). `invoice` and `item` are 1-based positions by creation.

Scenario content (after `create_order, approve_order, create_shipment`, unless stated; "ready" means `set_invoice_status` to `INVOICE_READY` for invoice 1):

| id | Actions |
|---|---|
| 01 | receive 10; ready |
| 02 | receive 4; receive 6; ready |
| 03 | receive 3; receive 3; receive 4; ready |
| 04 | receive 4 |
| 05 | no shipment: receive 10 |
| 06 | receive 12; ready |
| 07 | receive 6; receive 6; ready |
| 08 | no shipment: receive 12 |
| 09 | receive 10 cost 25; ready |
| 10 | receive 10 cost 18; ready |
| 11 | receive 5; receive 5 cost 25; ready |
| 12 | receive 10; edit invoice 1 item 1 to 25; ready |
| 13 | receive 10; edit invoice 1 item 1 to 18; ready |
| 14 | second line 5 x GZ-2644 at 30: receive line 1 10; line 2 5; ready |
| 15 | second line 5 x GZ-2644 at 30: receive line 1 10; line 2 2 |
| 16 | line 3 x GZ-1000 at 33.333: receive 3; ready |
| 17 | line 3 x GZ-1000 at 33.333: receive 1 |
| 18 | create_order, create_shipment, receive 10 (no approval) |
| 19 | receive 10; ready; ready |
| 20 | receive 0 |

- [ ] **Step 1: Write the failing tests**

```python
def test_loads_twenty_with_expected_holdout():
    s = load_scenarios(Path("scenarios"))
    assert [x.id for x in s] == [f"{i:02d}" for i in range(1, 21)]
    assert {x.id for x in s if x.holdout} == {"03", "08", "11", "13", "17"}

def test_unknown_action_names_file_and_action(tmp_path):
    (tmp_path / "01-x.yaml").write_text(BASE.replace("receive", "recieve"))
    with pytest.raises(ScenarioError, match=r"01-x\.yaml.*recieve"):
        load_scenarios(tmp_path)

def test_missing_qty_names_field(tmp_path):      # receive without qty
    ...  # match=r"01-x\.yaml.*qty"

def test_float_qty_rejected(tmp_path):           # qty: 10.5 unquoted
    ...  # match=r"01-x\.yaml.*quoted"

def test_receive_cost_defaults_to_line_price():
    assert by_id("01").actions[3].args["cost"] == "20"

def test_reverse_order():
    ids = [x["id"] for x in json.loads(to_recorder_json(load_scenarios(Path("scenarios")), reverse=True))]
    assert ids[0] == "20" and ids[-1] == "01"
```

`BASE` is a minimal valid scenario with one `receive`. The three `...` bodies follow the pattern of the test above them, with the `match` given.

- [ ] **Step 2:** Run `uv run pytest tests/test_scenarios.py -v`. Expected: FAIL, module not found.
- [ ] **Step 3:** Implement `scenarios.py` and write the 20 YAML files.
- [ ] **Step 4:** Run again. Expected: PASS.
- [ ] **Step 5:** Commit `feat: add purchase scenarios and loader`.

---

### Task 2: Normalization

**Files:** Create `src/legacy_parity/normalize.py`. Test: `tests/test_normalize.py`.

**Interfaces — Produces:** `def normalize(events: list[dict]) -> list[dict]` for one scenario and one pass.

Raw event (written by Task 4):

```json
{"scenario": "01", "index": 3, "action": "receive", "outcome": "ok",
 "state": {"order": {"statusId": "...", "grandTotal": "200.00"},
   "items": [{"orderItemSeqId": "00001", "quantity": "10.000000", "unitPrice": "20.000", "statusId": "..."}],
   "shipments": [{"shipmentId": "10010", "shipmentTypeId": "...", "statusId": "...", "items": [{"shipmentItemSeqId": "00001", "quantity": "10"}]}],
   "receipts": [{"receiptId": "...", "shipmentId": "...", "orderItemSeqId": "00001", "quantityAccepted": "10", "quantityRejected": "0"}],
   "inventory": [{"inventoryItemId": "...", "quantityOnHandTotal": "10", "unitCost": "20"}],
   "invoices": [{"invoiceId": "...", "invoiceTypeId": "...", "statusId": "...", "items": [{"invoiceItemSeqId": "00001", "invoiceItemTypeId": "...", "quantity": "10", "amount": "20"}]}]},
 "ledger": [{"acctgTransTypeId": "...", "isPosted": "Y", "entries": [{"debitCreditFlag": "D", "glAccountTypeId": null, "glAccountId": "214000", "amount": "200.00"}]}]}
```

Rules: `shipmentId`, `receiptId`, `inventoryItemId`, `invoiceId` become `shipment#1` and so on, by first appearance across the scenario, also where one refers to another. Decimal strings become `format(Decimal(x).normalize(), "f")`. Lists sort by their sequence or ordinal. Ledger entries sort by (flag, account id, account type or "", amount), and transactions by (type, entries). Only the fields above are kept. A `refused` event keeps `outcome` and `state`, with no message.

- [ ] **Step 1: Write the failing tests**

```python
def test_scale_ignored_value_kept():
    assert norm_amount("20.000") == norm_amount("20.00") == "20"
    assert norm_amount("20.00") != norm_amount("20.01")
    assert norm_amount("100") == "100"                      # not 1E+2

def test_ids_become_ordinals_and_references_follow():
    a = normalize(events(shipment="10010", invoice="10010"))
    b = normalize(events(shipment="10044", invoice="10031"))
    assert a == b
    assert a[0]["state"]["receipts"][0]["shipmentId"] == "shipment#1"

def test_ledger_entry_order_ignored():
    assert normalize(events(entries=[D, C])) == normalize(events(entries=[C, D]))

def test_different_account_is_a_difference():
    assert normalize(events(account="214000")) != normalize(events(account="516100"))

def test_unknown_fields_dropped():
    assert "lastUpdatedStamp" not in json.dumps(normalize(events(extra="lastUpdatedStamp")))
```

`norm_amount(s: str) -> str` is a public helper in `normalize.py`. `events(...)` is a test helper returning the raw event above with the given values.

- [ ] **Step 2:** Run `uv run pytest tests/test_normalize.py -v`. Expected: FAIL, module not found.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run again. Expected: PASS.
- [ ] **Step 5:** Commit `feat: normalize OFBiz captures for comparison`.

---

### Task 3: Stability check, files and holdout seal

**Files:** Create `src/legacy_parity/recordings.py`. Test: `tests/test_recordings.py`.

**Interfaces — Consumes:** `normalize`, `Scenario`. **Produces:**

```python
class HoldoutSealed(RuntimeError): ...
@dataclass(frozen=True)
class Result: stable: dict[str, list[dict]]; unstable: list[str]; missing: list[str]
def check(scenarios: list[Scenario], passes: list[list[dict]]) -> Result   # raw events per pass
def write(root: Path, scenarios: list[Scenario], result: Result, header: dict) -> None
def load(root: Path, holdout: bool = False) -> dict[str, list[dict]]
```

A scenario is `missing` if any pass has fewer events than it has actions, and then it's neither stable nor unstable. `write` puts non-holdout scenarios in `root/ofbiz/<id>.json` (header plus steps, sorted keys, 2-space indent) and holdout ones in `root/holdout/<id>.sealed` (base64 of gzip of the same JSON). The seal guards against reading by accident; it isn't security. `load(holdout=True)` returns only holdout scenarios and raises `HoldoutSealed` unless `root/HOLDOUT_OPENED` exists.

- [ ] **Step 1: Write the failing tests**

```python
def test_three_equal_passes_are_stable():
    assert check([S1], [P, P, P]).stable.keys() == {"01"}

def test_one_different_pass_is_unstable():
    r = check([S1], [P, P, P_OTHER_AMOUNT])
    assert r.unstable == ["01"] and "01" not in r.stable

def test_truncated_pass_is_missing_not_stable():
    r = check([S1], [P, P, P[:-1]])
    assert r.missing == ["01"] and r.stable == {} and r.unstable == []

def test_holdout_is_not_readable_as_text(tmp_path):
    write(tmp_path, [S3], check([S3], [P3] * 3), HEADER)
    assert not (tmp_path / "ofbiz" / "03.json").exists()
    assert "ORDER_" not in (tmp_path / "holdout" / "03.sealed").read_text()

def test_holdout_needs_the_marker(tmp_path):
    write(tmp_path, [S3], check([S3], [P3] * 3), HEADER)
    with pytest.raises(HoldoutSealed): load(tmp_path, holdout=True)
    (tmp_path / "HOLDOUT_OPENED").touch()
    assert load(tmp_path, holdout=True).keys() == {"03"}
```

- [ ] **Step 2:** Run `uv run pytest tests/test_recordings.py -v`. Expected: FAIL, module not found.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run again. Expected: PASS.
- [ ] **Step 5:** Commit `feat: check recordings for stability and seal the holdout`.

---

### Task 4: OFBiz image and recorder

**Files:** Create `recorder/Dockerfile`, `recorder/run.sh`, `recorder/OrderTest.xml`, `recorder/ParityRecorder.groovy`, `src/legacy_parity/record.py`. Test: `tests/test_record.py`.

**Interfaces — Consumes:** `load_scenarios`, `to_recorder_json`, `check`, `write`. **Produces:** `uv run python -m legacy_parity.record [--only 01,02] [--passes 3] [--no-write]`; container contract below.

- `Dockerfile`: from `gradle:9.8.2-jdk17`, fetch the pinned commit of `https://github.com/apache/ofbiz-framework.git` at depth 1, check `git rev-parse HEAD`, run `gradle --no-daemon loadAll`. Loading in a layer gives every run the same clean database. Tag `legacyparity-ofbiz:ed7d8095`.
- `run.sh`: copies `/recorder/ParityRecorder.groovy` to `applications/order/src/test/groovy/org/apache/ofbiz/order/test/` and `/recorder/OrderTest.xml` to `applications/order/testdef/`, then runs `gradle --no-daemon --offline "ofbiz --test component=order --test suitename=ordertests"`. Reads `/io/scenarios.json`, writes `/io/raw.jsonl` and `/io/reference.json`. Exits non-zero if the build fails.
- `ParityRecorder.groovy`: start from the service calls in `spike/P2PSpikeTest.groovy`, rewritten. Helper methods aren't named `call` and aren't private (both broke the spike inside closures). Action to service:

| Action | Service |
|---|---|
| `create_order` | `storeOrder`, with one ship group and one `OrderItemShipGroupAssoc` per line |
| `approve_order` | `changeOrderStatus` to `ORDER_APPROVED`, `setItemStatus: 'Y'` |
| `create_shipment` | `quickReceivePurchaseOrder`; keep the first shipment id |
| `receive` | `receiveInventoryProduct` as in the spike, plus `shipmentId` when there is one |
| `edit_invoice_item` | `updateInvoiceItem` |
| `set_invoice_status` | `setInvoiceStatus` |

  An error result, an exception, or a missing invoice position gives `outcome: "refused"`. The scenario continues. Invoices are found through `OrderItemBilling`. New ledger transactions are those whose id wasn't seen before the action, and every `AcctgTrans` type counts.
- `reference.json`: arithmetic properties (`ledger.*`, `invoice.*`, `order.*`), all `StatusValidChange` rows for ids starting `ORDER_`, `ITEM_`, `INVOICE_`, `PURCH_SHIP_`, and Company's `GlAccountTypeDefault` rows and `PartyAcctgPreference`.
- `record.py`: validates scenarios, builds the image if absent, runs pass 1 forward, 2 reversed, 3 forward, each in a new `--rm --memory 4g --network none` container with a temp `/io` folder under `build/`, then `check` and `write`. Deletes the temp folders after `check`, unless `--only` was given, and `--only` refuses holdout ids. If an offline Gradle run turns out to need the network, drop `--network none` and note it in `recorder/run.sh`. Prints counts, plus ids of unstable and missing scenarios, and no result values. Exit 1 if any are unstable or missing.

- [ ] **Step 1: Write the failing tests** (Docker replaced by a fake runner passed as `main(argv, runner=...)`)

```python
def test_pass_order_is_forward_reverse_forward():
    assert fake.first_ids == ["01", "20", "01"]

def test_bad_scenario_stops_before_docker(tmp_path):
    assert main(["--scenarios", str(bad_dir)], runner=fake) == 2
    assert fake.calls == 0

def test_missing_scenario_exits_1_and_is_named(capsys):
    assert main(["--no-write"], runner=FakeDropping("07")) == 1
    assert "07" in capsys.readouterr().out

def test_no_values_printed(capsys):
    main(["--no-write"], runner=fake)
    assert "ORDER_COMPLETED" not in capsys.readouterr().out

def test_only_refuses_holdout():
    assert main(["--only", "03"], runner=fake) == 2

def test_shell_and_groovy_are_lf():
    for p in ("recorder/run.sh", "recorder/ParityRecorder.groovy"):
        assert b"\r\n" not in Path(p).read_bytes()
```

- [ ] **Step 2:** Run `uv run pytest tests/test_record.py -v`. Expected: FAIL.
- [ ] **Step 3:** Implement `record.py`, then the `recorder/` files.
- [ ] **Step 4:** Run the tests again. Expected: PASS.
- [ ] **Step 5:** Run `uv run python -m legacy_parity.record --only 01,06 --passes 1 --no-write`. Expected: image builds (about 11 minutes the first time), `2 captured`, exit 0. In `build/`, scenario 01 ends with `INVOICE_READY` and scenario 06 has item quantity 12, as in the spike. A difference from the spike stops the task until it's explained.
- [ ] **Step 6:** Commit `feat: record purchase scenarios from OFBiz`.

---

### Task 5: Record and commit the reference

**Files:** Create `recordings/**`. Modify `docs/spike-results.md`. Test: `tests/test_committed_recordings.py`.

- [ ] **Step 1: Write the failing test**

```python
def test_committed_set_matches_scenarios():
    s = load_scenarios(Path("scenarios"))
    assert set(load(Path("recordings"))) == {x.id for x in s if not x.holdout}
    assert {p.stem for p in Path("recordings/holdout").glob("*.sealed")} == {x.id for x in s if x.holdout}
    assert not Path("recordings/HOLDOUT_OPENED").exists()

def test_every_recorded_transaction_balances():
    for steps in load(Path("recordings")).values():
        for t in (t for step in steps for t in step["ledger"]):
            d = sum(Decimal(e["amount"]) for e in t["entries"] if e["debitCreditFlag"] == "D")
            c = sum(Decimal(e["amount"]) for e in t["entries"] if e["debitCreditFlag"] == "C")
            assert d == c
```

- [ ] **Step 2:** Run it. Expected: FAIL, nothing recorded.
- [ ] **Step 3:** Run `uv run python -m legacy_parity.record`. Expected: `20 stable, 0 unstable, 0 missing`.
- [ ] **Step 4:** If any are unstable, find which field differs between passes. A run-order effect (for example average cost carried between scenarios) gets one container per scenario. Anything else is written in `docs/spike-results.md` and the scenario is left out until explained. Don't delete the differing field to make it pass.
- [ ] **Step 5:** Run the test. Expected: PASS. If a transaction doesn't balance, keep the recording, list it in `docs/spike-results.md`, and mark that assertion `xfail` with the id.
- [ ] **Step 6:** Commit `feat: add OFBiz reference recordings`.

---

### Task 6: Trace the two unexplained behaviors

**Files:** Modify `docs/spike-results.md` ("Not explained yet" becomes "Explained"). Scratch work stays in `build/`.

- [ ] **Step 1: Variance account.** Find the code that turns `PURCHASE_PRICE_VAR` into a GL account (`getGlAccountFromAccountType` and its callers). Then run scenario 12 once in a scratch container after adding a `GlAccountTypeDefault` for Company that maps `PURCHASE_PRICE_VAR` to an account other than 214000. Expected: the variance either moves (configuration or fallback) or doesn't (the code overrides it). Write which, with file and line.
- [ ] **Step 2: Over-receipt shipment.** In the recording of scenario 06, compare `ShipmentItem.quantity` with accepted quantity. Then read the rule order for `createShipmentReceipt` and `receiveInventoryProduct` in `secas_shipment.xml` and `secas.xml`, and check the container log for the order they ran in. Write why the shipment isn't marked received, with file and line.
- [ ] **Step 3:** If either can't be settled in two hours, write what was tried and mark it "reproduced, not explained". The core then copies the recorded result and says so.
- [ ] **Step 4:** Commit `docs: explain variance account and over-receipt shipment`.
- [ ] **Step 5:** Remove the throwaway spike: `git rm -r spike` if committed, else delete the folder, and `docker volume rm legacyparity-spike`. Ask the owner first.
