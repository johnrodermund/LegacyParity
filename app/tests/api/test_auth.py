import importlib
import sys

import pytest

from legacy_parity_app.api.auth import Caller, parse_tokens

from .conftest import ORDER, RECEIVER, auth, get, post


def test_no_token(api):
    response = api.get("/orders/1")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHORIZED" and response.json()["ok"] is False


def test_unknown_token(api):
    assert get(api, "/orders/1", token="not-a-token").status_code == 401


def test_not_a_bearer_token(api):
    assert api.get("/orders/1", headers={"Authorization": "Basic abc"}).status_code == 401


def test_no_token_comes_before_a_bad_body(api):
    assert api.post("/orders", json={"lines": "nonsense"}).status_code == 401


def test_wrong_scope(api):
    response = post(api, "/orders", ORDER, token=RECEIVER)
    assert response.status_code == 403 and response.json()["error"]["code"] == "FORBIDDEN"


def test_parse_tokens():
    tokens = parse_tokens('{"t1": {"name": "agent", "scopes": ["requester", "receiver"]}}')
    assert tokens == {"t1": Caller("agent", frozenset({"requester", "receiver"}))}


@pytest.mark.parametrize(
    "raw",
    ["", "{}", "not json", '{"t1": {"name": "a", "scopes": ["admin"]}}', '{"t1": {"scopes": ["requester"]}}', '["t1"]'],
)
def test_bad_tokens_refused(raw):
    with pytest.raises(ValueError):
        parse_tokens(raw)


def test_missing_tokens_refuse_start(monkeypatch):
    monkeypatch.delenv("PARITY_TOKENS", raising=False)
    sys.modules.pop("legacy_parity_app.api.main", None)
    with pytest.raises(RuntimeError, match="PARITY_TOKENS"):
        importlib.import_module("legacy_parity_app.api.main")


def test_request_id_header_matches_the_body(api):
    response = get(api, "/orders/1")
    assert response.headers["X-Request-Id"] == response.json()["request_id"]


def test_auth_header_is_case_insensitive_on_scheme(api):
    assert api.get("/orders/1", headers={"Authorization": auth()["Authorization"].replace("Bearer", "bearer")}).status_code == 404
