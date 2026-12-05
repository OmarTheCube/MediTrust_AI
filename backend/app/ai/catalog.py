"""Clinical attribute catalog shared by every document reader."""
import re

SPECIALTIES = [
    "General Practice", "Internal Medicine", "Cardiology", "Endocrinology", "Hematology",
    "Nephrology", "Gastroenterology", "Pulmonology", "Dermatology", "Pediatrics", "Neurology",
    "Orthopedics", "Obstetrics & Gynecology", "Ophthalmology", "ENT", "Psychiatry", "Urology",
]

# Critical attributes A_crit (Equation 3.3): always reviewed by a physician.
CRITICAL = {"blood_group", "allergy", "medication"}
# Attributes that can hold only one value per patient (conflict rule R1).
SINGLE_VALUED = {"blood_group"}

NUM = r"([<>]?\s*\d+(?:[.,]\d+)?)"

# (attribute, label, unit, specialty, pattern). Order matters: first match on a line wins.
LAB_TESTS = [
    ("hba1c", "HbA1c", "%", "Endocrinology", r"\b(hb\s*a1c|a1c|glycated\s+ha?emoglobin)\b"),
    ("glucose_fasting", "Fasting blood glucose", "mg/dL", "Endocrinology",
     r"\b(fasting\s+(blood\s+)?(glucose|sugar)|fbs|fbg)\b"),
    ("glucose_random", "Random blood glucose", "mg/dL", "Endocrinology",
     r"\b(random\s+(blood\s+)?(glucose|sugar)|rbs|glucose)\b"),
    ("tsh", "TSH", "mIU/L", "Endocrinology", r"\b(tsh|thyroid\s+stimulating\s+hormone)\b"),
    ("hemoglobin", "Hemoglobin", "g/dL", "Hematology", r"\b(ha?emoglobin|hgb|hb)\b"),
    ("wbc", "White blood cells", "x10^3/uL", "Hematology", r"\b(wbc|white\s+blood\s+cells?|leu[ck]ocytes)\b"),
    ("rbc", "Red blood cells", "x10^6/uL", "Hematology", r"\b(rbc|red\s+blood\s+cells?|erythrocytes)\b"),
    ("platelets", "Platelets", "x10^3/uL", "Hematology", r"\b(platelets?|plt)\b"),
    ("ldl", "LDL cholesterol", "mg/dL", "Cardiology", r"\b(ldl)\b"),
    ("hdl", "HDL cholesterol", "mg/dL", "Cardiology", r"\b(hdl)\b"),
    ("triglycerides", "Triglycerides", "mg/dL", "Cardiology", r"\b(triglycerides?|tg)\b"),
    ("cholesterol_total", "Total cholesterol", "mg/dL", "Cardiology", r"\b(total\s+cholesterol|cholesterol)\b"),
    ("creatinine", "Creatinine", "mg/dL", "Nephrology", r"\b(s\.?\s*creatinine|creatinine)\b"),
    ("urea", "Urea", "mg/dL", "Nephrology", r"\b(blood\s+urea(\s+nitrogen)?|bun|urea)\b"),
    ("alt", "ALT (SGPT)", "U/L", "Gastroenterology", r"\b(alt|sgpt|alanine\s+aminotransferase)\b"),
    ("ast", "AST (SGOT)", "U/L", "Gastroenterology", r"\b(ast|sgot|aspartate\s+aminotransferase)\b"),
]
LAB_TESTS_RE = [(attribute, label, unit, specialty, re.compile(pattern, re.I))
                for attribute, label, unit, specialty, pattern in LAB_TESTS]

BLOOD_GROUP_RE = re.compile(
    r"blood\s*(?:group|type)[^A-Za-z0-9]{0,6}(AB|A|B|O)(?![A-Za-z])\s*(\+|-|pos(?:itive)?|neg(?:ative)?|ve\+|ve-)?",
    re.I)
