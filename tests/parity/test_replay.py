import copy
from dataclasses import replace

import pytest

from legacy_parity.core import rules
from legacy_parity.core.service import Core
from legacy_parity.normalize import normalize
from legacy_parity.parity.compare import differences
from legacy_parity.parity.replay import replay
from legacy_parity.scenarios import Action, Line, Scenario


def scenario(*actions, product="GZ-1000"):
    return Scenario("90", "Made up", "test", False, (Line("00001", product, "10", "20"),), tuple(actions))


CREATE, APPROVE, SHIP = (Action(name, {}) for name in ("create_order", "approve_order", "create_shipment"))
READY = Action("set_invoice_status", {"invoice": "1", "status": "INVOICE_READY"})


def receive(quantity, cost="20"):
    return Action("receive", {"line": "00001", "qty": quantity, "cost": cost})


def test_events_have_the_shape_of_the_recorder(session, reference):
    [event] = replay(scenario(CREATE), session, reference)
    assert event == {
        "scenario": "90",
        "index": 0,
        "action": "create_order",
        "outcome": "ok",
        "state": {
            "order": {"statusId": "ORDER_CREATED", "grandTotal": "200.00"},
            "items": [
                {"orderItemSeqId": "00001", "quantity": "10.000000", "unitPrice": "20.000", "statusId": "ITEM_CREATED"}
            ],
            "shipments": [],
            "receipts": [],
            "inventory": [],
            "invoices": [],
        },
        "ledger": [],
    }


def test_whole_purchase(session, reference):
    events = replay(scenario(CREATE, APPROVE, SHIP, receive("10"), READY), session, reference)
    last = normalize(events)[-1]
    assert [e["outcome"] for e in events] == ["ok"] * 5
    assert last["state"]["receipts"][0]["shipmentId"] == "shipment#1"
    assert last["state"]["shipments"][0]["shipmentTypeId"] == "PURCHASE_SHIPMENT"
    assert last["state"]["invoices"][0]["invoiceTypeId"] == "PURCHASE_INVOICE"
    assert [t["acctgTransTypeId"] for t in last["ledger"]] == ["PURCHASE_INVOICE"]  # only what this step added
    assert last["ledger"][0]["isPosted"] == "Y"


def test_scenario_goes_on_after_a_refusal(session, reference):
    events = replay(scenario(CREATE, SHIP, receive("10")), session, reference)
    assert [e["outcome"] for e in events] == ["ok", "refused", "ok"]
    assert events[-1]["state"]["receipts"][0]["shipmentId"] is None


def test_missing_invoice_or_item_position_is_refused(session, reference):
    edit = Action("edit_invoice_item", {"invoice": "1", "item": "2", "price": "25"})
    events = replay(scenario(CREATE, APPROVE, SHIP, READY, receive("10"), edit), session, reference)
    assert [e["outcome"] for e in events] == ["ok", "ok", "ok", "refused", "ok", "refused"]


def test_not_recorded_is_never_a_match(session, reference):
    events = replay(scenario(CREATE, APPROVE, product="GZ-1005"), session, reference)
    assert [e["outcome"] for e in events] == ["not recorded", "refused"]
    assert events[0]["state"]["order"] is None and events[0]["state"]["items"] == []


def test_a_bug_in_the_core_is_not_a_refusal(session, reference, monkeypatch):
    monkeypatch.setattr(Core, "approve_order", lambda *_: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        replay(scenario(CREATE, APPROVE), session, reference)


def test_second_scenario_is_not_affected_by_the_first(session, reference):
    one = scenario(CREATE, APPROVE, SHIP, receive("10"), READY)
    alone = normalize(replay(one, session, reference))
    replay(scenario(CREATE, APPROVE, SHIP, receive("12"), READY), session, reference)
    assert normalize(replay(one, session, reference)) == alone


# Differences


@pytest.fixture
def steps(session, reference):
    return normalize(replay(scenario(CREATE, APPROVE, SHIP, receive("10"), READY), session, reference))


def test_no_difference(steps):
    assert differences(steps, copy.deepcopy(steps)) == []


def test_difference_names_step_and_path(steps):
    changed = copy.deepcopy(steps)
    changed[3]["state"]["items"][0]["quantity"] = "12"
    assert differences(steps, changed) == ["step 4 receive: state.items[0].quantity: expected '10', got '12'"]


def test_extra_ledger_entry_is_a_difference(steps):
    changed = copy.deepcopy(steps)
    changed[4]["ledger"][0]["entries"].append(dict(changed[4]["ledger"][0]["entries"][0]))
    [found] = differences(steps, changed)
    assert found.startswith("step 5 set_invoice_status: ledger[0].entries[2]: expected nothing")


def test_missing_step_is_a_difference(steps):
    [found] = differences(steps, steps[:-1])
    assert found.startswith("step 5") and "got nothing" in found


def test_other_outcome_is_a_difference(steps):
    changed = copy.deepcopy(steps)
    changed[1]["outcome"] = "not recorded"
    assert differences(steps, changed) == ["step 2 approve_order: outcome: expected 'ok', got 'not recorded'"]


def test_null_and_missing_field_are_different(steps):
    changed = copy.deepcopy(steps)
    entry = changed[4]["ledger"][0]["entries"][1]
    assert entry["glAccountTypeId"] is None
    del entry["glAccountTypeId"]
    assert len(differences(steps, changed)) == 1 == len(differences(changed, steps))


def test_switching_a_rule_off_is_possible(session, reference, monkeypatch):
    monkeypatch.setitem(rules.ALL, "R1", replace(rules.ALL["R1"], run=lambda *_: None))
    events = replay(scenario(CREATE, APPROVE, SHIP, receive("10")), session, reference)
    assert events[-1]["state"]["order"]["statusId"] == "ORDER_APPROVED"


def test_refused_second_shipment_receives_without_one(session, reference):
    # as the recorder does: the shipment id is whatever the last create_shipment returned, nothing if refused
    events = replay(scenario(CREATE, APPROVE, SHIP, receive("10"), SHIP, receive("1")), session, reference)
    assert [e["outcome"] for e in events] == ["ok", "ok", "ok", "ok", "refused", "ok"]  # nothing approved is left
    assert events[-1]["state"]["receipts"][-1]["shipmentId"] is None


def test_receiving_without_an_order_is_not_recorded(session, reference):
    # OFBiz would make a receipt without an order: not recorded
    events = replay(scenario(receive("10")), session, reference)
    assert [e["outcome"] for e in events] == ["not recorded"]
