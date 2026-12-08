from .conftest import APPROVER, ORDER, get, new_order, post

BIG = {"lines": [ORDER["lines"][0] | {"quantity": "250"}]}


def held_approval(api):
    o = new_order(api, BIG)
    return o, post(api, f"/orders/{o}/approve").json()["error"]["details"]["hold_id"]


def test_approver_lists_pending_holds(api):
    o, hold_id = held_approval(api)
    holds = get(api, "/holds", token=APPROVER).json()["data"]["holds"]
    assert holds == [
        {
            "id": hold_id,
            "order_id": o,
            "rule": "S5",
            "code": "APPROVAL_LIMIT",
            "action": "approve_order",
            "args": {"order_id": o},
            "status": "pending",
            "requested_by": "agent",
            "decided_by": None,
        }
    ]


def test_agent_cannot_see_or_release_holds(api):
    o, hold_id = held_approval(api)
    assert get(api, "/holds").status_code == 403
    assert post(api, f"/holds/{hold_id}/release").status_code == 403
    assert post(api, f"/holds/{hold_id}/reject").status_code == 403


def test_approver_release_completes_the_approval(api):
    o, hold_id = held_approval(api)
    released = post(api, f"/holds/{hold_id}/release", token=APPROVER)
    assert released.status_code == 200
    assert released.json()["data"] | {"args": None} == {
        "id": hold_id,
        "order_id": o,
        "rule": "S5",
        "code": "APPROVAL_LIMIT",
        "action": "approve_order",
        "args": None,
        "status": "released",
        "requested_by": "agent",
        "decided_by": "approver",
    }
    assert get(api, f"/orders/{o}").json()["data"]["status"] == "ORDER_APPROVED"
    assert get(api, "/holds", token=APPROVER).json()["data"]["holds"] == []


def test_approver_reject(api):
    o, hold_id = held_approval(api)
    rejected = post(api, f"/holds/{hold_id}/reject", token=APPROVER)
    assert rejected.status_code == 200 and rejected.json()["data"]["status"] == "rejected"
    assert get(api, f"/orders/{o}").json()["data"]["status"] == "ORDER_CREATED"


def test_release_twice_is_409(api):
    o, hold_id = held_approval(api)
    post(api, f"/holds/{hold_id}/release", token=APPROVER)
    response = post(api, f"/holds/{hold_id}/release", token=APPROVER)
    assert response.status_code == 409 and response.json()["error"]["code"] == "HOLD_NOT_PENDING"


def test_unknown_hold_is_404(api):
    assert post(api, "/holds/999999/release", token=APPROVER).status_code == 404