# A line that gives only the Rh factor, e.g. "Rh factor: positive" or "Rh(D): -".
RH_RE = re.compile(r"\brh\b(?:\s*\(?d\)?)?(?:\s*factor)?\s*[:\-]?\s*(\+|-|pos(?:itive)?|neg(?:ative)?)", re.I)
ALLERGY_RE = re.compile(r"\ballerg(?:y|ies|ic)\b\s*(?:to)?\s*[:\-]?\s*(.+)", re.I)
DIAGNOSIS_RE = re.compile(r"\b(?:diagnosis|impression|dx|condition)\b\s*[:\-]\s*(.+)", re.I)
DOSE_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(mg|mcg|µg|g|ml|iu|units?)\b", re.I)

DRUGS = [
    "amoxicillin", "augmentin", "ampicillin", "penicillin", "azithromycin", "clarithromycin",
    "ciprofloxacin", "levofloxacin", "doxycycline", "cefuroxime", "ceftriaxone", "metronidazole",
    "sulfamethoxazole", "metformin", "insulin", "gliclazide", "glimepiride", "sitagliptin",
    "atorvastatin", "rosuvastatin", "simvastatin", "amlodipine", "lisinopril", "enalapril",
    "captopril", "losartan", "valsartan", "bisoprolol", "atenolol", "furosemide", "aspirin",
    "clopidogrel", "warfarin", "ibuprofen", "diclofenac", "naproxen", "paracetamol",
    "omeprazole", "pantoprazole", "esomeprazole", "salbutamol", "levothyroxine",
    "prednisolone", "cetirizine", "loratadine",
]
DRUG_RE = re.compile(r"\b(" + "|".join(DRUGS) + r")\b", re.I)

# Drug class tables used by conflict rule R2 (allergy versus medication).
ALLERGY_CLASSES = {
    "penicillin": {"penicillin", "amoxicillin", "augmentin", "ampicillin"},
    "sulfa": {"sulfamethoxazole"},
    "nsaid": {"ibuprofen", "diclofenac", "naproxen", "aspirin"},
    "cephalosporin": {"cefuroxime", "ceftriaxone"},
    "macrolide": {"azithromycin", "clarithromycin"},
    "quinolone": {"ciprofloxacin", "levofloxacin"},
    "statin": {"atorvastatin", "rosuvastatin", "simvastatin"},
}
ALLERGY_ALIASES = {"sulfonamide": "sulfa", "sulpha": "sulfa", "nsaids": "nsaid", "beta-lactam": "penicillin",
                   "aspirin": "nsaid", "penicillins": "penicillin"}

CONDITION_SPECIALTY = [
    (r"hypertension|heart|cardiac|angina|arrhythmia|coronary|hyperlipid", "Cardiology"),
    (r"diabet|thyroid|hypothyroid|hyperthyroid|endocrin", "Endocrinology"),
    (r"anemi|anaemi|thalass|leuk|haemophilia|hemophilia", "Hematology"),
    (r"kidney|renal|nephr", "Nephrology"),
    (r"liver|hepat|gastr|colitis|ulcer|gerd|reflux", "Gastroenterology"),
    (r"asthma|copd|pneumon|bronch|lung", "Pulmonology"),
    (r"eczema|psoriasis|dermat|acne", "Dermatology"),
    (r"migraine|epilep|seizure|stroke|neuro", "Neurology"),
]
DRUG_SPECIALTY = {
    "metformin": "Endocrinology", "insulin": "Endocrinology", "gliclazide": "Endocrinology",
    "glimepiride": "Endocrinology", "sitagliptin": "Endocrinology", "levothyroxine": "Endocrinology",
    "atorvastatin": "Cardiology", "rosuvastatin": "Cardiology", "simvastatin": "Cardiology",
    "amlodipine": "Cardiology", "lisinopril": "Cardiology", "enalapril": "Cardiology",
    "captopril": "Cardiology", "losartan": "Cardiology", "valsartan": "Cardiology",
    "bisoprolol": "Cardiology", "atenolol": "Cardiology", "clopidogrel": "Cardiology",
    "warfarin": "Cardiology", "furosemide": "Cardiology", "salbutamol": "Pulmonology",
}

ATTRIBUTE_LABELS = {attribute: label for attribute, label, _, _, _ in LAB_TESTS}
ATTRIBUTE_LABELS.update({"blood_group": "Blood group", "allergy": "Allergy", "medication": "Medication",
                         "condition": "Diagnosis / condition"})


