from itertools import count

import pytest
from fastapi.testclient import TestClient

from legacy_parity_app.api.app import create_app
from legacy_parity_app.api.auth import Caller
from legacy_parity_app.safety.settings import Settings

from ..conftest import empty

AGENT, RECEIVER, APPROVER = "agent-test-token", "receiver-test-token", "approver-test-token"  # fixed test values
TOKENS = {
    AGENT: Caller("agent", frozenset({"requester", "receiver"})),
    RECEIVER: Caller("receiver", frozenset({"receiver"})),
    APPROVER: Caller("approver", frozenset({"approver"})),
}
_keys = count()


def make_client(engine, reference, settings=Settings(), **kwargs):
    return TestClient(create_app(engine, reference, settings, TOKENS, **kwargs), raise_server_exceptions=False)


@pytest.fixture
def api(engine, reference):
    empty(engine)
    with make_client(engine, reference) as client:
        yield client
    empty(engine)


@pytest.fixture
def api_off(engine, reference):
    empty(engine)
    with make_client(engine, reference, Settings(safety=False)) as client:
        yield client
    empty(engine)


def auth(token=AGENT):
    return {"Authorization": f"Bearer {token}"}


def post(client, path, body=None, token=AGENT, key="fresh"):
    headers = auth(token)
    if key == "fresh":
        key = f"key-{next(_keys)}"
    if key is not None:
        headers["Idempotency-Key"] = key
    return client.post(path, json=body, headers=headers)


def patch(client, path, body, token=AGENT, key="fresh"):
    headers = auth(token) | {"Idempotency-Key": f"key-{next(_keys)}" if key == "fresh" else key}
    return client.patch(path, json=body, headers=headers)


def get(client, path, token=AGENT):
    return client.get(path, headers=auth(token))


ORDER = {"lines": [{"product": "GZ-1000", "quantity": "10", "unit_price": "20"}]}


def new_order(client, body=ORDER):
    response = post(client, "/orders", body)
    assert response.status_code == 201, response.json()
    return response.json()["data"]["id"]


def shipped_order(client, body=ORDER):
    o = new_order(client, body)
    assert post(client, f"/orders/{o}/approve").status_code == 200
    assert post(client, f"/orders/{o}/shipments").status_code == 201
    return o
