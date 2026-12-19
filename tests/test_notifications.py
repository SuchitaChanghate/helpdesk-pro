"""Notification access, deduplication, escalation and durable email retry tests."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.database import Database
from app.main import create_app
from app.notifications import NotificationRepository
from app.security import AuthRepository, COOKIE_NAME
from app.worker import run_cycle

PASSWORD = "testing-only-Password123!"
HEADERS = {"X-Helpdesk-Request": "1"}


class NotificationTests(TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        db = Database(Path(self.directory.name) / "test.db")
        self.db = db
        db.initialize()
        self.repo = NotificationRepository(db)
        self.auth = AuthRepository(db)
        self.admin = self.auth.create_user("Admin", "admin@example.com", PASSWORD, "admin")
        self.engineer = self.auth.create_user("Engineer", "engineer@example.com", PASSWORD, "engineer")
        self.employee = self.auth.create_user("Employee", "employee@example.com", PASSWORD)
        self.other = self.auth.create_user("Other", "other@example.com", PASSWORD)
        app = create_app(db.path)
        clients = []
        for account in (self.admin, self.engineer, self.employee, self.other):
            client = TestClient(app, headers=HEADERS)
            self.addCleanup(client.close)
            client.cookies.set(COOKIE_NAME, self.auth.session(account["id"]))
            clients.append(client)
        self.a, self.e, self.u, self.o = clients

    def create(self):
        response = self.u.post("/api/tickets", json={"title":"VPN issue","description":"No access","priority":"Critical"})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def assign(self, ticket):
        response = self.a.patch(f"/api/tickets/{ticket['id']}", json={"version":ticket["version"],"assignee_id":self.engineer["id"]})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def inbox(self, client):
        response=client.get("/api/notifications")
        self.assertEqual(response.status_code,200,response.text)
        return response.json()

    def test_assignment_comment_status_and_access(self):
        ticket=self.create()
        self.assertEqual(self.inbox(self.a)["items"][0]["kind"],"created")
        self.assertEqual(self.inbox(self.o)["unread"],0)
        assigned=self.assign(ticket)
        items=self.inbox(self.e)["items"]
        self.assertEqual([item["kind"] for item in items],["assigned"])
        notice=items[0]["id"]
        self.assertEqual(self.o.post(f"/api/notifications/{notice}/read").status_code,404)
        self.assertEqual(self.e.post(f"/api/notifications/{notice}/read",headers={"X-Helpdesk-Request":""}).status_code,403)
        self.assertEqual(self.e.post(f"/api/notifications/{notice}/read").status_code,204)
        self.assertEqual(self.e.post(f"/api/notifications/{notice}/read").status_code,204)
        self.assertEqual(self.inbox(self.e)["unread"],0)
        self.assertEqual(self.e.get("/api/notifications?unread=true").json()["total"],0)
        path=f"/api/tickets/{ticket['id']}"
        updated=self.e.patch(path,json={"version":assigned["version"],"status":"In Progress"}).json()
        self.assertEqual(self.e.patch(path,json={"version":updated["version"],"status":"Resolved"}).status_code,200)
        self.assertEqual(self.inbox(self.u)["items"][0]["kind"],"status")
        self.assertEqual(self.u.post(path+"/comments",json={"body":"Thanks"}).status_code,201)
        self.assertEqual(self.inbox(self.e)["items"][0]["kind"],"comment")
        self.assertEqual(self.u.post("/api/notifications/read-all").json()["updated"],3)
        self.assertEqual(self.inbox(self.u)["unread"],0)
        self.assertEqual(self.inbox(self.o)["total"],0)

    def test_sla_escalates_once_and_records_history(self):
        ticket=self.assign(self.create())
        with self.db.connection() as db:
            db.execute("UPDATE tickets SET due_at=? WHERE id=?",("2000-01-01T00:00:00+00:00",ticket["id"]))
        self.assertEqual(run_cycle(self.repo)["escalated"],1)
        self.assertEqual(run_cycle(self.repo)["escalated"],0)
        for client in (self.a,self.e,self.u):
            self.assertEqual(sum(x["kind"]=="sla" for x in self.inbox(client)["items"]),1)
        self.assertEqual(self.inbox(self.o)["total"],0)
        history=self.a.get(f"/api/tickets/{ticket['id']}/activity").json()
        self.assertTrue(any(x["actor"]=="System" and x["action"]=="SLA escalated" for x in history))
        with self.db.connection() as db:
            db.execute("UPDATE tickets SET due_at=? WHERE id=?",("2000-01-02T00:00:00+00:00",ticket["id"]))
        self.assertEqual(self.repo.escalate_overdue(),1)
        self.assertEqual(sum(x["kind"]=="sla" for x in self.inbox(self.a)["items"]),2)

    def test_resolved_archived_and_not_yet_due_excluded(self):
        resolved=self.assign(self.create())
        path=f"/api/tickets/{resolved['id']}"
        progress=self.e.patch(path,json={"version":resolved["version"],"status":"In Progress"}).json()
        self.assertEqual(self.e.patch(path,json={"version":progress["version"],"status":"Resolved"}).status_code,200)
        archived=self.create()
        self.assertEqual(self.a.delete(f"/api/tickets/{archived['id']}").status_code,204)
        active=self.create()
        with self.db.connection() as db:
            for ticket_id in (resolved["id"],archived["id"]):
                db.execute("UPDATE tickets SET due_at=? WHERE id=?",("2000-01-01T00:00:00+00:00",ticket_id))
        self.assertEqual(self.repo.escalate_overdue(),0)
        self.assertTrue(active["due_at"]>"2000")

    def test_email_disabled_by_default_and_retry(self):
        with patch.dict("os.environ",{"HELPDESK_EMAIL_ENABLED":"0"}):
            self.create()
        self.assertIsNone(self.repo.claim_email())
        with patch.dict("os.environ",{"HELPDESK_EMAIL_ENABLED":"1"}):
            self.create()
        class Failing:
            def send(self,item):
                raise OSError("fake SMTP failure")
        self.assertEqual(run_cycle(self.repo,Failing())["email_failed"],1)
        self.assertIsNone(self.repo.claim_email()) # Backoff prevents immediate retry.
        with self.db.connection() as db:
            db.execute("UPDATE notifications SET next_attempt_at=? WHERE email_state='pending'",("2000-01-01T00:00:00+00:00",))
        sent=[]
        class Working:
            def send(self,item):
                sent.append(item["email"])
        self.assertEqual(run_cycle(self.repo,Working())["email_sent"],1)
        self.assertEqual(sent,["admin@example.com"])
        self.assertIsNone(self.repo.claim_email())

    def test_email_lease_ownership_and_terminal_failure(self):
        with patch.dict("os.environ",{"HELPDESK_EMAIL_ENABLED":"1"}):
            self.create()
        first=self.repo.claim_email()
        self.assertIsNotNone(first)
        self.assertIsNone(self.repo.claim_email())
        with self.db.connection() as db:
            db.execute("UPDATE notifications SET lease_until=? WHERE id=?",("2000-01-01T00:00:00+00:00",first["id"]))
        second=self.repo.claim_email()
        self.assertEqual(second["email_attempts"],2)
        self.assertNotEqual(first["lease_token"],second["lease_token"])
        self.repo.finish_email(first,True) # Stale lease cannot finalize.
        self.repo.finish_email(second,False)
        with self.db.connection() as db:
            db.execute("UPDATE notifications SET next_attempt_at=? WHERE id=?",("2000-01-01T00:00:00+00:00",first["id"]))
        third=self.repo.claim_email()
        self.assertEqual(third["email_attempts"],3)
        self.repo.finish_email(third,False)
        self.assertIsNone(self.repo.claim_email())
        with self.db.connection() as db:
            self.assertEqual(db.execute("SELECT email_state FROM notifications WHERE id=?",(first["id"],)).fetchone()["email_state"],"failed")
