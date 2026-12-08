"""The README's numbers are copied from the result documents, never typed from memory."""

import re

from .conftest import ROOT


def text(path):
    return (ROOT / path).read_text(encoding="utf-8")


def parity_counts(source):
    return re.findall(r"(\d+) of (\d+)", source.split("## How")[0])[:2]


def agent_rows(source):
    return re.findall(r"\| Safety (off|on) \| (\d+ of \d+) \| (\d+) \|", source)


def test_readme_parity_numbers_match_results():
    readme = text("README.md")
    for matched, total in parity_counts(text("docs/parity-results.md")):
        assert f"{matched} of {total}" in readme


def test_readme_agent_numbers_match_results():
    rows = agent_rows(text("docs/agent-results.md"))
    assert len(rows) == 2
    assert agent_rows(text("README.md")) == rows


def test_readme_has_no_placeholders():
    assert not re.search(r"TBD|TODO|XX|\?\?", text("README.md"))


def test_readme_names_the_one_command_and_the_license():
    readme = text("README.md")
    assert "docker compose up --build --abort-on-container-exit --exit-code-from checks" in readme
    assert "Apache 2.0" in readme and "not endorsed" in readme
