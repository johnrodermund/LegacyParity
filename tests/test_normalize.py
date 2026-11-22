import copy
import json

import pytest

from legacy_parity.normalize import norm_amount, normalize

D = {"debitCreditFlag": "D", "glAccountTypeId": "INVENTORY_ACCOUNT", "glAccountId": "140000", "amount": "200.00"}
C = {"debitCreditFlag": "C", "glAccountTypeId": None, "glAccountId": "214000", "amount": "200.00"}


def transaction(type_="SHIPMENT_RCPT_ATX", posted="Y", entries=(D, C)):
    return {"acctgTransTypeId": type_, "isPosted": posted, "entries": [dict(e) for e in entries]}


def shipment(id_):
    return {
        "shipmentId": id_,
        "shipmentTypeId": "PURCHASE_SHIPMENT",
        "statusId": "PURCH_SHIP_SHIPPED",
        "items": [{"shipmentItemSeqId": "00001", "quantity": "10"}],
    }


def receipt(id_, shipment_id, accepted="10"):
    return {
        "receiptId": id_,
        "shipmentId": shipment_id,
        "orderItemSeqId": "00001",
        "quantityAccepted": accepted,
        "quantityRejected": "0",
    }


def inventory(id_, on_hand="10"):
    return {"inventoryItemId": id_, "quantityOnHandTotal": on_hand, "unitCost": "20"}


def invoice(id_, quantity="10"):
    return {
        "invoiceId": id_,
        "invoiceTypeId": "PURCHASE_INVOICE",
        "statusId": "INVOICE_IN_PROCESS",
        "items": [
            {"invoiceItemSeqId": "00001", "invoiceItemTypeId": "PINV_FPROD_ITEM", "quantity": quantity, "amount": "20"}
        ],
    }


def event(index=3, outcome="ok", shipments=(), receipts=(), inventories=(), invoices=(), ledger=()):
    return {
        "scenario": "01",
        "index": index,
        "action": "receive",
        "outcome": outcome,
        "state": {
            "order": {"statusId": "ORDER_COMPLETED", "grandTotal": "200.00"},
            "items": [
                {"orderItemSeqId": "00001", "quantity": "10.000000", "unitPrice": "20.000", "statusId": "ITEM_COMPLETED"}
            ],
            "shipments": list(shipments),
            "receipts": list(receipts),
            "inventory": list(inventories),
            "invoices": list(invoices),
        },
        "ledger": list(ledger),
    }


def events(shipment_id="10010", invoice_id="10010", entries=(D, C), account=None):
    """One full event, with the given values."""
    if account:
        entries = [D, C | {"glAccountId": account}]
    return [
        event(
            shipments=[shipment(shipment_id)],
            receipts=[receipt("10020", shipment_id)],
            inventories=[inventory("10030")],
            invoices=[invoice(invoice_id)],
            ledger=[transaction(entries=entries)],
        )
    ]


def test_scale_ignored_value_kept():
    assert norm_amount("20.000") == norm_amount("20.00") == "20"
    assert norm_amount("20.00") != norm_amount("20.01")
    assert norm_amount("100") == "100"  # not 1E+2


@pytest.mark.parametrize("zero", ["0", "0.000000", "-0.00", "0E+3"])
def test_every_zero_is_the_same(zero):
    assert norm_amount(zero) == "0"


def test_float_amount_rejected():
    with pytest.raises(TypeError, match="20.1"):
        norm_amount(20.1)


def test_ids_become_ordinals_and_references_follow():
    a = normalize(events(shipment_id="10010", invoice_id="10010"))
    b = normalize(events(shipment_id="10044", invoice_id="10031"))
    assert a == b
    assert a[0]["state"]["receipts"][0]["shipmentId"] == "shipment#1"


def test_whole_event():
    assert normalize(events()) == [
        {
            "scenario": "01",
            "index": 3,
            "action": "receive",
            "outcome": "ok",
            "state": {
                "order": {"statusId": "ORDER_COMPLETED", "grandTotal": "200"},
                "items": [
                    {"orderItemSeqId": "00001", "quantity": "10", "unitPrice": "20", "statusId": "ITEM_COMPLETED"}
                ],
                "shipments": [
                    {
                        "shipmentId": "shipment#1",
                        "shipmentTypeId": "PURCHASE_SHIPMENT",
                        "statusId": "PURCH_SHIP_SHIPPED",
                        "items": [{"shipmentItemSeqId": "00001", "quantity": "10"}],
                    }
                ],
                "receipts": [
                    {
                        "receiptId": "receipt#1",
                        "shipmentId": "shipment#1",
                        "orderItemSeqId": "00001",
                        "quantityAccepted": "10",
                        "quantityRejected": "0",
                    }
                ],
                "inventory": [{"inventoryItemId": "inventory#1", "quantityOnHandTotal": "10", "unitCost": "20"}],
                "invoices": [
                    {
                        "invoiceId": "invoice#1",
                        "invoiceTypeId": "PURCHASE_INVOICE",
                        "statusId": "INVOICE_IN_PROCESS",
                        "items": [
                            {
                                "invoiceItemSeqId": "00001",
                                "invoiceItemTypeId": "PINV_FPROD_ITEM",
                                "quantity": "10",
                                "amount": "20",
                            }
                        ],
                    }
                ],
            },
            "ledger": [
                {
                    "acctgTransTypeId": "SHIPMENT_RCPT_ATX",
                    "isPosted": "Y",
                    "entries": [
                        {"debitCreditFlag": "C", "glAccountTypeId": None, "glAccountId": "214000", "amount": "200"},
                        {
                            "debitCreditFlag": "D",
                            "glAccountTypeId": "INVENTORY_ACCOUNT",
                            "glAccountId": "140000",
                            "amount": "200",
                        },
                    ],
                }
            ],
        }
    ]


