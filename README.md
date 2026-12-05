# MediTrust AI – working prototype

> [!WARNING]
> **Never submit real medical data to cloud AI providers, including ChatGPT, Claude, Gemini, or Grok.** Use only synthetic or properly anonymized demo data when testing cloud integrations. Real patient records, documents, identifiers, and medical conversations must not be uploaded or shared with third-party cloud AI services.

One Flutter app (web, Android, iOS) on top of a FastAPI backend, following the design in Chapters 3 and 4.

```
meditrust/
  backend/       FastAPI + SQLAlchemy + PostgreSQL + Tesseract OCR (245 tests: end-to-end with real OCR, regressions, chatbot, messages, dependents, reports, email changes, search cache, model providers, conflict rules, lifecycles)
  app/           Flutter client: patient, physician and admin areas in one codebase (41 tests)
```

How the code is organised, the design patterns it uses and where to change what: see [ARCHITECTURE.md](ARCHITECTURE.md).

## What works

| Area | Patient | Physician | Administrator |
|---|---|---|---|
| Sign up and login | First choose adult (18+), child or elder. Adults: email, phone, password; 6-digit code; national ID upload with OCR. Children: email, password and a guardian's email; the guardian receives the code and gives it to them; the account then asks for the child's national ID number. Elders: a pop-up offers to add a caregiver, who receives the code; an elder who skips it gets the code at their own email. Guardians act for their children and elders from a Family tab; children and elders see who looks after them in their own Family tab | Same, plus specialty and certification upload | Inserted by script only (cannot sign up) |
| Identity | OCR reads the 14-digit number, checks structure, birth date, governorate, match with the typed number, and uniqueness. At 0.99 or above with every check passing, it is approved automatically; otherwise it goes to the admin queue | Same | Sees the ID image, the OCR result, the confidence and every check; approves or rejects with a reason |
| Certifications | – | Uploads; not searchable until approved | Views, approves or rejects |
| Documents | Uploads a photo or PDF. The reader classifies it (lab result / clinical result / other → rejected), extracts fields with per-field confidence and assigns a specialty | Review queue for their specialty: confirm, correct or reject each field, add missed values, reject the document. Only the document under review is visible | No access to medical data |
| Safety rules | Fields below θ = 0.99, and every blood group, allergy and medication, always wait for a physician (S_PEND). Optional random audit sampling of automatically verified fields | | |
| Conflicts | Sees conflicts in the health record | R1 (contradiction), R2 (allergy vs medication), R3 (duplicate treatment within 90 days) are detected automatically; the physician resolves them with a note | |
| Appointments | Search by name, specialty, city, date and rating; view profile and reviews; pick a slot; cancel; reschedule; rate after completion | Create slots by hospital, room, date, hours and length; accept, reject, cancel or complete requests | Adds hospitals and rooms that physicians choose from |
| Consent | Booking grants temporary access, which ends on reject, cancel or complete; explicit grant and revoke; access history | Reads a patient's record only with active consent | – |
| Messages | Writes to any approved physician and sends documents (kept permanently); adults also have a chatbot for app help and finding physicians | Answers patients who wrote first; text only | – (transcripts are kept on the server) |
| Reports | Reports a physician (from their profile or a conversation) and follows what became of it | Reports a patient they have messaged or seen (from the appointment or the conversation) | Reports tab: who reported whom and why, and the whole conversation between them; validate with a warning, dismiss, delete, or block the user |
| Audit | Every action goes into a hash-chained ledger (SHA-256) | | Ledger viewer with a chain-integrity check; dashboard; block or unblock users |

Verification codes are sent by email only, once an SMTP server is set (see "Sending email" below).

## 1. Run the backend

Requirements: Python 3.10+, PostgreSQL and Tesseract OCR.

- **PostgreSQL:** install it (postgresql.org/download) and remember the password you give the `postgres` user. Nothing else is needed: `python -m app.setup_db` (below) creates the login, the database, the tables and the demo data. Outside your own machine, put another password in `DATABASE_URL` in `backend/.env` before running it.

