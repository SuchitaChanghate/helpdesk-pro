# HelpDesk Pro

A Python-first IT service desk learning project. Employees report technical issues; engineers can be assigned and move tickets through a defined workflow. The initial release is a working, local-only MVP.

## Features

- Create, view, search, filter, edit and delete tickets.
- Assign an engineer and enforce valid ticket status changes.
- Track priority and status counts on a browser dashboard.
- Persist data in SQLite, even after the application restarts.
- Experiment with documented REST APIs using Swagger UI.
- Validate inputs and return meaningful 404, 409 and 422 errors.

## Run on Windows (PowerShell / VS Code)

Prerequisites: Python 3.11+ and Git. From the project folder:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m uvicorn app.main:app --reload
```

Open **http://127.0.0.1:8000** for the dashboard or **http://127.0.0.1:8000/docs** for Swagger API documentation. Stop the server with Ctrl+C.

If PowerShell blocks activation, run the virtual environment's Python directly:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

On macOS/Linux, replace the activation command with `source .venv/bin/activate`.

SQLite requires no separate database installation. A `helpdesk.db` database is created automatically on startup. Set `HELPDESK_DB_PATH` to use another local database file.

## API

| Method | Route | Purpose |
| --- | --- | --- |
| GET | /api/health | Health check |
| GET | /api/summary | Ticket counts |
| POST | /api/tickets | Create |
| GET | /api/tickets | List, filter, search, paginate |
| GET | /api/tickets/{id} | Fetch one |
| PATCH | /api/tickets/{id} | Update fields / workflow |
| DELETE | /api/tickets/{id} | Delete |

Example POST body (use Swagger's Try it out):

```json
{
  "employee": "Alex",
  "title": "Laptop won't start",
  "description": "The power light does not turn on.",
  "priority": "High"
}
```

A new ticket starts as Open. To assign it, PATCH the returned ticket ID with:

```json
{
  "status": "Assigned",
  "assignee": "Morgan"
}
```

The normal progression is Open → Assigned → In Progress → Resolved → Closed. The service also permits selected backward steps and reopening a closed ticket. Assigned, In Progress, Resolved and Closed tickets require an engineer.

## Architecture and learning path

```text
Browser / Swagger
        |
        v
app/main.py        HTTP routes, status codes, exception handlers
        |
        v
app/schemas.py     Pydantic models, enums, data validation
app/service.py     Workflow and business rules, classes and custom exceptions
        |
        v
app/repository.py  CRUD and parameterized SQL queries
        |
        v
app/database.py    SQLite connections, transactions and schema
```

The project demonstrates functions, classes, modules, type annotations, context managers, decorators, validation, REST, SQL, exceptions, and automated testing in one application.

## Tests

```powershell
python -m pip install -r requirements-dev.txt
python -m unittest discover -v
```

Tests use temporary databases so the user's saved tickets are not modified.

## Git workflow

The initial commit is the local MVP. Use a branch for each subsequent improvement:

```powershell
git switch -c feature/postgresql
git status
# Make and test changes, then:
git add .
git commit -m "feat: support PostgreSQL storage"
git push -u origin feature/postgresql
```

## Next milestones

1. PostgreSQL, SQLAlchemy and migration tooling.
2. User accounts, secure password hashing and role-based authorization.
3. Comments, ticket history and audit trail.
4. SLA rules, automated assignment and notifications.
5. CI, Docker and deployment.

**Limitations:** This release is designed for local learning. No authentication, authorization, audit history, production migrations or concurrent workflow guarantees are present. Anyone able to access the API can read or modify tickets; do not expose it publicly or store real employee information yet.
