# MediTrust architecture and design patterns

This page explains how the code is organised: which part does what, the design principles behind it, and
the design patterns it uses, each with where to find it and why it is there. Use it to find your way
around the project and to see where to make a change.

A pattern is used here only where it makes the code easier to read or to change. Where a pattern would only
add layers, the table says so and explains why it was left out.

## The two parts

```
app/            Flutter client (web, Android, iOS): screens for patients, physicians and administrators
backend/        FastAPI server: the API, the database, document reading, conflicts, the ledger
```

A request travels like this:

```
Flutter screen -> ApiClient (app/lib/api.dart) -> HTTP -> DelegationMiddleware -> router (backend/app/routers/*.py)
    -> security.require(...)   who may call this endpoint (role, active account)
    -> one domain function      accounts.py, scheduling.py, review.py, messaging.py, ... (the rules)
    -> SQLAlchemy models        backend/app/models.py, stored in PostgreSQL (tables made by schema.py)
    <- router commits and shapes the JSON answer
    <- or: the domain function raises an errors.py error, which main.py turns into {"detail": ...} + status
```

### Rules for the backend layers

- **Routers handle HTTP only.** An endpoint reads the request, applies the role guard and any rate limit,
  calls one domain function, commits, and shapes the answer. Checks on the request itself (an empty message,
  an unknown filter value, who may see a file preview) may stay in the router; every rule about the data
  lives in a domain module.
- **Domain modules know nothing about HTTP.** They raise `errors.NotFound`, `Forbidden`, `Refused` (409),
  `Invalid` (422), `BadRequest`, `Unauthorized` or `TooMany`; one handler in `main.py` turns them into
  responses. So they can be called from routers, background threads, maintenance commands and tests.
- **The router commits, once per request.** Domain functions change the session and leave the commit to
  the router, so everything a request changes is saved together or not at all. The exception is an attempt
  that must count even though the request fails: a wrong code, a wrong password, a refused profile view.
  Those functions commit the count (or the ledger entry) before raising, and say so in their docstring.

### Backend modules

| Module | Responsibility |
|---|---|
| `routers/*.py` | HTTP endpoints, following the rules above |
| `errors.py` | The errors domain modules raise, each with its HTTP status |
| `accounts.py` | Registration, verification codes, signing in, account details, email changes, guardian links, blocking |
| `credentials.py` | National ID uploads and physician certifications, and the administrator's decisions on them |
| `access.py` | Who may see what: consent, specialty review, approved physicians (questions only, no changes) |
| `consent.py` | Granting, revoking, starting and ending consent |
| `documents.py` | A patient's documents and corrections; physicians opening documents and profiles |
| `review.py` | Physician review of values and documents, and conflict resolution |
| `scheduling.py` | Slots and appointments: holding slots, booking, status changes, ratings |
| `messaging.py` | Patient-physician conversations and messages, and their transcripts |
| `reporting.py` | Reports between users, administrators' decisions, warnings |
| `facilities.py` | Hospitals and rooms |
| `db.py`, `schema.py` | The PostgreSQL connection; creating missing tables and the ledger's first row at startup (`models.py` is the schema: there are no migration files) |
| `setup_db.py`, `seed.py` | `python -m app.setup_db`: creates the PostgreSQL login and database if missing, then the tables (`schema.py`) and the demo data (`seed.demo`). Changes nothing that exists |
| `security.py` | Passwords, tokens, the signed-in user, role guards (`require`) |
| `delegation.py` | A guardian acting for a child or elder: who really acted, for the whole request |
| `ledger.py` | The append-only, hash-chained audit log |
| `lifecycle.py` | Which status changes appointments and reports allow |
| `search.py` | Physician search, with the Redis cache in front (`cache.py`) |
| `conflicts.py` | Conflict rules R1-R3 between clinical values |
| `pipeline.py` | Background reading of uploaded ID cards and documents |
| `ai/model_api.py` | The language-model providers (Claude, Gemini, ChatGPT, Grok, local) behind one interface |
| `ai/reader.py` | Reads a document: a vision model, else Tesseract OCR, else nothing (physician review) |
| `ai/llm.py` | Chat with the language model, for the chatbot |
| `assistant.py` | The patient chatbot: prompt, safety guards, physician suggestions |
| `mailer.py`, `chatlog.py`, `storage.py` | Email, permanent chat transcripts, uploaded files |
| `maintenance.py` | Command-line repairs and checks |

