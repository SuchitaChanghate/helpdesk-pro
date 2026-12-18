# HelpDesk Pro — Advanced Service Desk (v0.2)

A Python-first service desk application for learning real backend development. This release extends v0.1 with accounts, role-based permissions, audit history, comments, service-level deadlines, PostgreSQL support and automated checks.

## Run locally on Windows

From your cloned project directory:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m app.manage create-admin --name "Administrator" --email "admin@example.com"
python -m uvicorn app.main:app --reload
```

The admin command prompts you for your own password (12 or more characters). There are no default credentials. Open **http://127.0.0.1:8000**. Sign in with the administrator account, choose **Team management**, and create an engineer account. Employees can register using the sign-in screen.

If PowerShell blocks activation, use `.\.venv\Scripts\python.exe` in place of `python`. On macOS/Linux activate with `source .venv/bin/activate`.

### Roles and workflow

| Role | What they can do |
| --- | --- |
| Employee | Create/view own tickets, edit own open tickets, comment, close resolved requests and reopen closed requests |
| Engineer | View assigned tickets and own requests, progress assigned tickets, comment |
| Administrator | View all tickets, assign engineers, manage accounts, archive tickets and inspect retained history |

Typical flow: employee creates ticket (Open) → admin assigns engineer (Assigned) → engineer starts (In Progress) → engineer fixes issue (Resolved) → employee closes (Closed). A closed request can be reopened. Admin archives tickets without destroying their comments or history.

### SLA deadlines

These are example project rules, not real contractual commitments. Deadlines use elapsed UTC hours from creation, not business hours. Changing the priority recalculates the deadline from the original creation time.

| Priority | Resolution deadline |
| --- | --- |
| Critical | 4 hours |
| High | 8 hours |
| Medium | 24 hours |
| Low | 72 hours |

Dashboard shows overdue active requests; resolved/closed and archived tickets are excluded from the overdue count.

## Database

SQLite is the default. The existing v0.1 database is upgraded in place on startup, retaining old ticket data. **Back up helpdesk.db before upgrading.** Legacy tickets without accounts remain available to an admin; legacy names are preserved, and a real engineer account must be selected before continuing an assigned ticket's workflow. This is a schema migration, not a data transfer from SQLite into PostgreSQL.

### Optional PostgreSQL (pgAdmin / psql)

1. Create an empty PostgreSQL database and a dedicated login with privileges on that database and its schema. Use a strong password.
2. In PowerShell:

```powershell
python -m pip install -r requirements-postgres.txt
$env:HELPDESK_DATABASE_URL = "postgresql://helpdesk_user:YOUR_PASSWORD@localhost:5432/helpdesk"
python -m app.manage create-admin --name "Administrator" --email "admin@example.com"
python -m uvicorn app.main:app --reload
```

Replace the username, password and database name with your actual values. URL-encode special characters in the password. Do not commit a real URL, credentials, or database file to GitHub. Clear the environment variable with `Remove-Item Env:HELPDESK_DATABASE_URL` to use SQLite again. The PostgreSQL database is separate from the existing SQLite database.

## REST API

Swagger UI: **http://127.0.0.1:8000/docs**.

For write requests in Swagger, enter `1` in the `X-Helpdesk-Request` header. Login first; Swagger and dashboard use the same browser session cookie.

| Method | Endpoint | Purpose |
| --- | --- | --- |
| POST | /api/auth/register | Employee registration |
| POST | /api/auth/login | Sign in |
| POST | /api/auth/logout | Sign out |
| GET | /api/auth/me | Current account |
| GET / POST | /api/users | Admin-only account listing and creation |
| GET / POST | /api/tickets | Scoped list/filter and create |
| GET / PATCH / DELETE | /api/tickets/{id} | Read, update, archive |
| GET / POST | /api/tickets/{id}/comments | Discussion |
| GET | /api/tickets/{id}/activity | Audit history |
| GET | /api/summary | Role-scoped dashboard metrics |

PATCH requires the ticket's current `version`. A stale update receives HTTP 409 instead of overwriting another user's changes.

## Project structure

```text
app/
  main.py         HTTP routes, middleware, dependencies, cookies
  schemas.py      Pydantic contracts, enums and field validation
  security.py     PBKDF2 password hashing, session tokens and account queries
  service.py      Workflow rules and role-based field permissions
  repository.py   CRUD, authorization-scoped SQL and transactional audit
  database.py     SQLite / PostgreSQL connection adapter
  migrations.py   Idempotent schema evolution and SLA deadline logic
  manage.py       Administrator bootstrap command
  static/         Browser dashboard, login and team management
tests/            SQLite API and migration tests, optional PostgreSQL smoke test
.github/workflows/ci.yml   Automated CI checks
```

## Tests

```powershell
python -m pip install -r requirements-dev.txt
python -m unittest discover -v
```

SQLite tests use temporary databases. For the PostgreSQL smoke test, install PostgreSQL requirements and set `HELPDESK_TEST_POSTGRES_URL` to a **disposable test database**, never a live or personal database. The test creates test users, a ticket and history. GitHub Actions is configured for a disposable PostgreSQL service.

## Development and security boundaries

This is a local learning application, not a production-ready identity or IT service-management system. Passwords are salted and hashed using PBKDF2-HMAC-SHA256; session tokens are random, stored as hashes, expire after 12 hours, and are sent using HttpOnly/SameSite cookies. Write operations require a custom header with no CORS enabled. See [OWASP password storage](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html) and [OWASP CSRF prevention](https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html).

Before real deployment: enforce HTTPS and set `HELPDESK_SECURE_COOKIE=1`, restrict registration, implement account recovery and password changes, login rate limits, centralized logging, retention rules, audit export, monitoring, production migration tooling and a security review. No actual alerts or scheduled escalations are sent; SLA status is calculated on request. The PostgreSQL path requires a live integration test, and browser workflow testing requires opening the dashboard locally.

## Next milestone

Notification jobs, attachments, automated SLA escalation and account recovery. Work on isolated feature branches, run tests, and use pull requests to review changes.
