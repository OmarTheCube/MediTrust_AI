"""Deterministic conflict engine: rules R1-R3 (Chapter 4, Table 4.3).

Design (see ARCHITECTURE.md): each rule is a class (Strategy) with the same three questions, asked in the same
order by `ConflictRule.find` (Template Method):
    applies_to(new value)            does this rule look at this kind of value at all?
    compared_with(new value)         which recorded attributes could clash with it?
    clash(new value, recorded one)   do these two clash, and how is that described?
`RULES` lists them. A new rule is a new class added to that list; nothing else changes (open/closed).
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from . import ledger
from .ai import catalog as C
from .models import S_CONF, S_REJ, S_VER, ClinicalElement, Conflict

R3_WINDOW = timedelta(days=90)


def _drug(value: str) -> str:
    m = C.DRUG_RE.search(value or "")
    return m.group(1).lower() if m else (value or "").split(" ")[0].lower()


def _recorded(db: Session, el: ClinicalElement, attrs: set[str]) -> list[ClinicalElement]:
    """The patient's other accepted values (verified or already in conflict) of these attributes."""
    return list(db.scalars(select(ClinicalElement).where(
        ClinicalElement.patient_id == el.patient_id, ClinicalElement.id != el.id,
        ClinicalElement.attribute.in_(attrs), ClinicalElement.state.in_([S_VER, S_CONF]))))


@dataclass(frozen=True)
class Finding:
    rule: str
    description: str
    recorded: ClinicalElement


# ------------------------------------------------------------------ the rules
class ConflictRule(ABC):
    code: str

    @abstractmethod
    def applies_to(self, new: ClinicalElement) -> bool: ...

    @abstractmethod
    def compared_with(self, new: ClinicalElement) -> set[str]: ...

    @abstractmethod
    def clash(self, new: ClinicalElement, recorded: ClinicalElement) -> str | None:
        """A description of the conflict, or None when the two values agree."""

    def find(self, db: Session, new: ClinicalElement) -> list[Finding]:
        if not self.applies_to(new):
            return []
        return [Finding(self.code, description, recorded)
                for recorded in _recorded(db, new, self.compared_with(new))
                if (description := self.clash(new, recorded)) is not None]


class ContradictingValues(ConflictRule):
    """R1: two different values of an attribute that has only one value (blood group, for example)."""
    code = "R1"

    def applies_to(self, new):
        return new.attribute in C.SINGLE_VALUED

    def compared_with(self, new):
        return {new.attribute}

    def clash(self, new, recorded):
        if C.values_conflict(new.attribute, recorded.value, new.value):
            return f"{new.label}: {recorded.value} on record, new document says {new.value}"
        return None


class AllergyAgainstMedication(ConflictRule):
    """R2: a medication the patient is recorded as allergic to, whichever of the two arrives second."""
    code = "R2"

    def applies_to(self, new):
        return new.attribute == "medication" or (new.attribute == "allergy" and C.allergy_class(new.value))

    def compared_with(self, new):
        return {"allergy"} if new.attribute == "medication" else {"medication"}

    def clash(self, new, recorded):
        if new.attribute == "medication":
            allergy, medication = recorded, new
            template = "{medication} conflicts with recorded allergy: {allergy}"
        else:
            allergy, medication = new, recorded
            template = "Recorded medication {medication} conflicts with new allergy: {allergy}"
        drugs = C.ALLERGY_CLASSES.get(C.allergy_class(allergy.value), set())
        if _drug(medication.value) in drugs:
            return template.format(medication=medication.value, allergy=allergy.value)
        return None


class OverlappingTreatment(ConflictRule):
    """R3: the same active ingredient from another document within 90 days."""
    code = "R3"

    def applies_to(self, new):
        return new.attribute == "medication"

    def compared_with(self, new):
        return {"medication"}

    def clash(self, new, recorded):
        drug = _drug(new.value)
        if (recorded.document_id != new.document_id and _drug(recorded.value) == drug
                and abs(new.created_at - recorded.created_at) <= R3_WINDOW):
            return f"{drug.title()} recorded twice within 90 days ({recorded.value} and {new.value})"
        return None


RULES: list[ConflictRule] = [ContradictingValues(), AllergyAgainstMedication(), OverlappingTreatment()]