### App modules

| File | Responsibility |
|---|---|
| `lib/api.dart` | All HTTP calls to the backend |
| `lib/state.dart` | The session: token, signed-in user, guardian "act for" switching |
| `lib/warnings.dart` | Administrator warnings and the toast that shows them |
| `lib/main.dart` | Starts the app and picks the home screen for the session |
| `lib/widgets.dart`, `lib/util.dart` | Shared widgets and formatting |
| `lib/screens/*.dart` | One file per area: auth, patient, physician, admin, messages, chatbot, family, reports |

## SOLID in this code

| Principle | Where you can see it |
|---|---|
| **Single responsibility**: one reason to change per module | Routers change only when the HTTP interface changes; each area's rules have one module (`accounts.py`, `scheduling.py`, `review.py`, `messaging.py`, `reporting.py`, ...). Before, `routers/records.py` mixed endpoints, access rules, review and conflict resolution, and the admin router imported a helper from the auth router. Now a rule has one home, whichever endpoint uses it: `access.has_consent` serves documents, profiles, conflicts and file previews. |
| **Open/closed**: extend by adding, not by editing | A new conflict rule is a new class in `conflicts.RULES`. A new model provider is one adapter class and one entry in `model_api.CLOUD_APIS`. A new kind of unsafe chatbot reply is one entry in `assistant.REPLY_GUARDS`. A new kind of refusal is an `errors.py` subclass with its own status; the handler in `main.py` does not change. Also one entry each: a new search order (`search.SORTS`), a new maintenance command (`@command`) and a new status change (`lifecycle.py`). |
| **Liskov substitution**: any implementation can replace another | `ReaderChain` works with any `DocumentReader`; the reader and chatbot work with any `ModelApi` adapter; `AppState` works with `SecureTokenStore` or `MemoryTokenStore` (tests). |
| **Interface segregation**: small interfaces | `DocumentReader` has one method (`read`), `ModelApi` two (`chat`, `read_images`), `TokenStore` two (`read`, `write`), `ConflictRule` three small questions. |
| **Dependency inversion**: depend on abstractions | The domain modules do not depend on FastAPI: they raise `errors.DomainError`s, and the web layer decides what HTTP answer each one becomes. `reader.py` and `llm.py` depend on the `ModelApi` interface, never on a provider; `model_api.from_settings()` decides which one. `AppState` depends on the `TokenStore` interface, and tests pass an in-memory one. Search depends on `cache.cached_search`, which works with or without Redis. |

## Design patterns

### Creational

| Pattern | Where | Why |
|---|---|---|
| **Factory** | `ai/model_api.py` `from_settings()`; `ai/reader.py` `reader_from_settings()`; `security.require(...)`, which makes a role guard for an endpoint; app `main.dart` `_route()` (a Factory Method that picks the home screen) | Only one place knows which provider, reader, guard or screen to build; everything else asks for "the configured one". |
| **Singleton** | Backend: `config.settings`, `db.engine` / `SessionLocal`, the Redis client in `cache.py`. App: `api`, `appState`, `warningCenter` | One configuration, one connection pool, one Redis client, one session and one warning list for the whole process. In Python and Dart a module-level instance is the plain form of a singleton. |
| **Builder** | `search.py` `PhysicianQuery` | The search query has four optional filters. Each is one readable step (`.named(q).in_specialty(s).free_on(day).in_city(c)`) instead of a nest of ifs. |
| **Prototype** | Not used | Nothing in MediTrust is expensive to create or needs copying from a template. Records come from the database, and slots are created from a time range, not copied. Adding it would be ceremony with no benefit. |

### Structural

