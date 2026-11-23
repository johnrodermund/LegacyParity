from collections.abc import Iterator
from contextlib import contextmanager
from uuid import uuid4

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import DBAPIError

from legacy_parity.core.models import Base, database_url


class NoDatabase(RuntimeError):
    pass


@contextmanager
def temporary_schema() -> Iterator[Engine]:
    """The core's tables in a schema of their own, dropped afterwards."""
    url = database_url()
    schema = f"parity_{uuid4().hex[:12]}"
    engine = create_engine(url, connect_args={"options": f"-csearch_path={schema}", "connect_timeout": 5})
    try:
        with engine.begin() as connection:
            connection.execute(text(f"CREATE SCHEMA {schema}"))
    except DBAPIError as e:
        message = f"no database at DATABASE_URL ({engine.url}): run `docker compose up -d --wait db`\n{e.orig}"
        raise NoDatabase(message) from None
    try:
        Base.metadata.create_all(engine)
        yield engine
    finally:
        with engine.begin() as connection:
            connection.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        engine.dispose()
