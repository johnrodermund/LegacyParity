import threading
import time

import pytest
from sqlalchemy import select, text

from legacy_parity.core.models import OrderHeader

from legacy_parity_app.safety.errors import Held, Problem
from legacy_parity_app.safety.guard import Guard
from legacy_parity_app.safety.holds import release
from legacy_parity_app.safety.models import Hold
from legacy_parity_app.safety.settings import Settings

from .helpers import line

SETTINGS = Settings()


def waiting(session):
    query = "SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock' AND datname = current_database()"
    count = session.scalar(text(query))
    session.rollback()
    return count


def test_two_approvers_release_once(committed, reference):
    with committed.begin() as session:
        guard = Guard(session, reference, SETTINGS, actor="agent")
        o = guard.create_order([line(quantity="250")])
    with committed() as session:
        with pytest.raises(Held) as e:
            Guard(session, reference, SETTINGS, actor="agent").approve_order(o)
        session.commit()
    hold_id = e.value.details["hold_id"]
    errors = []

    def second():
        try:
            with committed.begin() as session:
                release(session, reference, SETTINGS, hold_id, "B")
        except Exception as e:  # checked below
            errors.append(e)

    with committed() as watcher, committed.begin() as session:
        release(session, reference, SETTINGS, hold_id, "A")
        thread = threading.Thread(target=second)
        thread.start()
        deadline = time.monotonic() + 5
        while thread.is_alive() and not waiting(watcher) and time.monotonic() < deadline:
            time.sleep(0.02)
        was_waiting = thread.is_alive()
    thread.join(10)

    assert was_waiting
    assert [type(e) for e in errors] == [Problem] and errors[0].code == "HOLD_NOT_PENDING"
    with committed() as session:
        assert session.scalars(select(OrderHeader.status_id)).all() == ["ORDER_APPROVED"]
        hold = session.get_one(Hold, hold_id)
        assert (hold.status, hold.decided_by) == ("released", "A")
