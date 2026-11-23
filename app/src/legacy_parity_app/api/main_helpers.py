"""Pieces of the API's start-up that can be tested without starting it."""

import os

from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter


def tracer_provider_from_env() -> TracerProvider | None:
    """With PARITY_TRACE_CONSOLE=1, spans are printed to the console. Otherwise the global provider (a no-op)."""
    if os.environ.get("PARITY_TRACE_CONSOLE") != "1":
        return None
    provider = TracerProvider()
    provider.add_span_processor(BatchSpanProcessor(ConsoleSpanExporter()))
    return provider
