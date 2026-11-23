import json
from pathlib import Path

import pytest

from legacy_parity.scenarios import ScenarioError, input_hash, load_scenarios, to_recorder_json

SCENARIOS = Path(__file__).parent.parent / "scenarios"

BASE = """\
id: "01"
title: Minimal
group: basics
holdout: false
lines:
  - {seq: "00001", product: GZ-1000, qty: "10", price: "20"}
actions:
  - do: create_order
  - do: receive
    line: "00001"
    qty: "10"
"""


def by_id(scenario_id):
    return {s.id: s for s in load_scenarios(SCENARIOS)}[scenario_id]


def load_text(directory, text, name="01-x.yaml"):
    (directory / name).write_text(text, encoding="utf-8")
    return load_scenarios(directory)


def test_loads_twenty_with_expected_holdout():
    s = load_scenarios(SCENARIOS)
    assert [x.id for x in s] == [f"{i:02d}" for i in range(1, 21)]
    assert {x.id for x in s if x.holdout} == {"03", "08", "11", "13", "17"}


def test_unknown_action_names_file_and_action(tmp_path):
    with pytest.raises(ScenarioError, match=r"01-x\.yaml.*recieve"):
        load_text(tmp_path, BASE.replace("receive", "recieve"))


def test_missing_qty_names_field(tmp_path):
    with pytest.raises(ScenarioError, match=r"01-x\.yaml.*qty"):
        load_text(tmp_path, BASE.replace('    qty: "10"\n', ""))


def test_float_qty_rejected(tmp_path):
    with pytest.raises(ScenarioError, match=r"01-x\.yaml.*qty.*quoted"):
        load_text(tmp_path, BASE.replace('    qty: "10"', "    qty: 10.5"))


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        pytest.param('id: "01"\n', "", "id", id="missing id"),
        pytest.param('id: "01"', "id: 01", "id.*quoted", id="unquoted id"),
        pytest.param('id: "01"', 'id: "02"', "02", id="id differs from file name"),
        pytest.param("holdout: false", 'holdout: "false"', "holdout", id="holdout not a boolean"),
        pytest.param("group: basics", "gruop: basics", "gruop", id="misspelled top-level field"),
        pytest.param(', price: "20"', "", "price", id="line without price"),
        pytest.param('price: "20"', 'price: "20,5"', "price", id="price not a decimal"),
        pytest.param('seq: "00001"', "seq: 00001", "seq.*quoted", id="unquoted seq"),
        pytest.param('    qty: "10"', '    qty: "-1"', "qty", id="negative quantity"),
        pytest.param('    line: "00001"', '    line: "00002"', "00002", id="receive on an unknown line"),
        pytest.param('    qty: "10"', '    qty: "10"\n    cots: "25"', "cots", id="misspelled argument"),
        pytest.param('    qty: "10"', '    qty: "10"\n    cost: 25', "cost.*quoted", id="unquoted cost"),
        pytest.param("actions:", "actions: [", "YAML", id="YAML syntax error"),
        pytest.param(BASE, "- just a list\n", "mapping", id="not a mapping"),
        pytest.param("product: GZ-1000", "product: GZ-100", "product.*GZ-100", id="misspelled product"),
        pytest.param('seq: "00001"', 'seq: "1"', "seq.*five digits", id="seq not five digits"),
        pytest.param("holdout: false", "holdout: true\nholdout: false", "holdout.*twice", id="repeated top-level key"),
        pytest.param('    qty: "10"', '    qty: "10"\n    qty: "11"', "qty.*twice", id="repeated argument"),
        pytest.param("title: Minimal", 'title: ""', "title is empty", id="empty text"),
        pytest.param(BASE[BASE.index("actions:") :], "actions: []\n", "actions", id="no actions"),
        pytest.param("  - do: create_order", "  - create_order", "action 1: missing field do", id="action without do"),
    ],
)
def test_bad_scenario_names_file_and_problem(tmp_path, old, new, message):
    assert old in BASE
    with pytest.raises(ScenarioError, match=rf"01-x\.yaml.*{message}"):
        load_text(tmp_path, BASE.replace(old, new))


def test_duplicate_line_seq_rejected(tmp_path):
    line = '  - {seq: "00001", product: GZ-1000, qty: "10", price: "20"}\n'
    with pytest.raises(ScenarioError, match=r"01-x\.yaml.*00001"):
        load_text(tmp_path, BASE.replace(line, line * 2))


def test_duplicate_id_rejected(tmp_path):
    (tmp_path / "01-a.yaml").write_text(BASE, encoding="utf-8")
    with pytest.raises(ScenarioError, match=r"01-x\.yaml.*01"):
        load_text(tmp_path, BASE)


def test_invoice_position_must_be_one_or_more(tmp_path):
    action = '  - {do: edit_invoice_item, invoice: "0", item: "1", price: "25"}\n'
    with pytest.raises(ScenarioError, match=r"01-x\.yaml.*invoice"):
        load_text(tmp_path, BASE + action)


def test_misspelled_status_rejected(tmp_path):
    action = '  - {do: set_invoice_status, invoice: "1", status: INVOICE_REDY}\n'
    with pytest.raises(ScenarioError, match=r"01-x\.yaml.*status.*INVOICE_REDY"):
        load_text(tmp_path, BASE + action)


def test_input_hash_follows_what_the_recorder_gets(tmp_path):
    def hash_of(text):
        [scenario] = load_text(tmp_path, text)
        return input_hash(scenario)

    original = hash_of(BASE)
    assert hash_of(BASE.replace("Minimal", "Another title")) == original
    assert hash_of(BASE + '    cost: "20"\n') == original  # the default, spelled out
    assert hash_of(BASE.replace('    qty: "10"', '    qty: "11"')) != original
    assert hash_of(BASE.replace('price: "20"', 'price: "21"')) != original


def test_empty_directory_is_an_error(tmp_path):
    with pytest.raises(ScenarioError, match="no scenarios"):
        load_scenarios(tmp_path)


def test_receive_cost_defaults_to_line_price():
    assert by_id("01").actions[3].args["cost"] == "20"


def test_receive_cost_defaults_to_the_price_of_its_own_line():
    receives = [a for a in by_id("14").actions if a.do == "receive"]
    assert [a.args["cost"] for a in receives] == ["20", "30"]


def test_explicit_cost_kept():
    assert by_id("09").actions[3].args["cost"] == "25"


def test_reverse_order():
    ids = [x["id"] for x in json.loads(to_recorder_json(load_scenarios(SCENARIOS), reverse=True))]
    assert ids[0] == "20" and ids[-1] == "01"


def test_reverse_keeps_action_order_and_exports_strings(tmp_path):
    exported = json.loads(to_recorder_json(load_text(tmp_path, BASE), reverse=True))
    assert exported == [
        {
            "id": "01",
            "lines": [{"seq": "00001", "product": "GZ-1000", "qty": "10", "price": "20"}],
            "actions": [
                {"do": "create_order", "args": {}},
                {"do": "receive", "args": {"line": "00001", "qty": "10", "cost": "20"}},
            ],
        }
    ]
