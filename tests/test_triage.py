"""Local classification, advisory priority, review and skill routing."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from fastapi.testclient import TestClient
from app.database import Database
from app.main import create_app
from app.security import AuthRepository, COOKIE_NAME
from app.triage import classify
from app.migrations import deadline


class TriageTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db = Database(Path(directory.name) / "test.db")
        self.db.initialize()
        auth = AuthRepository(self.db)
        accounts = [auth.create_user(name, f"{name.lower()}@example.com", "test-only-Password123", role)
                    for name, role in [("Admin", "admin"), ("Engineer", "engineer"), ("Backup", "engineer"),
                                       ("Employee", "employee"), ("Other", "employee")]]
        self.admin, self.engineer, self.backup, self.employee, self.other = accounts
        app = create_app(self.db.path)
        clients = [TestClient(app, headers={"X-Helpdesk-Request":"1"}) for _ in accounts]
        self.a, self.e, self.b, self.u, self.o = clients
        for client, account in zip(clients, accounts):
            self.addCleanup(client.close)
            client.cookies.set(COOKIE_NAME, auth.session(account["id"]))

    def issue(self, title="VPN access keeps timing out", description="Remote VPN connection drops", priority="Low"):
        result = self.u.post("/api/tickets", json={"title":title,"description":description,"priority":priority})
        self.assertEqual(result.status_code,201,result.text)
        return result.json()

    def skills(self, account, *skills):
        result = self.a.put(f"/api/engineers/{account['id']}/skills",json={"skills":skills})
        self.assertEqual(result.status_code,200,result.text)
        return result.json()

    def review(self, ticket, **changes):
        path = f"/api/tickets/{ticket['id']}/triage/review"
        result = self.a.post(path,json={"version":ticket["version"],"category":"Network",**changes})
        self.assertEqual(result.status_code,200,result.text)
        return result.json()

    def test_local_classification_and_abstention(self):
        for title, expected in [("VPN access keeps timing out","Network"),("Forgot password cannot log in","Access"),
                                ("Ransomware detected on workstation","Security"),("Laptop battery will not charge","Hardware"),
                                ("Excel crashes when opening spreadsheet","Software"),("Zyzzyva quux","Other")]:
            with self.subTest(title=title):
                self.assertEqual(classify(title,"")["predicted_category"],expected)
        self.assertEqual(classify("Ransomware detected","")["suggested_priority"],"Critical")

    def test_review_priority_assignment_and_audit(self):
        self.skills(self.engineer,"Security")
        ticket = self.issue("Ransomware detected on workstation","Active compromise","Low")
        path = f"/api/tickets/{ticket['id']}"
        self.assertEqual(ticket["priority"],"Low")
        self.assertEqual(ticket["category"],"Security")
        self.assertIsNone(ticket["assignee_id"])
        self.assertEqual(ticket["due_at"],deadline(ticket["created_at"],"Low"))
        triage = self.a.get(path+"/triage").json()
        self.assertEqual(triage["suggested_priority"],"Critical")
        self.assertEqual(triage["recommendations"][0]["id"],self.engineer["id"])
        reviewed = self.review(ticket,category="Security",priority="Critical",assignee_id=self.engineer["id"])
        self.assertEqual(reviewed["status"],"Assigned")
        self.assertEqual(reviewed["assignee_id"],self.engineer["id"])
        self.assertEqual(reviewed["due_at"],deadline(ticket["created_at"],"Critical"))
        self.assertIsNotNone(reviewed["triage_reviewed_at"])
        self.assertEqual(self.a.get(path+"/triage").json()["triage_reviewed_by"],self.admin["id"])
        self.assertEqual(self.a.get(path+"/activity").json()[0]["action"],"Triage reviewed")
        self.assertEqual(self.e.get("/api/notifications").json()["items"][0]["kind"],"assigned")
        stale = self.a.post(path+"/triage/review",json={"version":ticket["version"],"category":"Other"})
        self.assertEqual(stale.status_code,409)
        self.assertEqual(self.a.get("/api/tickets?category=Security").json()["total"],1)

    def test_ranking_permissions_and_edit(self):
        self.skills(self.engineer,"Network","Network")
        self.skills(self.backup,"Network","Hardware")
        busy = self.issue()
        self.review(busy,assignee_id=self.engineer["id"])
        ticket = self.issue()
        path = f"/api/tickets/{ticket['id']}"
        ranking = self.a.get(path+"/triage").json()["recommendations"]
        self.assertEqual([(r["id"],r["active_tickets"]) for r in ranking],
                         [(self.backup["id"],0),(self.engineer["id"],1)])
        self.assertEqual(self.a.get(path+"/triage?category=Hardware").json()["recommendations"][0]["id"],self.backup["id"])
        self.assertEqual(self.u.get(path+"/triage").json()["recommendations"],[])
        self.assertEqual(self.o.get(path+"/triage").status_code,404)
        self.assertEqual(self.e.get("/api/engineers/skills").status_code,403)
        self.assertEqual(self.u.put(f"/api/engineers/{self.engineer['id']}/skills",json={"skills":[]}).status_code,403)
        self.assertEqual(self.u.post(path+"/triage/review",json={"version":ticket["version"],"category":"Other"}).status_code,403)
        reviewed = self.review(ticket)
        self.assertIsNone(reviewed["assignee_id"])
        self.assertEqual(reviewed["priority"],"Low")
        response = self.u.patch(path,json={"version":reviewed["version"],"title":"Forgot password cannot log in","description":"Cannot reset password"})
        self.assertEqual(response.status_code,200,response.text)
        self.assertIsNone(response.json()["triage_reviewed_at"])
        self.assertEqual(self.a.get(path+"/triage").json()["predicted_category"],"Access")
        self.assertEqual(response.json()["category"],"Network")

    def test_legacy_prediction_is_read_only(self):
        ticket = self.issue()
        path = f"/api/tickets/{ticket['id']}"
        with self.db.connection() as db:
            db.execute("UPDATE tickets SET category='Other',predicted_category=NULL WHERE id=?",(ticket["id"],))
        result = self.a.get(path+"/triage").json()
        self.assertEqual(result["predicted_category"],"Network")
        with self.db.connection() as db:
            row = db.execute("SELECT predicted_category,version FROM tickets WHERE id=?",(ticket["id"],)).fetchone()
            self.assertIsNone(row["predicted_category"])
            self.assertEqual(row["version"],ticket["version"])
        self.review(ticket)
        self.assertEqual(self.a.get(path+"/triage").json()["category"],"Network")
