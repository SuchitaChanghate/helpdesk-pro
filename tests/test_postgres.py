"""Opt-in smoke test using a dedicated, disposable PostgreSQL test database."""
import os
import unittest
from uuid import uuid4
from unittest.mock import patch

from fastapi.testclient import TestClient
from app.database import Database
from app.main import create_app
from app.security import AuthRepository
from app.notifications import NotificationRepository

URL = os.getenv("HELPDESK_TEST_POSTGRES_URL")


@unittest.skipUnless(URL, "Set HELPDESK_TEST_POSTGRES_URL to a disposable PostgreSQL database")
class PostgresTests(unittest.TestCase):
    def test_postgres_round_trip(self):
        db = Database(URL)
        db.initialize()
        db.initialize()
        auth = AuthRepository(db)
        suffix = uuid4().hex
        admin_email = f"admin-{suffix}@example.com"
        engineer_email = f"engineer-{suffix}@example.com"
        password = "test-only-Password123"
        auth.create_user("CI Admin", admin_email, password, "admin")
        engineer = auth.create_user("CI Engineer", engineer_email, password, "engineer")
        with TestClient(create_app(URL), headers={"X-Helpdesk-Request":"1"}) as client:
            login = client.post("/api/auth/login", json={"email":admin_email,"password":password})
            self.assertEqual(login.status_code, 200, login.text)
            created = client.post("/api/tickets", json={"title":f"CI ticket {suffix}","description":"Smoke test","priority":"High"})
            self.assertEqual(created.status_code, 201, created.text)
            ticket = created.json()
            url = f"/api/tickets/{ticket['id']}"
            with patch.dict("os.environ", {"HELPDESK_EMAIL_ENABLED": "1"}):
                assigned = client.patch(url, json={"version":ticket["version"],"assignee_id":engineer["id"]})
            self.assertEqual(assigned.status_code, 200, assigned.text)
            self.assertEqual(assigned.json()["status"], "Assigned")
            self.assertEqual(client.get("/api/tickets", params={"search":suffix}).json()["total"],1)
            self.assertEqual(client.post(url+"/comments", json={"body":"PostgreSQL comment"}).status_code,201)
            self.assertEqual(len(client.get(url+"/activity").json()),3)
            repo = NotificationRepository(db)
            self.assertEqual(repo.list(engineer["id"])["items"][0]["kind"], "comment")
            email = repo.claim_email()
            self.assertEqual(email["email"], engineer_email)
            self.assertEqual(email["email_attempts"], 1)
            repo.finish_email(email, True)
            with db.connection() as conn:
                conn.execute("UPDATE tickets SET due_at=? WHERE id=?", ("2000-01-01T00:00:00+00:00",ticket["id"]))
            self.assertEqual(repo.escalate_overdue(), 1)
            self.assertEqual(repo.escalate_overdue(), 0)
            self.assertEqual(repo.list(engineer["id"])["items"][0]["kind"], "sla")
            upload = client.post(url+"/attachments", params={"filename":"ci-error.log"},
                                 content=b"PostgreSQL binary attachment",
                                 headers={"Content-Type":"application/octet-stream"})
            self.assertEqual(upload.status_code,201,upload.text)
            attachment=upload.json()
            self.assertEqual(client.get(url+"/attachments").json()[0]["id"],attachment["id"])
            self.assertEqual(client.get(url+f"/attachments/{attachment['id']}/download").content,
                             b"PostgreSQL binary attachment")
            self.assertEqual(client.delete(url+f"/attachments/{attachment['id']}").status_code,204)
            self.assertEqual(client.get(url+"/attachments").json(),[])
            skill = client.put(f"/api/engineers/{engineer['id']}/skills",json={"skills":["Network"]})
            self.assertEqual(skill.status_code,200,skill.text)
            triage = client.get(url+"/triage?category=Network").json()
            self.assertIn(engineer["id"],[r["id"] for r in triage["recommendations"]])
            current = client.get(url).json()
            review = client.post(url+"/triage/review",json={"version":current["version"],"category":"Network"})
            self.assertEqual(review.status_code,200,review.text)
            self.assertEqual(review.json()["category"],"Network")
            self.assertIsNotNone(review.json()["triage_reviewed_at"])
            report = client.get("/api/reports?category=Network").json()
            self.assertGreaterEqual(report["stats"]["overdue"], 1)
            self.assertIn(engineer["id"], [p["id"] for p in report["engineers"]])
            self.assertEqual(client.delete(url).status_code,204)
            self.assertTrue(client.get(url).json()["archived"])
            self.assertEqual(client.post("/api/auth/logout").status_code,204)
