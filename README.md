# Legal Case Management

A Django/Postgres monolith for a small legal team. It includes role-specific dashboards, matter intake and conflict review, privileged notes, client-visible messages, document versioning and sharing, deadline workflows, imports/exports, audit logs, notifications, and local API/webhook integration settings.

## Stack

- Python 3.14 tested locally
- Django 5.2
- PostgreSQL 14 tested locally
- Local filesystem uploads under `media/uploads/`

## Local Setup

1. Create and activate a virtual environment:

   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```

2. Create local configuration:

   ```bash
   cp .env.example .env
   ```

   Defaults use a local Postgres database named `legal_case_dev` on `localhost:5432`. If your Postgres user is not your OS user, set `POSTGRES_USER` and `POSTGRES_PASSWORD` in `.env`.

3. Create the database and run migrations:

   ```bash
   createdb -h localhost -p 5432 legal_case_dev
   python manage.py migrate
   ```

4. Seed demo data:

   ```bash
   python manage.py seed_legal_data --reset
   python manage.py run_deadline_reminders
   ```

5. Start the app:

   ```bash
   python manage.py runserver 127.0.0.1:8000
   ```

   Open `http://127.0.0.1:8000/accounts/login/`.

## Demo Credentials

All demo accounts use password `DemoPass123!`.

| Role | Username |
| --- | --- |
| Firm admin | `admin` |
| Attorney | `attorney` |
| Paralegal | `paralegal` |
| Client | `client` |

The seed command creates at least 12 clients, 18 matters, 60 documents with 80 versions, 40 tasks, 20 deadlines, and 36 notes/messages. It includes conflict-review matters, archived matters, privileged-only documents, and client-shared documents.

## Verification

Run the automated checks:

```bash
python manage.py check
python manage.py test
```

The included tests cover client document restrictions, privileged note isolation, scoped attorney access, archived matter read-only behavior, workflow transition rejection, and API key scoping.

## Main Screens and Workflows

- Role dashboards: firm admin, attorney, paralegal, and client portal.
- Matter list/detail/create/edit with status transitions: `intake`, `conflict_review`, `open`, `on_hold`, `closed`, `archived`.
- Client management with conflict metadata and portal user association.
- Matter detail workspace with documents, versions, tasks, deadlines, privileged notes, client messages, and audit history.
- Document upload, version upload, visibility changes, download auditing, and client sharing.
- Task queue with assignment, priority, client visibility, and status updates.
- Deadline calendar with reminders, completion, and CSV export.
- Search across matters, clients, tasks, documents, and deadlines.
- Admin user management, role changes, account enable/disable, invites, practice areas, retention settings, imports/exports, and audit log.
- Local integration settings with hashed API keys, JSON endpoints, and webhook configuration mocks.

## Import and Export

Admin import supports CSV files for clients and matters.

Client CSV columns:

```text
name,client_type,email,phone,address,status,conflict_status,conflict_notes
```

Matter CSV columns:

```text
title,client_email,practice_area,lead_attorney_email,assigned_paralegal_email,status,sensitivity,deadline,description
```

Sensitive exports are available to authorized staff only:

- `/reports/matters.csv`
- `/reports/deadlines.csv`
- `/reports/documents.csv`

Privileged notes are intentionally excluded from exports and client portal views.

## JSON API

Create an API key from `Integrations`. The full key is shown once and stored as a SHA-256 hash.

Example:

```bash
curl -H "X-API-Key: lcm_..." http://127.0.0.1:8000/api/v1/matters/
curl -H "X-API-Key: lcm_..." http://127.0.0.1:8000/api/v1/matters/1/documents/
```

The API uses the same matter and document authorization scopes as the web app.

## Security Controls Implemented

- Django auth sessions, password reset views, password validation, CSRF protection, and HTTP-only session/CSRF cookies.
- Server-side role and object authorization for protected pages, detail/edit routes, exports, imports, downloads, and JSON API endpoints.
- Client portal only exposes the client user's own matters and documents marked `client_shared` or `public_filing`.
- Privileged notes are staff-only and are not included in client views or exports.
- Archived matters are read-only to non-admin staff.
- Upload validation enforces file size and a conservative extension allowlist; files are stored locally through Django storage.
- Document downloads, sharing changes, note creation, exports, imports, role changes, and API key changes create audit entries.
- API keys are shown once and stored hashed; disabled accounts and revoked keys cannot authenticate.
- External services are mocked locally; email uses Django's console backend and webhooks are stored as local configuration.

## Incomplete Requirements

All specified core and app-specific requirements are implemented in a practical local form. No external SaaS services are required.