- **Windows:** install Tesseract from the UB Mannheim build (github.com/UB-Mannheim/tesseract/wiki) and tick Arabic during setup. The backend finds it in `C:\Program Files\Tesseract-OCR` even when it is not on PATH; for another folder set `TESSERACT_CMD` in `backend/.env`.
- **macOS:** `brew install tesseract tesseract-lang`
- **Ubuntu:** `sudo apt install tesseract-ocr tesseract-ocr-ara`

```bash
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate      macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env              # then set DEV_MODE=true for local development (see below)
python tools/make_samples.py      # sample lab reports, prescriptions and specimen ID cards
python -m app.setup_db            # PostgreSQL login, database, tables and demo data (asks for the postgres password once)
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

**What `python -m app.setup_db` does.** It reads `DATABASE_URL` from `backend/.env` (by default `postgresql+psycopg://meditrust:meditrust@localhost:5432/meditrust`) and creates whatever is missing:
1. the login (`meditrust`, with the password in the URL), allowed to create databases;
2. the database (`meditrust`), owned by that login;
3. every table (from `app/models.py`);
4. the demo data: the admin, 3 hospitals with rooms, 4 approved physicians with a week of free slots, and the demo patient, child and elder (see "Demo accounts" below).

It needs the `postgres` superuser's password only when the login does not exist yet. It prompts for it, or reads `PGPASSWORD` or `--admin-password` (`--admin-user` for a superuser with another name). It never changes or deletes anything that already exists, so it is safe to run again, for example to put back a demo account you deleted. `--no-demo` creates the login, database and tables without the demo data. The code is in `backend/app/setup_db.py`.