| Pattern | Where | Why |
|---|---|---|
| **Adapter** | `ai/model_api.py`: `AnthropicApi`, `OpenAiApi`, `GeminiApi` | Each provider has its own HTTP API. An adapter per API turns MediTrust's two requests ("read these images", "chat") into that API's format, and its reply back into text. |
| **Bridge** | `ai/reader.py` and `ai/llm.py` on top of the `ModelApi` adapters | Two uses (reading documents, chatting) share one set of providers. A new provider works for both at once, and a new use needs no provider code. Before, each use had its own copy of every provider's request code. |
| **Composite** | `ai/reader.py` `ReaderChain` is itself a `DocumentReader` made of readers. The app's screens are widget trees; `AppShell` is built from a list of `ShellPage`s. | Callers treat "one reader" and "a chain of readers" the same way. |
| **Decorator** | App: `WarningToastHost` wraps every screen (`MaterialApp.builder`) | It adds the warning toast to any screen without the screen knowing about warnings. |
| **Facade** | Each domain module (a Service Layer): `scheduling.book()`, `accounts.confirm_email_change()`, `review.resolve_conflict()`, ...; also `assistant.respond()`, `pipeline.process_document()` and the app's `ApiClient` | One call in front of many steps. For example, `scheduling.book` checks the physician, holds the slot atomically, creates the appointment, starts the consent and writes two ledger entries; the router only calls it and commits. |
| **Flyweight** | Used lightly: compiled regular expressions shared by every request (`assistant._SPECIALTY_PATTERNS`, the guard patterns); `const` widgets and colours in the app, which Flutter shares as one instance | The objects are created once and shared instead of being rebuilt per call. MediTrust has no large number of similar objects, so there is no flyweight factory. A shared `const` widget is never rebuilt by its parent, so a widget that reads `appState` must not be `const` where its parent rebuilds on session changes (see `_route()` and the issue below). |
| **Proxy** | `search.search()` with `cache.py` in front of the database search; app `AuthImage` | The search caller cannot tell a Redis answer from a database answer. `AuthImage` stands in for an image: it fetches the picture with the session token only when shown, and shows a placeholder until then. |

### Behavioural

| Pattern | Where | Why |
|---|---|---|
| **Chain of Responsibility** | `ai/reader.py` `ReaderChain` (vision model, then Tesseract, then mock); `assistant.REPLY_GUARDS`; the backend middleware (`DelegationMiddleware`, CORS); FastAPI's exception handlers (a `DomainError` from any depth reaches the one handler in `main.py`) | Each handler either deals with the request or passes it on. A failing model falls back to OCR, a reply that any guard rejects is replaced by the fixed refusal, and a refused rule travels up to the one place that turns it into HTTP. |
| **Command** | `maintenance.py` (`@command("verify-ledger")`, ...) | Each maintenance command is an object found by name, so adding one means writing one decorated function. |
| **Iterator** | `ledger.entries(db)` | Walks the whole ledger oldest first, fetching rows in batches, so verifying a long chain never loads all of it. |
| **Mediator** | App `AppState` | The API client, the token store and the screens never talk to each other directly. For example, a 401 from the API goes to `AppState` (`api.onUnauthorized`), which decides to sign out or to return a guardian to their own account, and the screens follow. |
| **Memento** | App `state.dart` `SessionSnapshot` | Before a guardian switches to a dependent's account, their own session is saved in a snapshot. "Back to my account" restores it exactly, and it is never written to storage. |
| **Observer** | Backend: SQLAlchemy session events in `cache.py` drop cached search results after relevant commits. App: `ChangeNotifier` in `AppState` and `WarningCenter`, with `ListenableBuilder` and `WarningToastHost` as observers. | The code that changes data does not need to know who depends on it. No endpoint has to remember to clear the cache, and no screen polls for session changes. |
| **State** | `lifecycle.py` (appointments, reports); `pipeline.refresh_document_status` (document status follows from its values) | Every allowed status change is listed in one table, and a refused change is reported the same way everywhere (HTTP 409). With few statuses and no other behaviour per status, a table is clearer than a class per state. |
| **Strategy** | `ai/reader.py` readers; `search.SORTS`; `conflicts.RULES`; app `TokenStore` | Interchangeable ways of doing one job, chosen by configuration (reader), request (sort order) or platform (token store). |
| **Template Method** | `conflicts.ConflictRule.find` | Every rule follows the same steps (does it apply, what to compare with, do they clash); each rule only fills in those three answers. |
| **Unit of Work** | The SQLAlchemy session of each request: domain functions add and change records, and the router commits once | A request's changes are saved together or not at all. For example, a booking's slot hold, appointment, consent and ledger entries cannot be half-saved. |

