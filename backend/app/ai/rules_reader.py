"""Rule-based classifier and field extractor that runs on OCR text lines.

This is the local, key-free reader. It classifies a document as a laboratory result,
a clinical result (including prescriptions), or something else, and extracts known
clinical fields. Each field's confidence is the OCR confidence of the line it came from,
lowered slightly when the value needed cleaning.
"""
import re
from collections import Counter

from . import catalog as C
from .ocr import Line

LAB_WORDS = ["laboratory", "lab ", "result", "reference range", "ref. range", "normal range", "specimen",
             "sample", "analyte", "test", "units", "cbc", "complete blood count", "lipid profile",
             "biochemistry", "hematology", "haematology", "collected", "reported"]
CLINICAL_WORDS = ["prescription", "rx", "diagnosis", "clinic", "physician", "dr.", "doctor", "signature",
                  "dose", "tablet", "tab ", "capsule", "cap ", "daily", "twice", "medical report",
                  "complaint", "examination", "follow up", "follow-up", "allerg", "history"]


def _num(s: str) -> tuple[str, bool]:
    raw = s.strip()
    clean = raw.replace(",", ".").replace(" ", "")
    return clean, clean != raw


def _score(text: str, words: list[str]) -> int:
    t = text.lower()
    return sum(1 for w in words if w in t)


def read(lines: list[Line]) -> dict:
    fields: list[dict] = []
    full = "\n".join(line.text for line in lines)
    lab_hits = clin_hits = 0

    for line in lines:
        t = line.text
        conf = line.confidence

        m = C.BLOOD_GROUP_RE.search(t)
        rh = C.RH_RE.search(t)
        if m or rh:
            # The ABO group and the Rh factor may share a line or sit on separate lines;
            # merge_blood_group_fields joins them below.
            sign = m.group(2) if m and m.group(2) else (rh.group(1) if rh else None)
            end = max(x.end() for x in (m, rh) if x)
            fields.append(_field("blood_group", C.normalize_blood_group(m.group(1) if m else None, sign), "",
                                 line.conf_until(end), "Hematology"))
            lab_hits += 1
            continue

        m = C.ALLERGY_RE.search(t)
        if m and not re.search(r"\b(no known|nka|nkda|none)\b", m.group(1), re.I):
            for item in re.split(r"[,;/]| and ", m.group(1)):
                item = item.strip(" .:-")
                if 2 < len(item) < 60:
                    fields.append(_field("allergy", item.title(), "", conf * 0.98, "Internal Medicine"))
            clin_hits += 1
            continue

        m = C.DIAGNOSIS_RE.search(t)
        if m:
            value = m.group(1).strip(" .:-")
            if value:
                fields.append(_field("condition", value, "", conf, C.specialty_for_condition(value)))
                clin_hits += 1
            continue

        dm = C.DRUG_RE.search(t)
        if dm:
            drug = dm.group(1).lower()
            after = C.DOSE_RE.search(t[dm.end():])
            dose = after or C.DOSE_RE.search(t)
            end = dm.end() + after.end() if after else (max(dm.end(), dose.end()) if dose else dm.end())
            value = drug.title() + (f" {dose.group(1)} {dose.group(2).lower()}" if dose else "")
            # A medication without a readable dose is uncertain by construction.
            fields.append(_field("medication", value, "", line.conf_until(end) * (1.0 if dose else 0.85),
                                 C.DRUG_SPECIALTY.get(drug, "Internal Medicine")))
            clin_hits += 1
            continue

        for attr, label, unit, spec, pat in C.LAB_TESTS_RE:
            lm = pat.search(t)
            if not lm:
                continue
            nm = re.search(C.NUM, t[lm.end():])
            if not nm:
                break
            value, cleaned = _num(nm.group(1))
            vconf = line.conf_until(lm.end() + nm.end())
            fields.append(_field(attr, value, unit, vconf * (0.97 if cleaned else 1.0), spec, label))
            lab_hits += 1
            break

    fields = C.merge_blood_group_fields(fields)
    lab_score = _score(full, LAB_WORDS) + 2 * lab_hits
    clin_score = _score(full, CLINICAL_WORDS) + 2 * clin_hits
    best, second = max(lab_score, clin_score), min(lab_score, clin_score)
    ocr_conf = round(sum(line.confidence for line in lines) / len(lines), 4) if lines else 0.0

    if best < 4 or (lab_hits + clin_hits) == 0:
        doc_type = "other"
        # Confidence that it is NOT a medical document grows as the scores shrink.
        type_conf = round(min(0.99, 0.75 + 0.06 * (4 - min(best, 4))), 3)
        fields = []
    else:
        doc_type = "lab_result" if lab_score >= clin_score else "clinical_result"
        type_conf = round(min(0.995, 0.6 + 0.4 * (best - second) / best), 3)

    specs = Counter(f["specialty"] for f in fields if f["specialty"] != "Internal Medicine")
    specialty = specs.most_common(1)[0][0] if specs else ("Internal Medicine" if fields else None)
    return {"doc_type": doc_type, "type_confidence": type_conf, "ocr_confidence": ocr_conf,
            "specialty": specialty, "fields": fields, "text": full}


def _field(attr: str, value: str, unit: str, conf: float, specialty: str, label: str | None = None) -> dict:
    return {"attribute": attr, "label": label or C.ATTRIBUTE_LABELS.get(attr, attr), "value": value,
            "unit": unit, "confidence": round(max(0.0, min(conf, 1.0)), 4), "specialty": specialty}
