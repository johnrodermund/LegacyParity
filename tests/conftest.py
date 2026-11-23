from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker

ROOT = Path(__file__).parents[1]


@pytest.fixture(scope="session")
def engine():
    """A database schema of its own for this run, dropped afterwards."""
    from legacy_parity.core.models import Base, database_url

    url = database_url()
    schema = f"test_{uuid4().hex[:12]}"
    engine = create_engine(url, connect_args={"options": f"-csearch_path={schema}", "connect_timeout": 5})
    try:
        with engine.begin() as connection:
            connection.execute(text(f"CREATE SCHEMA {schema}"))
    except DBAPIError as e:
        pytest.fail(f"no database at DATABASE_URL ({url}): run `docker compose up -d --wait db`\n{e.orig}", pytrace=False)
    Base.metadata.create_all(engine)
    yield engine
    with engine.begin() as connection:
        connection.execute(text(f"DROP SCHEMA {schema} CASCADE"))
    engine.dispose()


@pytest.fixture
def session(engine):
    """Rolled back after the test."""
    with engine.connect() as connection, connection.begin() as transaction:
        with Session(connection, join_transaction_mode="create_savepoint") as session:
            yield session
        transaction.rollback()


@pytest.fixture
def committed(engine):
    """A session factory that really commits, for tests with two connections. Emptied before and after."""
    from legacy_parity.core.models import Base

    def empty():
        with engine.begin() as connection:
            tables = ", ".join(t.name for t in Base.metadata.sorted_tables)
            connection.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))

    empty()
    yield sessionmaker(engine)
    empty()


@pytest.fixture(scope="session")
def reference():
    from legacy_parity.core.reference import load_reference

    return load_reference(ROOT / "recordings/reference.json")