## Where to change what

| To... | Change |
|---|---|
| Support a new language-model provider | Add an adapter class to `ai/model_api.py` and an entry in `CLOUD_APIS` (and in `DEFAULT_MODELS` / `DEFAULT_URLS`) |
| Add a conflict rule | Add a `ConflictRule` subclass to `conflicts.py` and append it to `RULES` |
| Allow a new appointment or report status change | Add a row to the table in `lifecycle.py` |
| Block another kind of chatbot reply | Add an entry to `assistant.REPLY_GUARDS` |
| Add a search filter or sort order | Add a step to `search.PhysicianQuery`, or an entry to `search.SORTS` |
| Add a maintenance command | Write a function in `maintenance.py` decorated with `@command("name")` |
| Record a new audited event | Call `ledger.append(db, "EVENT_NAME", actor_id, subject_id, **details)` before the commit |
| Make a new table affect search results | Add its name to `SEARCH_TABLES` in `cache.py` |
| Change a rule about accounts, codes, email or guardians | `accounts.py` |
| Change who may see a document, profile or conflict | `access.py` |
| Change booking, cancelling or slot rules | `scheduling.py` |
| Change what a reviewer may do with a value or a document | `review.py` |
| Change who may message or report whom | `messaging.py`, `reporting.py` |
| Add an endpoint | A function in `routers/`: guard, call one domain function, commit, answer |
| Refuse something with a new HTTP status | Add a subclass to `errors.py` |

## Issues found during the review

- **Fixed: "Act for" did not change the screen, so the next "Act for" was refused.** `_route()` returned
  `const PatientHome()`. A `const` widget is the same instance on every build, and Flutter skips rebuilding a
  child whose widget is identical, so the home never saw the session change. The app had already switched to
  the dependent's token, but the guardian's Family tab stayed on screen. Pressing "Act for" on a second person
  sent the dependent's token, and the server answered "Only an adult patient's own account can look after other
  people". `_route()` now builds each home keyed by account (`userId` and `acting`), and
  `family_test.dart` drives the whole app through "Act for" and "Back to my account".
- **Fixed: a child's account could change its own name, email, phone and password.** `accounts.update_account`
  and `confirm_email_change` now refuse a child alone (`ensure_may_edit_account`), like booking and messaging.
  A guardian acting for someone confirms with their own password, and a password change made while acting
  keeps the delegated session.
- **Fixed: an email change did not verify the new address, and guardian linking trusted it.** Someone could
  set their account's email to the address a child named as guardian (when that person had no MediTrust
  account yet) and be linked as the child's guardian. Now:
  - `PATCH /auth/me` saves the other details at once, but a new email only starts a change. A code goes to
    the new address, and `POST /auth/me/email/confirm` switches to it. The old address is told.
  - `User.email_verified_at` records when the account proved it receives mail at its email: an adult's
    activation code, or a confirmed change.
  - `accounts.link_dependents` links only to a verified email.
  - A guardian's linked children and elders follow them to the new address.
  - The activation code and the email-change code are separate (`VerificationCode.purpose`), so neither can
    stand in for the other. Before, an unverified account could switch its email and then use the activation
    code sent to the old address.
  - When the data moved to PostgreSQL, existing adult accounts that had already passed the activation code were
    marked verified. Their email may have been changed before codes were required, which the data cannot tell.
