import re
from pathlib import Path

from legacy_parity.core import rules
from legacy_parity.core.rule_map import ORDER, main, render

ROOT = Path(__file__).parents[2]


def test_rule_map_is_current():
    committed = (ROOT / "docs/rule-map.md").read_text(encoding="utf-8")
    assert render() == committed, "run `uv run python -m legacy_parity.core.rule_map`"


def test_map_lists_every_rule_once():
    assert sorted(ORDER) == sorted(rules.ALL)
    assert [line.split("|")[1].strip() for line in render().splitlines() if re.match(r"\| [A-Z]\d ", line)] == list(ORDER)


def test_every_rule_cites_a_file_and_lines():
    for rule in rules.ALL.values():
        assert all(re.search(r"\.(java|groovy|xml) \d+", source) for source in rule.source.split("; ")), rule.id


def test_main_writes_the_map(tmp_path):
    main([str(tmp_path / "map.md")])
    assert (tmp_path / "map.md").read_bytes() == render().encode()
