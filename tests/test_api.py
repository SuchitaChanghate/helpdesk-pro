"""Integration tests against isolated SQLite databases; no real user data."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
import sqlite3

from fastapi.testclient import TestClient

from app.database import Database
from app.main import create_app
from app.security import AuthRepository, COOKIE_NAME, token_digest

PASSWORD = "testing-only-Password123!"
HEADERS = {"X-Helpdesk-Request": "1"}


class ServiceDeskTests(TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "test.db"
        self.db = Database(self.path)
        self.db.initialize()
        auth = AuthRepository(self.db)
        self.admin = auth.create_user("Admin", "admin@example.com", PASSWORD, "admin")
        self.engineer = auth.create_user("Engineer", "engineer@example.com", PASSWORD, "engineer")
        self.employee = auth.create_user("Employee", "employee@example.com", PASSWORD)
        self.other = auth.create_user("Other", "other@example.com", PASSWORD)
        self.app = create_app(self.path)
        self.clients = {}
        for account in [self.admin, self.engineer, self.employee, self.other]:
            c = TestClient(self.app, headers=HEADERS)
            self.addCleanup(c.close)
            # Establish isolated sessions for authorization tests.
            c.cookies.set(COOKIE_NAME, auth.session(account["id"]))
            self.clients[account["role"] if account != self.other else "other"] = c
        self.a, self.e, self.u, self.o = (self.clients[k] for k in ("admin", "engineer", "employee", "other"))

    def create(self, **changes):
        r = self.u.post("/api/tickets", json={
            "title": "Laptop not working", "description": "Power light is off.",
            "priority": "High", **changes
        })
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()

    def patch(self, client, ticket, **changes):
        return client.patch(f"/api/tickets/{ticket['id']}", json={"version": ticket["version"], **changes})

    def test_health_dashboard_and_auth(self):
        with TestClient(self.app, headers=HEADERS) as c:
            self.assertEqual(c.get("/api/health").status_code, 200)
            self.assertIn("Ticket management", c.get("/").text)
            self.assertEqual(c.get("/api/tickets").status_code, 401)
            bad = c.post("/api/auth/login", json={"email": "employee@example.com", "password": "wrong"})
            self.assertEqual(bad.status_code, 401)
            good = c.post("/api/auth/login", json={"email": "employee@example.com", "password": PASSWORD})
            self.assertEqual(good.status_code, 200)
            self.assertIn("HttpOnly", good.headers["set-cookie"])
            self.assertIn("SameSite=strict", good.headers["set-cookie"])
            self.assertNotIn("password_hash", good.json())
            token = c.cookies.get(COOKIE_NAME)
            with self.db.connection() as db:
                self.assertIsNotNone(db.execute("SELECT 1 FROM sessions WHERE token_hash=?", (token_digest(token),)).fetchone())
                self.assertIsNone(db.execute("SELECT 1 FROM sessions WHERE token_hash=?", (token,)).fetchone())
            self.assertEqual(c.get("/api/auth/me").json()["id"], self.employee["id"])
            self.assertEqual(c.post("/api/auth/logout").status_code, 204)
            self.assertEqual(c.get("/api/auth/me").status_code, 401)

    def test_csrf_required(self):
        self.assertEqual(self.u.post("/api/tickets", headers={"X-Helpdesk-Request": ""}, json={
            "title": "Test", "description": "Test"
        }).status_code, 403)

    def test_registration_and_admin_permissions(self):
        data = {"name": "New", "email": "new@example.com", "password": PASSWORD}
        self.assertEqual(self.u.post("/api/auth/register", json={**data, "role": "admin"}).status_code, 422)
        response = self.u.post("/api/auth/register", json=data)
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.json()["role"], "employee")
        self.assertEqual(self.u.post("/api/auth/register", json=data).status_code, 409)
        self.assertEqual(self.u.get("/api/users").status_code, 403)
        self.assertEqual(self.u.post("/api/users", json={**data, "role": "admin"}).status_code, 403)
        self.assertEqual(self.a.get("/api/users?role=engineer").json()[0]["id"], self.engineer["id"])

    def test_visibility_and_summary(self):
        ticket = self.create()
        url = f"/api/tickets/{ticket['id']}"
        self.assertEqual(self.u.get(url).status_code, 200)
        self.assertEqual(self.o.get(url).status_code, 404)
        self.assertEqual(self.e.get(url).status_code, 404)
        self.assertEqual(self.o.get(url + "/comments").status_code, 404)
        self.assertEqual(self.o.get(url + "/activity").status_code, 404)
        self.assertEqual(self.o.get("/api/tickets").json()["total"], 0)
        self.assertEqual(self.o.get("/api/summary").json()["total"], 0)
        self.assertEqual(self.a.get("/api/summary").json()["total"], 1)
        self.assertEqual(self.o.patch(url, json={"version": 1, "title": "Unauthorized"}).status_code, 404)

    def test_role_workflow(self):
        ticket = self.create()
        self.assertEqual(self.patch(self.u, ticket, assignee_id=self.engineer["id"]).status_code, 403)
        self.assertEqual(self.patch(self.a, ticket, assignee_id=self.employee["id"]).status_code, 409)
        assigned = self.patch(self.a, ticket, assignee_id=self.engineer["id"]).json()
        self.assertEqual(assigned["status"], "Assigned")
        self.assertEqual(self.e.get(f"/api/tickets/{ticket['id']}").status_code, 200)
        self.assertEqual(self.patch(self.e, assigned, title="Unauthorized").status_code, 403)
        self.assertEqual(self.patch(self.e, assigned, status="Closed").status_code, 409)
        progress = self.patch(self.e, assigned, status="In Progress").json()
        resolved = self.patch(self.e, progress, status="Resolved").json()
        closed = self.patch(self.u, resolved, status="Closed").json()
        reopened = self.patch(self.u, closed, status="Open").json()
        self.assertEqual(reopened["status"], "Open")
        self.assertIsNone(reopened["assignee_id"])
        self.assertEqual(reopened["version"], 6)

    def test_stale_update_and_validation(self):
        ticket = self.create()
        self.assertEqual(self.patch(self.u, ticket, title="Updated").status_code, 200)
        self.assertEqual(self.patch(self.u, ticket, title="Stale").status_code, 409)
        self.assertEqual(self.patch(self.u, {**ticket, "version": 2}, title=None).status_code, 422)
        self.assertEqual(self.u.post("/api/tickets", json={"title": " ", "description": "Test"}).status_code, 422)

    def test_comments_history_archive(self):
        ticket = self.create()
        url = f"/api/tickets/{ticket['id']}"
        self.assertEqual(self.u.post(url+"/comments", json={"body":"Adding details"}).status_code, 201)
        self.assertEqual(self.a.get(url+"/comments").json()[0]["author"], "Employee")
        self.assertEqual(self.a.get(url+"/activity").json()[0]["action"], "Commented")
        self.assertEqual(self.o.post(url+"/comments", json={"body":"Not allowed"}).status_code, 404)
        self.assertEqual(self.u.delete(url).status_code, 403)
        self.assertEqual(self.a.delete(url).status_code, 204)
        self.assertEqual(self.u.get(url).status_code, 404)
        self.assertEqual(self.a.get("/api/tickets").json()["total"], 0)
        self.assertEqual(self.a.get("/api/tickets?archived=true").json()["total"], 1)
        self.assertEqual(self.a.get(url+"/activity").json()[0]["action"], "Archived")
        self.assertEqual(self.a.get(url+"/comments").json()[0]["body"], "Adding details")

    def test_sla_search_and_pagination(self):
        critical = self.create(title="VPN issue", priority="Critical")
        self.create(title="Wifi issue", priority="Low")
        self.assertEqual(self.u.get("/api/tickets?search=VPN&priority=Critical").json()["total"], 1)
        self.assertEqual(len(self.u.get("/api/tickets?limit=1").json()["items"]), 1)
        from datetime import datetime
        self.assertEqual((datetime.fromisoformat(critical["due_at"])-datetime.fromisoformat(critical["created_at"])).total_seconds(), 14400)
        with self.db.connection() as db:
            db.execute("UPDATE tickets SET due_at=? WHERE id=?", ("2000-01-01T00:00:00+00:00", critical["id"]))
        self.assertEqual(self.u.get("/api/summary").json()["overdue"], 1)
        self.assertEqual(self.u.get("/api/tickets?overdue=true").json()["total"], 1)

    def test_persistence_after_restart(self):
        ticket = self.create()
        with TestClient(create_app(self.path), headers=HEADERS) as restarted:
            restarted.cookies.set(COOKIE_NAME, self.u.cookies.get(COOKIE_NAME))
            self.assertEqual(restarted.get(f"/api/tickets/{ticket['id']}").json(), ticket)


class MigrationTests(TestCase):
    def test_legacy_ticket_preserved(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "legacy.db"
            raw = sqlite3.connect(path)
            raw.execute("""CREATE TABLE tickets (id INTEGER PRIMARY KEY AUTOINCREMENT,
                employee TEXT NOT NULL,title TEXT NOT NULL,description TEXT NOT NULL,
                priority TEXT NOT NULL,status TEXT NOT NULL,assignee TEXT,created_at TEXT NOT NULL,updated_at TEXT NOT NULL)""")
            raw.execute("INSERT INTO tickets VALUES (1,'Legacy','Old ticket','Old text','High','Open',NULL,?,?)",
                        ("2026-01-01T00:00:00+00:00","2026-01-01T00:00:00+00:00"))
            raw.commit();raw.close()
            db=Database(path);db.initialize();db.initialize()
            with db.connection() as connection:
                row=connection.execute("SELECT * FROM tickets WHERE id=1").fetchone()
                self.assertEqual(row["title"],"Old ticket")
                self.assertEqual(row["due_at"],"2026-01-01T08:00:00+00:00")
                self.assertIsNone(row["created_by"])
