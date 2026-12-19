"""Reporting visibility, snapshots and the actual downloaded files."""
import csv
import unittest
from io import BytesIO, StringIO

from openpyxl import load_workbook

from tests import test_api


class ReportTests(unittest.TestCase):
    setUp = test_api.ServiceDeskTests.setUp
    create = test_api.ServiceDeskTests.create
    patch = test_api.ServiceDeskTests.patch

    def report(self, query=""):
        result = self.a.get("/api/reports" + query)
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def resolve(self, ticket):
        assigned = self.patch(self.a, ticket, assignee_id=self.engineer["id"]).json()
        started = self.patch(self.e, assigned, status="In Progress").json()
        return self.patch(self.e, started, status="Resolved").json()

    def test_admin_only_and_empty(self):
        for fmt in ("csv", "xlsx", "json"):
            for client in (self.e, self.u):
                self.assertEqual(client.get("/api/reports?format="+fmt).status_code, 403)
        self.assertIsNone(self.report()["stats"]["sla_percent"])
        self.assertEqual(self.a.get("/api/reports?days=0").status_code, 422)

    def test_snapshot_close_and_reopen(self):
        ticket = self.resolve(self.create())
        closed = self.patch(self.u, ticket, status="Closed").json()
        with self.db.connection() as db:
            db.execute("UPDATE tickets SET due_at='2000-01-01T00:00:00+00:00'")
        report = self.report()
        self.assertEqual(report["stats"]["sla_percent"], 100)
        self.assertEqual(report["engineers"][0]["met"], 1)
        self.assertEqual(self.patch(self.u, closed, status="Open").status_code, 200)
        stats = self.report()["stats"]
        self.assertEqual(stats["overdue"], 1)
        self.assertIsNone(stats["sla_percent"])

    def test_missed_and_unknown(self):
        self.resolve(self.create())
        with self.db.connection() as db:
            db.execute("UPDATE tickets SET resolution_due_at='2000-01-01T00:00:00+00:00'")
        self.assertEqual(self.report()["stats"]["missed"], 1)
        with self.db.connection() as db:
            db.execute("UPDATE tickets SET resolved_at=NULL")
        self.assertEqual(self.report()["stats"]["unknown"], 1)
        self.assertIsNone(self.report()["stats"]["sla_percent"])

    def test_filter_and_exports(self):
        self.resolve(self.create())
        other = self.create()
        old = self.create()
        archived = self.create()
        self.a.delete(f"/api/tickets/{archived['id']}")
        with self.db.connection() as db:
            db.execute("UPDATE users SET name='=1+2' WHERE id=?", (self.engineer["id"],))
            db.execute("UPDATE tickets SET category='Network' WHERE id=?", (other["id"],))
            db.execute("UPDATE tickets SET created_at='2000-01-01T00:00:00+00:00' WHERE id=?", (old["id"],))
        self.assertEqual(self.report()["stats"]["total"], 2)
        report = self.report("?days=7&category=Hardware")
        self.assertEqual(len(report["daily"]), 7)
        self.assertEqual(sum(report["daily"].values()), 1)
        url = "/api/reports?days=7&category=Hardware&format="
        rows = list(csv.reader(StringIO(self.a.get(url+"csv").content.decode("utf-8-sig"))))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1][5], "'=1+2")
        book = load_workbook(BytesIO(self.a.get(url+"xlsx").content))
        self.assertEqual(book["Tickets"].max_row, 2)
        self.assertEqual(book["Engineers"]["B2"].value, "'=1+2")
        self.assertEqual(book["Summary"]["B4"].value, 1)
        book.close()
