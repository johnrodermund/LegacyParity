"""The rules the core reproduces, each with the OFBiz lines it comes from (paths under `applications/`)."""

import functools
from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class Rule:
    id: str
    when: str
    does: str
    source: str
    run: Callable


ALL: dict[str, Rule] = {}


def rule(id: str, when: str, does: str, source: str) -> Callable:
    def register(function: Callable) -> Callable:
        if id in ALL:
            raise ValueError(f"rule {id} is defined twice")
        ALL[id] = Rule(id, when, does, source, function)

        @functools.wraps(function)
        def run(*args, **kwargs):
            # Looked up at each call, so a test can switch a rule off.
            return ALL[id].run(*args, **kwargs)

        return run

    return register
