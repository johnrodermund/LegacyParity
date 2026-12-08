from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

import legacy_parity_app.safety.models  # noqa: F401  the safety tables join the core's metadata first

ROOT = Path(__file__).parents[2]


@pytest.fixture(scope="session")
def engine():
    """A database schema of its own for this run, with the core's and the safety tables, dropped afterwards."""
    from legacy_parity.parity.database import NoDatabase, temporary_schema

    try:
        with temporary_schema() as engine:
            yield engine
    except NoDatabase as e:
        pytest.fail(str(e), pytrace=False)


@pytest.fixture
def session(engine):
    """Rolled back after the test."""
    with engine.connect() as connection, connection.begin() as transaction:
        with Session(connection, join_transaction_mode="create_savepoint") as session:
            yield session
        transaction.rollback()


def empty(engine):
    from legacy_parity.core.models import Base

    with engine.begin() as connection:
        tables = ", ".join(t.name for t in Base.metadata.sorted_tables)
        connection.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))


@pytest.fixture
def committed(engine):
    """A session factory that really commits, for tests with two connections. Emptied before and after."""
    empty(engine)
    yield sessionmaker(engine)
    empty(engine)


@pytest.fixture(scope="session")
def reference():
    from legacy_parity.core.reference import load_reference

    return load_reference(ROOT / "recordings/reference.json")
