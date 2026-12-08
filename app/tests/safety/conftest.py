import pytest

from legacy_parity_app.safety.guard import Guard
from legacy_parity_app.safety.settings import Settings


@pytest.fixture
def guard(session, reference):
    return Guard(session, reference, Settings(), actor="agent")


@pytest.fixture
def guard_off(session, reference):
    return Guard(session, reference, Settings(safety=False), actor="agent")
