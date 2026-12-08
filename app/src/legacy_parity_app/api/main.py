"""The API built from the environment, for uvicorn: `uvicorn legacy_parity_app.api.main:app`."""

import os
from pathlib import Path

from sqlalchemy import create_engine

import legacy_parity_app.safety.models  # noqa: F401  the safety tables join the core's metadata
from legacy_parity.core.models import Base, database_url
from legacy_parity.core.reference import load_reference

from legacy_parity_app.api.app import create_app
from legacy_parity_app.api.auth import parse_tokens
from legacy_parity_app.api.main_helpers import tracer_provider_from_env
from legacy_parity_app.safety.settings import Settings

ROOT = Path(__file__).resolve().parents[4]

_raw = os.environ.get("PARITY_TOKENS")
if not _raw:
    raise RuntimeError("PARITY_TOKENS is not set: the API won't start without its callers' tokens")
_tokens = parse_tokens(_raw)
_settings = Settings.from_env()
_engine = create_engine(database_url(), connect_args={"connect_timeout": 5})
Base.metadata.create_all(_engine)

app = create_app(
    _engine, load_reference(ROOT / "recordings/reference.json"), _settings, _tokens, tracer_provider=tracer_provider_from_env()
)
