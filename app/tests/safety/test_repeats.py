import pytest

from legacy_parity_app.safety.errors import Blocked
from legacy_parity_app.safety.models import Refusal
from legacy_parity_app.safety.repeats import check_repeat, log_refusal, request_fingerprint
from legacy_parity_app.safety.settings import Settings

BODY = {"line": "00001", "quantity": "6"}


def fingerprint(body=BODY, actor="agent"):
    return request_fingerprint(actor, "POST", "/orders/1/receipts", body)


def test_third_identical_refusal_is_blocked_before_running(committed):
    for _ in range(2):
        log_refusal(committed, "agent", fingerprint(), "OVER_RECEIPT")
    with committed() as session:
        with pytest.raises(Blocked) as e:
            check_repeat(session, Settings(), "agent", fingerprint())
    assert e.value.code == "REPEATED_REFUSAL" and not e.value.retryable
    assert e.value.details == {"previous_codes": ["OVER_RECEIPT", "OVER_RECEIPT"]}


def test_one_earlier_refusal_is_allowed(committed):
    log_refusal(committed, "agent", fingerprint(), "OVER_RECEIPT")
    with committed() as session:
        check_repeat(session, Settings(), "agent", fingerprint())


def test_refusals_are_logged_even_when_the_caller_rolls_back(committed):
    with committed() as outer:
        log_refusal(committed, "agent", fingerprint(), "OVER_RECEIPT")
        outer.rollback()
    with committed() as session:
        assert len(session.query(Refusal).all()) == 1


def test_a_different_body_is_a_different_request():
    assert fingerprint() != fingerprint({"line": "00001", "quantity": "5"})


def test_another_caller_is_a_different_request():
    assert fingerprint() != fingerprint(actor="other")


def test_key_order_does_not_matter():
    assert fingerprint({"quantity": "6", "line": "00001"}) == fingerprint()


def test_dry_run_flag_does_not_change_the_fingerprint():
    assert fingerprint(BODY | {"dry_run": True}) == fingerprint()


def test_off_never_blocks_repeats(committed):
    for _ in range(3):
        log_refusal(committed, "agent", fingerprint(), "OVER_RECEIPT")
    with committed() as session:
        check_repeat(session, Settings(safety=False), "agent", fingerprint())
