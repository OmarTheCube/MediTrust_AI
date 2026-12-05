"""Status lifecycles of appointments and reports (State pattern).

Each lifecycle is a table: for every action, the statuses it may start from and the status it leads to. An
endpoint asks the table to move a record instead of checking statuses itself, so every allowed move is
listed in one place, and a move the table does not allow is refused the same way everywhere (HTTP 409,
see main.py).

This is the table-driven form of the State pattern: with a handful of statuses and no behaviour that differs
per status beyond "which moves are allowed", a class per status would only spread the same table over
several files.
"""
from dataclasses import dataclass

from .errors import Refused
from .models import REPORT_DISMISSED, REPORT_OPEN, REPORT_VALIDATED


class TransitionRefused(Refused):
    """The record's current status does not allow this action (HTTP 409)."""


@dataclass(frozen=True)
class Transition:
    allowed_from: frozenset[str]
    to: str
    refusal: str   # may use {status}, the record's current status


class Lifecycle:
    def __init__(self, transitions: dict[str, Transition]):
        self.transitions = transitions

    def allows(self, action: str, status: str) -> bool:
        return status in self.transitions[action].allowed_from

    def check(self, record, action: str) -> None:
        """Raise TransitionRefused unless `action` is allowed from the record's status."""
        t = self.transitions[action]
        if record.status not in t.allowed_from:
            raise TransitionRefused(t.refusal.format(status=record.status))

    def move(self, record, action: str) -> str:
        """Apply `action`: check it, then set and return the new status."""
        self.check(record, action)
        record.status = self.transitions[action].to
        return record.status


def _t(allowed_from: set[str], to: str, refusal: str) -> Transition:
    return Transition(frozenset(allowed_from), to, refusal)


# requested -> accepted -> completed; requested -> rejected; requested/accepted -> cancelled.
# Rescheduling an open appointment sends it back to requested: the physician confirms the new time.
APPOINTMENT_OPEN = {"requested", "accepted"}
APPOINTMENT = Lifecycle({
    "accept": _t({"requested"}, "accepted", "Only requested appointments can be accepted"),
    "reject": _t({"requested"}, "rejected", "Only requested appointments can be rejected"),
    "complete": _t({"accepted"}, "completed", "Only accepted appointments can be marked completed"),
    "cancel": _t(APPOINTMENT_OPEN, "cancelled", "An appointment that is {status} cannot be cancelled"),
    "reschedule": _t(APPOINTMENT_OPEN, "requested", "Only open appointments can be rescheduled"),
})

# open -> validated (with a warning to the reported user) or dismissed. Deleting is allowed from any status.
REPORT = Lifecycle({
    "validate": _t({REPORT_OPEN}, REPORT_VALIDATED, "This report was already {status}"),
    "dismiss": _t({REPORT_OPEN}, REPORT_DISMISSED, "This report was already {status}"),
})