def _rh_sign(sign: str | None) -> str | None:
    if not sign:
        return None
    s = sign.lower()
    return "+" if (s.startswith("+") or s.startswith("pos") or s == "ve+") else "-"


def format_blood_group(abo: str | None, rh: str | None) -> str:
    """Canonical text: "O+" when both parts are known, "O" for the ABO group only, "Rh+" for the Rh factor only."""
    if abo and rh:
        return f"{abo}{rh}"
    if abo:
        return abo
    return f"Rh{rh}" if rh else ""


def normalize_blood_group(group: str | None, sign: str | None) -> str:
    return format_blood_group(group.upper() if group else None, _rh_sign(sign))


_BLOOD_NOISE = re.compile(r"\brh\s*\(?d\)?(?![a-z])|\brh\b|\bfactor\b|\bblood\b|\bgroup(?:ing)?\b|\btype\b|[:()]",
                          re.I)


def parse_blood_group(text: str) -> tuple[str | None, str | None]:
    """Split a blood group value into (ABO group, Rh sign). A part the text does not give is None:
    "O+" -> ("O", "+"), "O positive" -> ("O", "+"), "Rh factor: positive" -> (None, "+"), "AB" -> ("AB", None)."""
    t = _BLOOD_NOISE.sub(" ", (text or "").replace("−", "-").replace("–", "-"))
    if re.search(r"pos", t, re.I):
        rh = "+"
    elif re.search(r"neg", t, re.I):
        rh = "-"
    elif "+" in t:
        rh = "+"
    elif "-" in t:
        rh = "-"
    else:
        rh = None
    m = re.search(r"(?<![A-Za-z])(AB|A|B|O)(?![A-Za-z])", t, re.I)
    return (m.group(1).upper() if m else None), rh


def blood_groups_conflict(a: str, b: str) -> bool:
    """Two blood group values contradict only if a part that both of them give differs.
    "O+" and "positive" agree (the second gives only the Rh factor); "O+" and "A+" do not."""
    pa, pb = parse_blood_group(a), parse_blood_group(b)
    if pa == (None, None) or pb == (None, None):
        # Unreadable value: be safe and let a physician compare the texts.
        return (a or "").strip().upper() != (b or "").strip().upper()
    return bool((pa[0] and pb[0] and pa[0] != pb[0]) or (pa[1] and pb[1] and pa[1] != pb[1]))


def values_conflict(attribute: str, a: str, b: str) -> bool:
    """Conflict rule R1 test for a single-valued attribute."""
    if attribute == "blood_group":
        return blood_groups_conflict(a, b)
    return (a or "").strip().upper() != (b or "").strip().upper()


def merge_blood_group_fields(fields: list[dict]) -> list[dict]:
    """A document reports one blood group, but readers often return the ABO group and the Rh factor as
    two fields ("O+" and "positive"). Combine agreeing parts into one field with the lower confidence.
    A real contradiction inside one document is left as separate fields for the physician."""
    groups = [f for f in fields if f["attribute"] == "blood_group"]
    if not groups:
        return fields
    parts = [parse_blood_group(f["value"]) for f in groups]
    if any(p == (None, None) for p in parts):
        return fields
    abos, rhs = {p[0] for p in parts if p[0]}, {p[1] for p in parts if p[1]}
    if len(abos) > 1 or len(rhs) > 1:
        return fields
    merged = dict(groups[0], value=format_blood_group(next(iter(abos), None), next(iter(rhs), None)),
                  label=ATTRIBUTE_LABELS["blood_group"], confidence=min(f["confidence"] for f in groups))
    out, placed = [], False
    for f in fields:
        if f["attribute"] != "blood_group":
            out.append(f)
        elif not placed:
            out.append(merged)
            placed = True
    return out


def specialty_for_condition(text: str) -> str:
    for pat, spec in CONDITION_SPECIALTY:
        if re.search(pat, text, re.I):
            return spec
    return "Internal Medicine"


def allergy_class(text: str) -> str | None:
    t = text.strip().lower()
    for alias, cls in ALLERGY_ALIASES.items():
        if alias in t:
            return cls
    for cls, members in ALLERGY_CLASSES.items():
        if cls in t or any(m in t for m in members):
            return cls
    return None