def test_ids_new_in_one_event_count_by_creation_not_row_order():
    rows = [receipt("10000", None, accepted="6"), receipt("9999", None, accepted="4")]
    got = normalize([event(receipts=rows)])[0]["state"]["receipts"]
    assert [(r["receiptId"], r["quantityAccepted"]) for r in got] == [("receipt#1", "4"), ("receipt#2", "6")]
    assert normalize([event(receipts=rows)]) == normalize([event(receipts=rows[::-1])])


def test_ordinals_hold_across_events():
    first = event(index=3, receipts=[receipt("10021", None, accepted="4")])
    second = event(index=4, receipts=[receipt("10020", None, accepted="6"), receipt("10021", None, accepted="4")])
    got = normalize([first, second])[1]["state"]["receipts"]
    assert [(r["receiptId"], r["quantityAccepted"]) for r in got] == [("receipt#1", "4"), ("receipt#2", "6")]


def test_tenth_row_sorts_after_second():
    rows = [inventory(str(10000 + i), on_hand=str(i)) for i in range(1, 12)]
    got = normalize([event(inventories=rows)])[0]["state"]["inventory"]
    assert [r["quantityOnHandTotal"] for r in got] == [str(i) for i in range(1, 12)]


def test_row_order_inside_lists_ignored():
    a, b = event(), event()
    line = a["state"]["items"][0]
    a["state"]["items"] = [line, line | {"orderItemSeqId": "00002"}]
    b["state"]["items"] = [line | {"orderItemSeqId": "00002"}, line]
    for e, step in ((a, 1), (b, -1)):
        ship, inv = shipment("10010"), invoice("10010")
        ship["items"] = (ship["items"] + [{"shipmentItemSeqId": "00002", "quantity": "5"}])[::step]
        inv["items"] = (inv["items"] + [inv["items"][0] | {"invoiceItemSeqId": "00002"}])[::step]
        e["state"] |= {"shipments": [ship], "invoices": [inv]}
    assert normalize([a]) == normalize([b])


def test_receipt_without_shipment_and_null_quantity_stay_null():
    state = normalize([event(receipts=[receipt("10020", None)], invoices=[invoice("10010", quantity=None)])])[0]["state"]
    assert state["receipts"][0]["shipmentId"] is None
    assert state["invoices"][0]["items"][0]["quantity"] is None


def test_receipt_on_an_unlisted_shipment_is_still_numbered():
    got = normalize([event(shipments=[shipment("10011")], receipts=[receipt("10020", "10010")])])[0]["state"]
    assert got["receipts"][0]["shipmentId"] == "shipment#1"
    assert got["shipments"][0]["shipmentId"] == "shipment#2"


def test_ledger_entry_order_ignored():
    assert normalize(events(entries=[D, C])) == normalize(events(entries=[C, D]))


def test_entries_differing_only_by_amount_or_type_sort_the_same():
    other = [C | {"amount": "50"}, C | {"glAccountTypeId": "PURCHASE_PRICE_VAR"}]
    assert normalize(events(entries=[D, C, *other])) == normalize(events(entries=[*other[::-1], C, D]))


def test_transaction_order_ignored():
    a = transaction()
    b = transaction(type_="PURCHASE_INVOICE")
    c = transaction(entries=[D | {"amount": "80"}, C | {"amount": "80"}])
    d = transaction(posted="N")
    assert normalize([event(ledger=[a, b, c, d])]) == normalize([event(ledger=[d, c, b, a])])


def test_repeated_entry_is_not_collapsed():
    assert normalize(events(entries=[D, C])) != normalize(events(entries=[D, D, C]))


def test_different_account_is_a_difference():
    assert normalize(events(account="214000")) != normalize(events(account="516100"))


def test_unposted_transaction_is_a_difference():
    assert normalize([event(ledger=[transaction()])]) != normalize([event(ledger=[transaction(posted="N")])])


def test_unknown_fields_dropped():
    raw = events()
    state = raw[0]["state"]
    rows = [raw[0], state, state["order"], state["items"][0], state["shipments"][0], state["shipments"][0]["items"][0]]
    rows += [state["receipts"][0], state["inventory"][0], state["invoices"][0], state["invoices"][0]["items"][0]]
    rows += [raw[0]["ledger"][0], raw[0]["ledger"][0]["entries"][0]]
    for row in rows:
        row["lastUpdatedStamp"] = "2026-11-22 10:00:00"
    assert normalize(raw) == normalize(events())
    assert "lastUpdatedStamp" not in json.dumps(normalize(raw))


def test_missing_field_is_an_error_not_a_match():
    raw = events()
    del raw[0]["state"]["items"][0]["unitPrice"]
    with pytest.raises(KeyError, match="unitPrice"):
        normalize(raw)


def test_refused_keeps_state_and_ledger_without_message():
    raw = event(outcome="refused", ledger=[transaction()]) | {"message": "Order not approved"}
    got = normalize([raw])[0]
    assert got["outcome"] == "refused"
    assert got["state"]["order"] == {"statusId": "ORDER_COMPLETED", "grandTotal": "200"}
    assert len(got["ledger"]) == 1
    assert "message" not in got


def test_refused_order_creation_has_no_order():
    raw = event(index=0, outcome="refused")
    raw["state"] |= {"order": None, "items": []}
    assert normalize([raw])[0]["state"]["order"] is None


def test_input_is_not_changed():
    raw = events()
    before = copy.deepcopy(raw)
    normalize(raw)
    assert raw == before
