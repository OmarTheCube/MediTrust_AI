"""Appointment and report lifecycles (app/lifecycle.py): every allowed move, and refusals."""
from types import SimpleNamespace

import pytest

from app.lifecycle import APPOINTMENT, REPORT, TransitionRefused

APPOINTMENT_MOVES = {
    # action: {from status: to status}; any status not listed is refused
    "accept": {"requested": "accepted"},
    "reject": {"requested": "rejected"},
    "complete": {"accepted": "completed"},
    "cancel": {"requested": "cancelled", "accepted": "cancelled"},
    "reschedule": {"requested": "requested", "accepted": "requested"},
}
APPOINTMENT_STATUSES = ["requested", "accepted", "rejected", "cancelled", "completed"]


@pytest.mark.parametrize("action", list(APPOINTMENT_MOVES))
@pytest.mark.parametrize("status", APPOINTMENT_STATUSES)
def test_appointment_moves(action, status):
    record = SimpleNamespace(status=status)
    expected = APPOINTMENT_MOVES[action].get(status)
    if expected is None:
        with pytest.raises(TransitionRefused):
            APPOINTMENT.move(record, action)
        assert record.status == status          # a refused move changes nothing
    else:
        assert APPOINTMENT.move(record, action) == expected and record.status == expected


def test_refusal_names_the_current_status():
    with pytest.raises(TransitionRefused, match="An appointment that is completed cannot be cancelled"):
        APPOINTMENT.move(SimpleNamespace(status="completed"), "cancel")
    with pytest.raises(TransitionRefused, match="This report was already dismissed"):
        REPORT.move(SimpleNamespace(status="dismissed"), "validate")


def test_report_moves():
    for action, to in (("validate", "validated"), ("dismiss", "dismissed")):
        record = SimpleNamespace(status="open")
        assert REPORT.move(record, action) == to
        assert not REPORT.allows(action, to)