# ------------------------------------------------------------------ running the rules
def check(db: Session, el: ClinicalElement) -> list[Conflict]:
    """Run every rule for a newly accepted element. Pure function of stored data."""
    conflicts = []
    for finding in (f for rule in RULES for f in rule.find(db, el)):
        el.state = finding.recorded.state = S_CONF
        c = Conflict(patient_id=el.patient_id, rule=finding.rule, description=finding.description,
                     element_a_id=finding.recorded.id, element_b_id=el.id,
                     specialty=el.document.specialty if el.document else None)
        db.add(c)
        db.flush()
        ledger.append(db, "CONFLICT_DETECTED", None, el.patient_id, conflict_id=c.id, rule=finding.rule)
        conflicts.append(c)
    return conflicts


def _open_conflicts_of(db: Session, element_ids: list[int], exclude: int | None = None) -> list[Conflict]:
    if not element_ids:
        return []
    stmt = select(Conflict).where(Conflict.status == "open", or_(Conflict.element_a_id.in_(element_ids),
                                                                 Conflict.element_b_id.in_(element_ids)))
    if exclude is not None:
        stmt = stmt.where(Conflict.id != exclude)
    return list(db.scalars(stmt))


def _refresh_documents(db: Session, elements: list[ClinicalElement]) -> None:
    from .pipeline import refresh_document_status  # pipeline imports this module
    db.flush()
    for doc in {e.document for e in elements if e is not None and e.document is not None}:
        db.refresh(doc)
        refresh_document_status(doc)


def restore(db: Session, el: ClinicalElement, user_id: int | None) -> None:
    """A value that was in conflict goes back to S_VER, unless another open conflict still holds it."""
    if el is None or el.state != S_CONF:
        return
    db.flush()
    if not _open_conflicts_of(db, [el.id]):
        el.state = S_VER
        if user_id is not None:
            el.reviewed_by = user_id


def close_for_elements(db: Session, elements: list[ClinicalElement], user_id: int | None, resolution: str,
                       note: str) -> list[Conflict]:
    """Close every open conflict that involves one of `elements` (for example because their document
    was rejected) and return the other side of each conflict to S_VER where nothing else holds it."""
    ids = [e.id for e in elements]
    closed = _open_conflicts_of(db, ids)
    for c in closed:
        c.status, c.resolution, c.resolution_note, c.resolved_by = "resolved", resolution, note, user_id
    db.flush()
    others = []
    for c in closed:
        for eid in (c.element_a_id, c.element_b_id):
            if eid not in ids:
                other = db.get(ClinicalElement, eid)
                restore(db, other, user_id)
                others.append(other)
        ledger.append(db, "CONFLICT_RESOLVED", user_id, c.patient_id, conflict_id=c.id, resolution=resolution)
    _refresh_documents(db, others)
    return closed


def recheck_open(db: Session) -> list[Conflict]:
    """Close open R1 conflicts that the current rules no longer raise (for example "O+" against a
    separate Rh factor "positive"). When one value only repeats part of the other, the partial value
    is marked as merged so the profile keeps one blood group."""
    closed = []
    for c in db.scalars(select(Conflict).where(Conflict.status == "open", Conflict.rule == "R1")).all():
        a, b = db.get(ClinicalElement, c.element_a_id), db.get(ClinicalElement, c.element_b_id)
        if a is None or b is None or C.values_conflict(a.attribute, a.value, b.value):
            continue
        note = "Closed automatically: the values agree under the current conflict rules."
        c.status, c.resolution, c.resolution_note = "resolved", "dismissed", note
        db.flush()
        partial = _partial_of(a, b)
        if partial is not None:
            keep = b if partial is a else a
            partial.state = S_REJ
            partial.review_note = f"Merged into #{keep.id} ({keep.value}): it repeats part of that value."
        for e in (a, b):
            restore(db, e, None)
        ledger.append(db, "CONFLICT_RESOLVED", None, c.patient_id, conflict_id=c.id, resolution="dismissed")
        _refresh_documents(db, [a, b])
        closed.append(c)
    return closed


def _partial_of(a: ClinicalElement, b: ClinicalElement) -> ClinicalElement | None:
    """The blood group value that gives strictly less information than the other one, if any."""
    if a.attribute != "blood_group":
        return None
    pa, pb = C.parse_blood_group(a.value), C.parse_blood_group(b.value)
    known_a, known_b = sum(x is not None for x in pa), sum(x is not None for x in pb)
    if known_a < known_b:
        return a
    if known_b < known_a:
        return b
    return None
