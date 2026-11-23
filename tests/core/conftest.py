import pytest

from legacy_parity.core.service import Core


@pytest.fixture
def core(session, reference):
    return Core(session, reference)