To do the same by hand, run this as `postgres` (pgAdmin's query tool or `psql -U postgres`), then `python -m app.seed --demo`:
```sql
CREATE ROLE meditrust LOGIN PASSWORD 'meditrust' CREATEDB;
CREATE DATABASE meditrust OWNER meditrust;
```

Open http://localhost:8000/docs for the interactive API, and http://localhost:8000/health to confirm that OCR is available. Run the tests with `pytest -q` (the end-to-end tests are skipped when Tesseract is missing), and the linter with `pip install ruff` then `ruff check app tests tools` (settings in `backend/ruff.toml`).

**`DEV_MODE` and `JWT_SECRET`.** `DEV_MODE` is off unless `.env` turns it on. With `DEV_MODE=true` and no SMTP server set, verification codes are shown in the app and the console; once SMTP is set they are only emailed. Also with `DEV_MODE=true`, any `localhost` browser origin may call the API, and a random signing secret is generated in `storage/.jwt_secret` if `JWT_SECRET` is empty. With `DEV_MODE=false` the server refuses to start without a `JWT_SECRET` of at least 32 random characters, and browsers need `CORS_ORIGINS`.

**Database.** PostgreSQL only: the server refuses any other `DATABASE_URL`. There are no migration files: `app/models.py` is the schema, and `app/schema.py` creates any missing table when the server, the seed script or a maintenance command starts. It never changes a table that already exists, so after changing a column of an existing table, change it in PostgreSQL too (`ALTER TABLE ...`). The tests use a separate `meditrust_test` database (`TEST_DATABASE_URL`) and drop and remake its tables on every run; they refuse a database whose name does not end in `_test`. `setup_db` does not create it: to run the tests, create it once with `CREATE DATABASE meditrust_test OWNER meditrust;`. Back up with `pg_dump meditrust > backup.sql`.

**Maintenance.** `python -m app.maintenance verify-ledger` checks the audit hash chain. `python -m app.maintenance recheck-conflicts` closes open conflicts that the current rules no longer raise; back up the database first. `python -m app.maintenance verify-chats` checks the chat transcripts. `python -m app.maintenance remove-orphan-elements` deletes clinical values whose source document no longer exists (and any conflict raised on them), and writes a `DATA_REPAIR` ledger entry listing what it removed; back up first.

**Children and elders.** Registration starts with "I am an adult (18+)", "I am a child" or "I am an elder". Adults register exactly as before. Children and elders give their email and password, and need no phone.
- **Child:** also gives a parent's or guardian's email. The 6-digit code goes there, and the guardian gives it to them. After the code, the account asks for the child's 14-digit Egyptian national ID. It must be valid, belong to someone under 18, and not be used by another account. The birth date and gender are read from it. The guardian can also enter it from their own account.
- **Elder:** a pop-up asks for a caregiver's or family member's email, and can be skipped. With a caregiver, the code goes to them and they pass it on. Without one, the code goes to the elder's own email. Either way, the code activates the account straight away (no national ID). An elder can add, change or remove their caregiver later from their **Family** tab; a new caregiver gets a code by email and gives it to the elder, as at sign-up (`/guardian/mine`).

A child can see their own records, appointments and messages, but cannot book, cancel, reschedule or rate appointments, message physicians, upload documents, request corrections, grant or revoke consent, or change their account details (name, email, phone, password). The app hides those buttons and the API refuses them. Only the guardian can do these, on the child's behalf. When a guardian acting for someone saves account details, they confirm with their own password. A child's **Family** tab shows their guardian. An elder can do everything an adult patient can. The guardian can also act for an elder, for example when a disability makes the app hard to use.

**Acting for someone.** When a guardian signs in (an adult patient account with the email the child or elder gave), the accounts that named that email are linked and appear in a **Family** tab. **Act for** opens that person's account with a banner and a **Back to my account** button. The guardian's own session is kept in memory and never stored. While acting:
- appointments show "Booked by your guardian";
- messages show "Written by the guardian";
- the ledger records the guardian as the actor, with `on_behalf_of` set to the child or elder;
- the chat transcript records `written_by_guardian_id`.

The session ends on **Back to my account**, on logout, or when the guardian's password changes or the guardian is blocked. A child or elder cannot act as a guardian, and one guardian can look after several people. Physicians see "Child" or "Elder" next to the patient's name. These accounts are patient accounts only: physicians must register as adults. For safety, child and elder accounts have no chatbot (the tab is hidden and the API refuses them); they rely on the guardian who signed them up.

### Sending email

Without an SMTP server, codes are shown on screen (with `DEV_MODE=true`). To send them by email, set the SMTP lines in `backend/.env`, restart the server, and check that http://localhost:8000/health reports email as configured. Two free options:

- **Mailpit (local, nothing leaves your computer).** Download `mailpit-windows-amd64.zip` from github.com/axllent/mailpit/releases (macOS: `brew install mailpit`; or `docker run -p 8025:8025 -p 1025:1025 axllent/mailpit`), unzip it and run `mailpit.exe`. Every email the backend sends appears in its inbox at http://localhost:8025, whatever address it was sent to.
  ```
  SMTP_HOST=localhost
  SMTP_PORT=1025
  SMTP_SECURITY=none
  SMTP_FROM=MediTrust <no-reply@meditrust.local>
  ```
- **Gmail (real delivery, free, about 500 emails a day).** Turn on 2-Step Verification for the Google account, then create an app password at myaccount.google.com/apppasswords. Use the 16-character app password, not your normal password.
  ```
  SMTP_HOST=smtp.gmail.com
  SMTP_PORT=587
  SMTP_SECURITY=starttls
  SMTP_USER=your.address@gmail.com
  SMTP_PASSWORD=the16charapppassword
  SMTP_FROM=MediTrust <your.address@gmail.com>
  ```

Emails are sent in the background. A failed send is logged in the server console, and the user can press **Resend code**.

### Physician search cache (Redis)

Physician search results can be cached in Redis (or Memurai, its Windows build). Every signed-in user gets the same results for the same filters, so one cached copy serves everyone, and several server processes share it. Set `REDIS_URL=redis://localhost:6379/0` in `backend/.env` and restart. http://localhost:8000/health then shows `"search_cache": "redis ok"`, and each search response carries an `X-Cache` header: `HIT`, `MISS`, `OFF` (no Redis configured) or `BYPASS` (Redis not answering).

- **Never stale after a change.** Cached results are dropped as soon as a change that affects search is saved. That covers a physician's name, status, profile or approval, a slot (created, removed, booked or freed), a rating, and a hospital or room. The check runs on every database session, so no endpoint can forget it.
- **Expiry.** Results also expire after `SEARCH_CACHE_SECONDS` (60 by default), because a slot leaves search when its start time passes.
- **Redis is optional.** If Redis stops answering, search reads the database and tries Redis again a minute later. The patient chatbot's physician suggestions use the same cache.

**Account protection.** A verification code stops working after 5 wrong tries, and a new one can be requested once a minute. 5 failed logins lock the account for 15 minutes. Changing the password or being blocked ends every other session, and logouts survive a restart. A new email address replaces the old one only after the code sent to it is entered (the old address is told), and a guardian is linked to a child or elder only through a verified email. All limits are in `.env.example`.

### Demo accounts

| Role | Email | Password |
|---|---|---|
| Admin | admin@meditrust.app | Admin@12345 |
| Patient | patient@demo-meditrust.com | Demo@12345 |
| Hematology | mona.hassan@demo-meditrust.com | Demo@12345 |
| Endocrinology | karim.adel@demo-meditrust.com | Demo@12345 |
| Cardiology | sara.nabil@demo-meditrust.com | Demo@12345 |
| Internal Medicine | omar.fathy@demo-meditrust.com | Demo@12345 |
| Child patient (guardian: the demo patient) | child@demo-meditrust.com | Demo@12345 |
| Elder patient (caregiver: the demo patient) | elder@demo-meditrust.com | Demo@12345 |

The demo patient sees both in the **Family** tab and can act for them.

To create your own admin: `python -m app.seed --admin you@example.com YourPassw0rd`

### Document reader options (`backend/.env`)

- `VLM_PROVIDER=tesseract` (default): local OCR with rule-based classification and extraction. No key needed.
- `VLM_PROVIDER=claude`, `gemini`, `chatgpt` or `grok` with `VLM_MODEL_API_KEY=...` (and optionally `VLM_MODEL`): a cloud vision-language model reads the document and returns the same structure. If the call fails, the backend falls back to Tesseract.
- `VLM_PROVIDER=local` with `VLM_MODEL_URL` and `VLM_MODEL` (e.g. LM Studio): a model on your own machine; an OpenAI-style or Anthropic-style (`.../messages`) endpoint.
- `CONFIDENCE_THRESHOLD=0.99` is the threshold θ from Chapter 3 for Tesseract readings. Tesseract rarely reports 0.99, so almost every value goes to a physician. That is the intended safe behaviour, but for a demo of automatic verification set it to `0.95`. Critical fields are never verified automatically, whatever the threshold.
- `VLM_CONFIDENCE_THRESHOLD=1.01` (default): a vision model's confidence is its own claim, not a measurement, so by default every value it reads waits for a physician. Lower it only after checking the model against reviewed documents.
- Blood groups: a report that prints the ABO group and the Rh factor on separate lines ("Blood Group: O" / "Rh factor: positive") is read as one value, `O+`. Conflict rule R1 compares the parts, so `O+` and `positive` agree while `O+` and `A+` conflict.

### Patient chatbot

Adult patients have a **Chatbot** tab (child and elder accounts do not). It answers questions about using MediTrust and helps find physicians: by name, specialty or city, or by naming the specialty that usually handles a concern. Physicians it mentions appear as cards that open their profile. It uses the same model settings as the document reader (`VLM_PROVIDER` `local`, `claude`, `gemini`, `chatgpt` or `grok`; text only). With `tesseract` or `mock` the tab explains that no model is set up.

It never diagnoses, interprets results or suggests medicines, and this does not rest on the prompt alone:
- The model sees only an app guide and the approved-physician directory, never the patient's record.
- Emergency wording (English and Arabic) always adds a fixed "call 123" notice.
- Every reply is checked for medicine names, doses and diagnosis-like sentences, and a reply that fails is replaced by a fixed refusal.
- The server keeps the conversation and sends the model only the history from its own transcript, so a client cannot invent earlier replies. Each patient can send 20 messages per 10 minutes.

The logic is in `backend/app/assistant.py`, the endpoint in `backend/app/routers/assistant.py`, and the tab in `app/lib/screens/chatbot.dart`. For LM Studio, `VLM_MODEL_URL` can be either `http://127.0.0.1:1234/v1/chat/completions` or the native `.../api/v1/chat`, which is mapped to the former.

### Messages between patients and physicians

Patients and physicians both have a **Messages** tab. A patient can write to any approved physician, with or without an appointment: open the physician in Find a doctor and press **Message**. The patient can also send photos or PDFs. A physician can only answer. They cannot start a conversation, cannot write until the patient has, and cannot send files. A document sent in a conversation goes to that physician only. It does not enter the health record and does not give access to the rest of the record, which still needs consent. Sending and viewing such documents is written to the ledger.

The app checks for new messages every few seconds while a conversation is open. The endpoints are under `/messages` (`backend/app/routers/messages.py`), and the screens are in `app/lib/screens/messages.dart`.

### Reports and warnings

**Who can report.** A patient can report any physician, using **Report this physician** on the profile or **Report** in a conversation. A physician can report a patient they have a conversation or an appointment with, using **Report** on the appointment card or in the conversation. Nobody can report an administrator or themselves.

**Filing a report.** The report gives a category (harassment, inappropriate content, unprofessional behaviour, fraud or false identity, privacy, spam, other) and a description of 10 to 2000 characters.
- Each person can have only one open report against the same user. A second one is refused until an administrator has reviewed the first.
- A user can send at most 5 reports an hour.
- A child cannot report alone: the guardian reports for them, as with messages and bookings, and the Report button is hidden on a child's account used alone. An elder can report alone or through the guardian. When a guardian files the report, the administrator sees "Filed by their guardian".
- Each user sees their own reports, and their status (Under review, Action taken, No action), under **Privacy → My reports** (patients) or **Profile → My reports** (physicians).

**What administrators see.** Administrators have a **Reports** tab, and the dashboard counts open reports. Each report shows:
- who sent it and who it is against: name, role, child or elder, email, earlier warnings and reports;
- the description;
- whether the two people have a conversation on MediTrust.

**Reading the conversation.** When the patient and the physician in a report have a conversation, **Read conversation** opens all of it. It does not matter whether the report was filed from the conversation or from a profile or appointment. The administrator sees every message, documents included, and which messages a guardian wrote. This is the one place administrators can see possibly medical information. Every reading, and every document opened, is written to the ledger (`REPORT_CONVERSATION_READ`, `REPORT_FILE_VIEWED`), and the report dialog tells the person reporting that this can happen.

**What administrators can do.**
- **Validate and warn:** writes a warning to the reported user. The warning does not say who reported them. It appears as a toast in the corner of the screen and stays until the user presses **I understand**; the app keeps working behind it. A user who is already signed in gets it within 30 seconds, and a user who signs in later gets it straight away.
- **Dismiss**, with an optional internal note.
- **Delete** the report. A warning that was already sent stays on the account.
- **Block** the reported user.

**What the ledger records.** Every step is written to the ledger: filed, validated, warned, dismissed, deleted, conversation read and acknowledged. The ledger keeps the full text: the report's description, the warning and the administrators' notes. The ledger cannot be edited, so deleting a report removes it from the Reports tab but not from the ledger.

**Where the code is.** The endpoints are in `backend/app/routers/reports.py`. The toast uses the observer pattern. `WarningCenter` in `app/lib/warnings.dart` is the subject: it holds the warnings not yet acknowledged and notifies its listeners when they change. `WarningToastHost`, which wraps every screen, is the observer that shows the toast.

### Chat records

Every chatbot exchange and every patient-physician message is also written to an append-only transcript on the server, kept as a legal record:

```
backend/storage/chats/patient_<patient id>/
  assistant_<conversation id>.jsonl   one chatbot conversation, including any reply the safety check withheld
  physician_<physician id>.jsonl      the whole conversation with that physician
  files/                              documents the patient sent to physicians
```

The first line of each file names the patient (and the physician). Every line carries the hash of the line before it, so `python -m app.maintenance verify-chats` reports any line that was edited, removed or reordered.

Conversations between patients and physicians, and the documents sent in them, are **permanent**: neither side can delete them, and the API has no endpoint that does. Chatbot conversations are the patient's to delete, from **Privacy → Chatbot records** or from the chatbot tab. The ledger records that a deletion happened, but not what was said. Back up `backend/storage/` together with the database.

## 2. Run the Flutter app

The `app/` folder holds the code (`lib/`), the widget tests (`test/`) and the web, Android and iOS projects. Fetch the packages once:

```bash
cd app
flutter pub get
```

If `pub get` reports a version conflict, run `flutter pub upgrade --major-versions`. Run the checks with `flutter analyze` and `flutter test` (the tests need no backend), and format with `dart format lib test`.

**Web (Chrome):**
```bash
flutter run -d chrome
```

**Android emulator:** the app automatically uses `http://10.0.2.2:8000` to reach your PC. Android blocks plain HTTP by default, so for local development add `android:usesCleartextTraffic="true"` to the `<application>` tag in `android/app/src/main/AndroidManifest.xml` (leave it out of a release that talks to an HTTPS server), then:
```bash
flutter run -d emulator-5554
```

**Physical phone:** put the phone and the PC on the same Wi-Fi network, then pass your PC's LAN address:
```bash
flutter run --dart-define=API_URL=http://192.168.1.20:8000
```

**iOS:** for local HTTP during development, add `NSAppTransportSecurity` → `NSAllowsArbitraryLoads = YES` (or `NSAllowsLocalNetworking`) to `ios/Runner/Info.plist`, plus `NSPhotoLibraryUsageDescription` for picking images.

## 3. Five-minute demo script

1. **Admin** (web): log in, open Hospitals, and look at the seeded hospitals.
2. **New patient** (phone or a second browser): Create account → enter the dev code shown on screen → national ID `29901011234567` with `backend/sample_documents/id_specimen_29901011234567.png`. OCR reads the number with about 0.89 confidence, so the ID goes to the admin.
3. **Admin**: Identity tab → compare the image, the OCR number and the checks → Approve. The patient's app now opens.
4. **Patient**: Find a doctor → Hematology → Dr. Mona Hassan → pick a time → book.
5. **Patient**: Documents → upload `lab_cbc_bloodgroup_A.png`. Within a few seconds it shows Laboratory result · Hematology, with each field and its confidence, all pending.
6. **Dr. Mona** (`mona.hassan@demo-meditrust.com`): Appointments → Accept → Patient record (allowed through the booking consent). Then Review queue → open the document → confirm or correct each value → Finish review.
7. **Patient**: upload `lab_bloodgroup_O.png`. Dr. Mona confirms O+ and the R1 conflict appears. She resolves it under Conflicts with a note.
8. **Patient**: upload `not_medical_receipt.png`. It is rejected automatically.
9. **Dr. Mona**: mark the appointment completed. Access to the record ends, and the patient can now rate her.
10. **Admin**: Ledger → "Hash chain intact".

## How the prototype maps to the report

- Equation 3.3 (routing by θ and critical attributes): `backend/app/pipeline.py` → `process_document`
- Conflict rules R1–R3 (Table 4.3): `backend/app/conflicts.py`
- Equation 3.4 (consent-checked access): `backend/app/access.py` → `has_consent`
- Equation 3.5 (no double booking): `backend/app/scheduling.py` → `hold_slot` (atomic conditional update; a 20-thread test confirms exactly one winner)
- Hash-chained consent ledger: `backend/app/ledger.py` (appends are serialized through the `ledger_head` row, so concurrent writers cannot fork the chain)
- Egyptian national ID checks: `backend/app/ai/national_id.py`
- Reader adapter (Tesseract / Claude / Gemini / mock): `backend/app/ai/reader.py`

One Flutter app (web, Android, iOS) on top of a FastAPI backend, following the design in Chapters 3 and 4.
