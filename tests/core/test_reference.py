import json
from pathlib import Path

import pytest

from legacy_parity.core.reference import load_reference

RECORDED = Path(__file__).parents[2] / "recordings/reference.json"


def changed(tmp_path, change):
    data = json.loads(RECORDED.read_text(encoding="utf-8"))
    change(data)
    path = tmp_path / "reference.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_reference_from_recordings():
    r = load_reference(RECORDED)
    assert (r.order_scale, r.invoice_scale, r.invoice_qty_scale, r.ledger_scale) == (2, 4, 2, 4)
    assert r.gl_default["UNINVOICED_SHIP_RCPT"] == "214000" == r.invoice_item_gl["PINV_FPROD_ITEM"]
    assert r.allows("ORDER_CREATED", "ORDER_APPROVED") and not r.allows("ORDER_CREATED", "ORDER_COMPLETED")


def test_missing_setting_is_named(tmp_path):
    path = changed(tmp_path, lambda d: d["arithmetic"].pop("ledger.decimals"))
    with pytest.raises(ValueError, match=r"ledger\.decimals"):
        load_reference(path)


def test_missing_section_is_named(tmp_path):
    path = changed(tmp_path, lambda d: d.pop("invoiceItemType"))
    with pytest.raises(ValueError, match="invoiceItemType"):
        load_reference(path)


@pytest.mark.parametrize("name", ["ledger.rounding", "invoice.rounding", "order.rounding"])
def test_other_rounding_rejected(tmp_path, name):
    path = changed(tmp_path, lambda d: d["arithmetic"].update({name: "HalfEven"}))
    with pytest.raises(ValueError, match=name):
        load_reference(path)


def test_company_mapping_wins_over_the_item_type_default(tmp_path):
    row = {"invoiceItemTypeId": "PINV_FPROD_ITEM", "glAccountId": "515000"}
    path = changed(tmp_path, lambda d: d["invoiceItemTypeGlAccount"].append(row))
    assert load_reference(path).invoice_item_gl["PINV_FPROD_ITEM"] == "515000"
