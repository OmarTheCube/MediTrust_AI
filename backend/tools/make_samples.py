"""Generate synthetic sample documents for demos and tests (all data is fictional).

  python tools/make_samples.py     ->  writes PNG files to sample_documents/
"""
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

OUT = Path(__file__).resolve().parent.parent / "sample_documents"


def _font(size: int, bold: bool = False):
    names = ["DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf", "Arial Bold.ttf" if bold else "Arial.ttf",
             "arialbd.ttf" if bold else "arial.ttf"]
    for n in names:
        for base in ["", "/usr/share/fonts/truetype/dejavu/", "/Library/Fonts/", "C:/Windows/Fonts/"]:
            try:
                return ImageFont.truetype(base + n, size)
            except OSError:
                continue
    return ImageFont.load_default()


def page(title: str, lines: list[str], footer: str = "", watermark: str = "") -> Image.Image:
    img = Image.new("RGB", (1700, 2200), "white")
    d = ImageDraw.Draw(img)
    d.text((110, 110), title, font=_font(56, True), fill="black")
    d.line((110, 200, 1590, 200), fill="black", width=3)
    y = 250
    for ln in lines:
        bold = ln.startswith("**")
        d.text((110, y), ln.strip("*"), font=_font(40, bold), fill="black")
        y += 72
    if footer:
        d.text((110, 2050), footer, font=_font(30), fill="#333333")
    if watermark:
        d.text((110, 1900), watermark, font=_font(44, True), fill="#999999")
    return img


SAMPLES = {
    "lab_cbc_bloodgroup_A.png": page("CAIRO CENTRAL LABORATORY", [
        "Patient: Sample Patient        Specimen: Blood",
        "Collected: 2026-11-20      Reported: 2026-11-21",
        "**Complete Blood Count (CBC)",
        "Test            Result     Units       Reference Range",
        "Hemoglobin      13.8       g/dL        12.0 - 15.5",
        "WBC             6.4        x10^3/uL    4.0 - 11.0",
        "RBC             4.7        x10^6/uL    4.2 - 5.4",
        "Platelets       250        x10^3/uL    150 - 450",
        "Blood Group: A +",
    ], "Laboratory results are reviewed by the laboratory physician."),
    "lab_diabetes.png": page("NILE DIAGNOSTIC LABORATORY", [
        "Patient: Sample Patient        Specimen: Serum",
        "Collected: 2026-11-18      Reported: 2026-11-18",
        "**Biochemistry - Diabetes Panel",
        "Test                       Result    Units    Reference Range",
        "Fasting Blood Glucose      126       mg/dL    70 - 100",
        "HbA1c                      6.8       %        4.0 - 5.6",
        "TSH                        2.1       mIU/L    0.4 - 4.0",
    ], "Results relate only to the sample tested."),
    "lab_lipid.png": page("DELTA LAB SERVICES", [
        "Patient: Sample Patient        Specimen: Serum",
        "Collected: 2026-11-10      Reported: 2026-11-11",
        "**Lipid Profile",
        "Test                 Result    Units    Reference Range",
        "Total Cholesterol    210       mg/dL    below 200",
        "LDL                  140       mg/dL    below 100",
        "HDL                  45        mg/dL    above 40",
        "Triglycerides        160       mg/dL    below 150",
    ]),
    "clinical_report_penicillin_allergy.png": page("HELIOPOLIS CARDIOLOGY CLINIC", [
        "**Medical Report",
        "Patient: Sample Patient        Date: 2026-11-05",
        "Complaint: occasional headaches",
        "Examination: blood pressure 150/95",
        "Diagnosis: Hypertension",
        "Allergy: Penicillin",
        "Amlodipine 5 mg tablet once daily",
        "Follow up after one month.",
    ], "Physician signature: ______________"),
    "prescription_amoxicillin.png": page("FAMILY HEALTH CLINIC", [
        "**Prescription (Rx)",
        "Patient: Sample Patient        Date: 2026-11-22",
        "Diagnosis: Acute tonsillitis",
        "Amoxicillin 500 mg capsule three times daily for 7 days",
        "Paracetamol 500 mg tablet when needed",
    ], "Doctor signature: ______________"),
    "lab_bloodgroup_O.png": page("ALEX BLOOD BANK LABORATORY", [
        "Patient: Sample Patient        Specimen: Blood",
        "Collected: 2026-11-23      Reported: 2026-11-23",
        "**Blood Grouping Test",
        "Blood Group: O +",
        "Rh factor: positive",
    ]),
    "not_medical_receipt.png": page("CAFE NILE", [
        "Receipt no. 4471",
        "2 x Coffee          60.00",
        "1 x Sandwich        85.00",
        "Total               145.00 EGP",
        "Thank you for your visit",
    ]),
}


def national_id(number: str, name: str) -> Image.Image:
    img = Image.new("RGB", (1700, 1070), "#f4f1e8")
    d = ImageDraw.Draw(img)
    d.rectangle((20, 20, 1680, 1050), outline="#555555", width=4)
    d.text((80, 70), "SPECIMEN - NOT AN IDENTITY DOCUMENT", font=_font(48, True), fill="#aa0000")
    d.text((80, 200), "MediTrust AI test card", font=_font(40), fill="black")
    d.text((80, 320), f"Name: {name}", font=_font(48), fill="black")
    d.text((80, 700), "National ID number", font=_font(36), fill="#333333")
    d.text((80, 770), number, font=_font(84, True), fill="black")
    return img


ID_SPECIMENS = {
    "id_specimen_29901011234567.png": ("29901011234567", "Sample Patient"),
    "id_specimen_30005152101234.png": ("30005152101234", "Sample Patient Two"),
    "id_specimen_28807010112345.png": ("28807010112345", "Sample Physician"),
}


def main(out: Path = OUT) -> Path:
    out.mkdir(parents=True, exist_ok=True)
    for name, img in SAMPLES.items():
        img.save(out / name)
    for name, (num, person) in ID_SPECIMENS.items():
        national_id(num, person).save(out / name)
    # A simple certificate image for physician sign-up demos.
    page("MEDICAL SYNDICATE (SPECIMEN)", ["**Certificate of Practice", "This is a test certificate",
                                           "for the MediTrust AI prototype."]).save(out / "certificate_specimen.png")
    return out


if __name__ == "__main__":
    print("written to", main(Path(sys.argv[1]) if len(sys.argv) > 1 else OUT))
