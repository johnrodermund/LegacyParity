"""The frozen core, and the holdout result it produced, stay exactly as they were opened."""

import json
import subprocess

import pytest

from legacy_parity.parity.__main__ import code_hash

from .conftest import ROOT


def test_frozen_code_matches_the_holdout_marker():
    marker = json.loads((ROOT / "recordings/HOLDOUT_OPENED").read_text(encoding="utf-8"))
    assert code_hash(ROOT) == marker["code"]


def test_core_never_imports_the_app():
    core = ROOT / "src/legacy_parity"
    offenders = [p for p in core.rglob("*.py") if "legacy_parity_app" in p.read_text(encoding="utf-8")]
    assert offenders == []


@pytest.mark.git
def test_nothing_frozen_differs_from_the_tag():
    # The marker itself was written by the opening, after the tag.
    frozen = ["src/legacy_parity", "recordings", ":(exclude)recordings/HOLDOUT_OPENED", "scenarios", "pyproject.toml", "uv.lock"]
    done = subprocess.run(["git", "-C", str(ROOT), "diff", "--quiet", "core-frozen", "--", *frozen])
    assert done.returncode == 0
