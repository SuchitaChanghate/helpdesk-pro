# HelpDesk Pro — Knowledge Assistant (v0.7)

A Python-first service desk application for learning real backend development. Includes accounts, role-based permissions, ticket comments, audit history, SQLite/PostgreSQL, automated notifications, SLA escalation, file attachments, intelligent ticket triage and CI checks.

## Run locally on Windows

From your cloned project directory:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m app.manage create-admin --name "Administrator" --email "admin@example.com"
python -m app.start
```

The admin command prompts you for your own password (12 or more characters). There are no default credentials. Keep PowerShell open. The launcher opens your browser when ready. If port 8000 is busy, it selects a free port without stopping any existing process. Use the printed HelpDesk Pro URL if the browser does not open. Press Ctrl+C only when finished. Sign in with the administrator account, choose **Team management**, and create an engineer account. Employees can register using the sign-in screen.

If PowerShell blocks activation, use `.\.venv\Scripts\python.exe` in place of `python`. On macOS/Linux activate with `source .venv/bin/activate`.

For later starts, run `python -m app.start` in the activated environment. Use `python -m app.start --no-browser` to print the URL without launching a browser. For a health check, append `api/health` to the printed URL.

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

## Notifications and SLA worker

The dashboard has a Notifications inbox and an unread count, refreshed every 20 seconds. Alerts are saved when a ticket is created, assigned, changes status or receives a comment. The actor does not receive their own alert. Administrators are notified of new tickets; the requester and assigned engineer receive relevant ticket events.

Start the worker in a second terminal (use the same virtual environment and database settings as the API):

```powershell
python -m app.worker --interval 30
```

It scans every 30 seconds and records one escalation per ticket/deadline when an active ticket becomes overdue. Administrators, the requester and assigned engineer receive an alert; the ticket activity history records a system event. Changing a deadline can produce a new escalation, but restarting the worker or repeating a scan does not duplicate the same event. For a single scan:

```powershell
python -m app.worker --once
```

### Optional email delivery

Email is off by default; the in-app inbox works without SMTP. Only events created when email is enabled are queued for email. Configure SMTP using your provider's credentials and sender address. Test with a dedicated development mailbox using accounts/addresses you control.

Set these environment variables in both API and worker terminals (or launch them from shells inheriting the same configuration):

```powershell
$env:HELPDESK_EMAIL_ENABLED = "1"
$env:HELPDESK_SMTP_HOST = "YOUR_SMTP_SERVER"
$env:HELPDESK_SMTP_PORT = "587"
$env:HELPDESK_SMTP_MODE = "starttls"
$env:HELPDESK_SMTP_FROM = "YOUR_VERIFIED_SENDER"
$env:HELPDESK_SMTP_USERNAME = "YOUR_SMTP_USERNAME"
$env:HELPDESK_SMTP_PASSWORD = "YOUR_SMTP_PASSWORD"
```

Use your provider's actual values; never commit SMTP passwords. If the provider uses implicit TLS, set mode to `ssl` and the appropriate port (commonly 465). Restart the API and worker. The worker claims queued emails using a timed lease and retries failures up to three attempts, with 30s then 60s backoff. The notification inbox is independent of delivery success. SMTP cannot guarantee exactly-once delivery: a crash after acceptance by the server can cause a duplicate retry. No real email credentials are included; do not enable mail for unverified user addresses in a public deployment.



## Ticket attachments

Open an existing ticket from the dashboard and use **Attachments** to upload screenshots, error logs, or supporting documents. You can download files only when you can access the ticket. The uploader or an administrator can remove an attachment; archived tickets are read-only and available to administrators.

- Allowed extensions: PNG, JPG/JPEG, PDF, UTF-8 TXT, LOG and CSV. Extension, signature/basic content and filename checks reject common invalid uploads.
- Each file: 5 MiB maximum. Each ticket: up to 10 active files and 25 MiB total.
- SQLite BLOB / PostgreSQL BYTEA storage keeps the bytes and metadata in one transaction with ticket version, history and notifications. Files are not exposed through a public URL; protected downloads use a forced attachment response.
- SHA-256 checks the stored bytes on download. Removing an attachment clears its active binary data but preserves metadata and audit history; database pages and backups may retain earlier bytes.

The upload endpoint accepts a raw binary body rather than multipart. In Swagger, send the filename as a query parameter, choose the file for the octet-stream request body, and set `X-Helpdesk-Request: 1`. The browser dashboard does this automatically.

These checks are not malware scanning or complete document validation. Treat uploaded files as untrusted, and use only test data. A production deployment needs antivirus/content scanning, request and storage rate limits, retention policies and reviewed object storage for larger files. See the [OWASP File Upload Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/File_Upload_Cheat_Sheet.html).

## Intelligent ticket triage

In **Team management**, choose an engineer and save their technical skills. Create a ticket, then open **Manage → Intelligent triage** to view the suggested category, suggested priority and model score. An administrator can confirm or correct the category, accept or override priority and choose a recommended engineer. Confirming the review records an audit event and uses the existing assignment, notification and SLA rules.

- Categories: Hardware, Network, Software, Access, Security and Other. The initial predicted category is tentative; an administrator confirms it. Filter the ticket list by category.
- A local scikit-learn TF-IDF vectorizer and logistic regression model learns from 75 synthetic examples in `app/data/triage_examples.json`. Weak or ambiguous signals fall back to Other. No external AI API or token is required; ticket text stays in the application.
- The displayed raw model score is not a calibrated probability of correctness. This small English-language demonstration dataset has not been validated against real support tickets.
- Priority suggestions use impact-related phrases, not a trained severity model. The submitted priority and its SLA remain unchanged unless a user explicitly updates priority; verify negation, context and actual business impact.
- Engineer recommendations match administrator-configured skills and rank by count of active assigned tickets, with a deterministic tie-breaker. They do not measure availability, shift scheduling or complexity. No engineer is assigned automatically.
- Edits to the title or description refresh suggestions and clear the review marker without replacing a previously chosen category. Legacy tickets get suggestions on demand; viewing them does not write to the database.

## Service analytics

Sign in as an administrator and open **Analytics**. Pick a 7, 30 or 90 day window and an optional category. Refresh recalculates the report. CSV contains ticket rows. Excel includes the summary, ticket rows, engineer results and daily intake. Both downloads query the same filters at download time and omit ticket descriptions, comments and files.

- The period covers creation dates in UTC, including today. Archived tickets are excluded. The view shows the current state of those tickets, so older backlog falls outside the selected period.
- The resolution SLA percentage is 100 × on-time resolutions / measured resolutions. Pending tickets and unknown historical outcomes are excluded. No measured tickets displays a dash. A resolution exactly at the deadline counts as on time.
- New resolutions save their timestamp, deadline and assigned engineer together. Closing preserves them. Reopening clears them until the next resolution. Resolution hours run from original creation to latest resolution. Older completed tickets without a snapshot remain unknown.
- Workload shows active assignments and completed work by engineer for this selection. It does not account for complexity or shift length. Unassigned and unattributed work remains in overall totals.
- The report and exports are generated in memory for small teams. For large datasets, move summaries into SQL and stream the exports.

## AI assistant and retrieval-augmented generation

Sign in and choose **AI assistant**. Try “My VPN keeps timing out”. Expand **Source** to check the original guide. **Draft ticket** copies only your question into the normal ticket editor. Review it and click Save ticket if you want to submit it.

The default mode searches ten bundled support guides and displays the matching article verbatim. It works without a paid API or an installed language model. To turn on generative answers, install [Ollama](https://ollama.com/download/windows), start it locally and run these commands in the activated environment after stopping any existing HelpDesk server:

```powershell
ollama pull qwen2.5:3b
$env:HELPDESK_OLLAMA_MODEL = "qwen2.5:3b"
python -m app.start
```

Use a downloaded local model. The environment setting applies to the current PowerShell session. Remove it with `Remove-Item Env:HELPDESK_OLLAMA_MODEL` and restart the app to return to guide-only answers. Look for **AI response** to confirm generation. If the local service is busy, unreachable or returns an invalid response, the guide is shown directly. A cold model may need to warm up before the 20-second network timeout.

- Retrieval uses TF-IDF over English article titles and keywords. A weak or ambiguous match offers a ticket draft. It can miss paraphrases. Edit `app/data/knowledge.json` and restart the server to refresh the index. Only include material appropriate for every signed-in user.
- When enabled, the app passes the question and the best matching guide to the Ollama chat endpoint on 127.0.0.1:11434. No ticket records, attachments or prior messages are retrieved. Do not enter secrets. Model answers may contain mistakes. Check the original guide before acting.
- The browser keeps the last ten exchanges in memory and clears them on logout or reload. Questions are independent. HelpDesk does not save a chat transcript. The assistant has no tools to run commands or change tickets.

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

Append `docs` to the printed dashboard URL to open Swagger UI.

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
| GET / POST | /api/tickets/{id}/attachments | List and upload file |
| GET | /api/tickets/{id}/attachments/{attachment_id}/download | Permission-checked download |
| DELETE | /api/tickets/{id}/attachments/{attachment_id} | Remove attachment |
| GET / PUT | /api/engineers/skills (GET), /api/engineers/{engineer_id}/skills (PUT) | Admin-only skill profiles |
| GET | /api/tickets/{id}/triage | Scoped suggestions, admin-only engineer recommendations |
| POST | /api/tickets/{id}/triage/review | Admin confirms category and optional priority/assignment with current version |
| POST | /api/assistant | Signed-in support question (1–600 characters), answer mode and matching guide |
| GET | /api/reports | Admin analytics. Optional days (1–90), category and format (json, csv, xlsx) |
| GET | /api/summary | Role-scoped dashboard metrics |
| GET | /api/notifications | Current user's inbox and unread count |
| POST | /api/notifications/{id}/read | Mark a notification read |
| POST | /api/notifications/read-all | Mark all owned notifications read |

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
  notifications.py Durable inbox, SLA events and email outbox
  worker.py       Periodic SLA scan, SMTP delivery and retries
  attachments.py  Binary upload, file validation, private storage and quotas
  assistant.py    Article retrieval, local Ollama generation and fallback
  reports.py      SLA calculations, workload, CSV and Excel downloads
  triage.py       Local classifier, priority rules and skill ranking
  data/           Synthetic training examples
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

### Browser test (optional)

```powershell
python -m pip install -r requirements-browser.txt
python -m playwright install chromium
$env:HELPDESK_RUN_BROWSER_TESTS = "1"
python -m unittest tests.test_browser -v
```

Runs a local server against a temporary database, signs in, creates a ticket, uploads a file, downloads and compares its bytes, then removes it, configures engineer skills and confirms intelligent triage. CI runs this separately from the database tests.
