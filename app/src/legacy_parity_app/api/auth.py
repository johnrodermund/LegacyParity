"""Scoped bearer tokens from the environment. Not an identity system: a fixed list of callers and what each may do."""

import hmac
import json
from dataclasses import dataclass

from legacy_parity_app.safety.errors import Problem

SCOPES = frozenset({"requester", "receiver", "approver"})


@dataclass(frozen=True)
class Caller:
    name: str
    scopes: frozenset[str]


def parse_tokens(raw: str) -> dict[str, Caller]:
    """`{"<token>": {"name": "agent", "scopes": ["requester", "receiver"]}}`."""
    try:
        data = json.loads(raw)
    except ValueError:
        raise ValueError("PARITY_TOKENS isn't JSON") from None
    if not isinstance(data, dict) or not data:
        raise ValueError("PARITY_TOKENS must map at least one token to a caller")
    tokens = {}
    for token, caller in data.items():
        if not token or not isinstance(caller, dict) or not isinstance(caller.get("name"), str):
            raise ValueError("each token needs a caller with a name")
        scopes = caller.get("scopes")
        if not isinstance(scopes, list) or not scopes or not set(scopes) <= SCOPES:
            raise ValueError(f"caller {caller['name']}: scopes must be some of {sorted(SCOPES)}")
        tokens[token] = Caller(caller["name"], frozenset(scopes))
    return tokens


def find_caller(tokens: dict[str, Caller], header: str | None) -> Caller | None:
    scheme, _, token = (header or "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        return None
    found = None
    for known, caller in tokens.items():  # every token is compared, so timing doesn't tell which one was close
        if hmac.compare_digest(known.encode(), token.strip().encode()):
            found = caller
    return found


def require(caller: Caller, scope: str) -> None:
    if scope not in caller.scopes:
        raise Problem("FORBIDDEN", f"{caller.name} hasn't the {scope} scope", next_steps=["ask a person who has it"])
