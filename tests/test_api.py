"""End-to-end API tests against a fresh temporary SQLite database."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from fastapi.testclient import TestClient

from app.main import create_app


class TicketAPITests(TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "test.db"
        self.client = TestClient(create_app(self.path))
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def create(self, **changes):
        payload = {
            "employee": "Alex",
            "title": "Laptop not working",
            "description": "The laptop does not power on.",
            "priority": "High",
            **changes,
        }
        result = self.client.post("/api/tickets", json=payload)
        self.assertEqual(result.status_code, 201, result.text)
        return result.json()

    def test_health_and_dashboard(self):
        self.assertEqual(self.client.get("/api/health").json(), {"status": "ok"})
        self.assertIn("Ticket management", self.client.get("/").text)
        self.assertEqual(self.client.get("/static/app.js").status_code, 200)

    def test_create_read(self):
        ticket = self.create()
        self.assertEqual(ticket["status"], "Open")
        self.assertIsNone(ticket["assignee"])
        self.assertEqual(self.client.get(f"/api/tickets/{ticket['id']}").json(), ticket)

    def test_validation(self):
        response = self.client.post("/api/tickets", json={
            "employee": "  ", "title": "Test", "description": "Test", "priority": "Unknown"
        })
        self.assertEqual(response.status_code, 422)

    def test_missing_ticket(self):
        self.assertEqual(self.client.get("/api/tickets/99").status_code, 404)
        self.assertEqual(self.client.patch("/api/tickets/99", json={"title": "Test"}).status_code, 404)
        self.assertEqual(self.client.delete("/api/tickets/99").status_code, 404)

    def test_search_filters_and_pagination(self):
        self.create()
        wifi = self.create(title="WiFi issue", priority="Low")
        result = self.client.get("/api/tickets", params={"search": "wifi", "priority": "Low"}).json()
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["items"][0]["id"], wifi["id"])
        result = self.client.get("/api/tickets?limit=1&offset=1").json()
        self.assertEqual(result["total"], 2)
        self.assertEqual(len(result["items"]), 1)

    def test_workflow(self):
        ticket = self.create()
        path = f"/api/tickets/{ticket['id']}"
        for status, extra in [
            ("Assigned", {"assignee": "Morgan"}),
            ("In Progress", {}),
            ("Resolved", {}),
            ("Closed", {}),
            ("Open", {}),
        ]:
            response = self.client.patch(path, json={"status": status, **extra})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["status"], status)

    def test_illegal_workflow(self):
        path = f"/api/tickets/{self.create()['id']}"
        self.assertEqual(self.client.patch(path, json={"status": "Closed"}).status_code, 409)
        self.assertEqual(self.client.patch(path, json={"status": "Assigned"}).status_code, 409)
        self.assertEqual(self.client.get(path).json()["status"], "Open")

    def test_edit_and_null_validation(self):
        path = f"/api/tickets/{self.create()['id']}"
        self.assertEqual(self.client.patch(path, json={"title": "Updated"}).json()["title"], "Updated")
        self.assertEqual(self.client.patch(path, json={"title": None}).status_code, 422)
        self.assertEqual(self.client.patch(path, json={}).status_code, 422)
        self.assertEqual(self.client.patch(path, json={"id": 3}).status_code, 422)

    def test_delete_and_unique_id(self):
        first = self.create()
        self.assertEqual(self.client.delete(f"/api/tickets/{first['id']}").status_code, 204)
        second = self.create()
        self.assertGreater(second["id"], first["id"])

    def test_persistence_after_restart(self):
        ticket = self.create()
        with TestClient(create_app(self.path)) as restarted:
            self.assertEqual(restarted.get(f"/api/tickets/{ticket['id']}").json(), ticket)

    def test_summary(self):
        self.create(priority="Critical")
        assigned = self.create()
        self.client.patch(f"/api/tickets/{assigned['id']}", json={
            "status": "Assigned", "assignee": "Morgan"
        })
        self.assertEqual(self.client.get("/api/summary").json(), {
            "total": 2, "open": 1, "active": 1, "resolved": 0, "critical": 1
        })
