"""Attachment binary round trips, authorization, quotas and audit history."""

import base64
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.attachments import MAX_FILE_BYTES, validate_payload
from app.database import Database
from app.main import create_app
from app.security import AuthRepository, COOKIE_NAME

PASSWORD = "testing-only-Password123!"
HEADERS = {"X-Helpdesk-Request": "1"}
BINARY = {"Content-Type": "application/octet-stream"}
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aFe0AAAAASUVORK5CYII=")


class AttachmentTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Database(Path(temp.name) / "attachments.db")
        self.db.initialize()
        auth = AuthRepository(self.db)
        self.admin = auth.create_user("Admin", "admin@example.com", PASSWORD, "admin")
        self.engineer = auth.create_user("Engineer", "engineer@example.com", PASSWORD, "engineer")
        self.employee = auth.create_user("Employee", "employee@example.com", PASSWORD)
        self.other = auth.create_user("Other", "other@example.com", PASSWORD)
        app = create_app(self.db.path)
        clients = []
        for account in (self.admin, self.engineer, self.employee, self.other):
            client = TestClient(app, headers=HEADERS)
            self.addCleanup(client.close)
            client.cookies.set(COOKIE_NAME, auth.session(account["id"]))
            clients.append(client)
        self.a, self.e, self.u, self.o = clients

    def create(self):
        response = self.u.post("/api/tickets", json={"title":"Laptop error","description":"Error screen","priority":"High"})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def upload(self, client, ticket_id, filename="error.txt", content=b"some error text"):
        return client.post(f"/api/tickets/{ticket_id}/attachments", params={"filename":filename},
                           content=content, headers=BINARY)

    def test_upload_download_integrity_and_history(self):
        ticket=self.create()
        url=f"/api/tickets/{ticket['id']}"
        response=self.upload(self.u,ticket["id"],"screen.png",PNG)
        self.assertEqual(response.status_code,201,response.text)
        item=response.json()
        self.assertEqual(item["sha256"],hashlib.sha256(PNG).hexdigest())
        self.assertEqual(item["size_bytes"],len(PNG))
        self.assertEqual(item["media_type"],"image/png")
        self.assertEqual(item["uploaded_by"],self.employee["id"])
        result=self.a.get(url+"/attachments")
        self.assertEqual(result.json(),[item])
        downloaded=self.a.get(url+f"/attachments/{item['id']}/download")
        self.assertEqual(downloaded.content,PNG)
        self.assertEqual(downloaded.headers["content-type"],"application/octet-stream")
        self.assertIn("attachment;",downloaded.headers["content-disposition"])
        self.assertIn("screen.png",downloaded.headers["content-disposition"])
        self.assertEqual(downloaded.headers["cache-control"],"no-store")
        self.assertEqual(downloaded.headers["x-content-type-options"],"nosniff")
        self.assertEqual(self.u.get(url).json()["version"],ticket["version"]+1)
        self.assertTrue(any(r["action"]=="Attachment added" and r["detail"]=="screen.png"
                            for r in self.a.get(url+"/activity").json()))

    def test_scope_and_mismatched_ticket_id(self):
        ticket=self.create()
        other_ticket=self.create()
        item=self.upload(self.u,ticket["id"]).json()
        url=f"/api/tickets/{ticket['id']}/attachments"
        download=url+f"/{item['id']}/download"
        self.assertEqual(self.o.get(url).status_code,404)
        self.assertEqual(self.e.get(download).status_code,404)
        self.assertEqual(self.o.get(download).status_code,404)
        self.assertEqual(self.upload(self.o,ticket["id"]).status_code,404)
        self.assertEqual(self.o.delete(url+f"/{item['id']}").status_code,404)
        self.assertEqual(self.u.get(f"/api/tickets/{other_ticket['id']}/attachments/{item['id']}/download").status_code,404)
        with TestClient(create_app(self.db.path), headers=HEADERS) as stranger:
            self.assertEqual(stranger.get(download).status_code,401)
        assigned=self.a.patch(f"/api/tickets/{ticket['id']}",json={
            "version": self.a.get(f"/api/tickets/{ticket['id']}").json()["version"],"assignee_id":self.engineer["id"]
        })
        self.assertEqual(assigned.status_code,200,assigned.text)
        self.assertEqual(self.e.get(download).status_code,200)
        self.assertEqual(self.e.delete(url+f"/{item['id']}").status_code,403)
        self.assertEqual(self.e.get(download).status_code,200)

    def test_invalid_files_and_size(self):
        ticket=self.create()
        id=ticket["id"]
        for name,data in (("bad.exe",b"exe"),("../file.txt",b"log"),("folder\\file.txt",b"log"),
                          ("CON.txt",b"log"),("bad.png",b"text"),("fake.pdf",b"text"),
                          ("binary.log",b"\x00\xff"),("empty.txt",b""),("bad\r\n.txt",b"log")):
            with self.subTest(name=name):
                self.assertEqual(self.upload(self.u,id,name,data).status_code,422)
        self.assertEqual(self.upload(self.u,id,"big.txt",b"a"*(MAX_FILE_BYTES+1)).status_code,413)
        # No Content-Length: the actual stream is bounded too.
        chunked=self.u.post(f"/api/tickets/{id}/attachments?filename=chunked.txt",
                           headers=BINARY,content=(b"a"*1024*1024 for _ in range(6)))
        self.assertEqual(chunked.status_code,413)
        wrong=self.u.post(f"/api/tickets/{id}/attachments?filename=log.txt",content=b"hi",
                         headers={"Content-Type":"text/plain"})
        self.assertEqual(wrong.status_code,415)
        self.assertEqual(self.u.get(f"/api/tickets/{id}/attachments").json(),[])
        self.assertEqual(self.u.get(f"/api/tickets/{id}").json()["version"],ticket["version"])

    def test_quota_and_remove_preserves_metadata(self):
        ticket=self.create()
        id=ticket["id"]
        url=f"/api/tickets/{id}/attachments"
        with patch("app.attachments.MAX_TICKET_FILES",1), patch("app.attachments.MAX_TICKET_BYTES",10):
            first=self.upload(self.u,id,"first.txt",b"hello").json()
            self.assertEqual(self.upload(self.u,id,"second.txt",b"hi").status_code,409)
            self.assertEqual(self.u.get(f"/api/tickets/{id}").json()["version"],ticket["version"]+1)
            self.assertEqual(self.u.delete(url+f"/{first['id']}").status_code,204)
            self.assertEqual(self.u.get(url+f"/{first['id']}/download").status_code,404)
            self.assertEqual(self.upload(self.u,id,"oversize.txt",b"abcdefghijk").status_code,409)
            self.assertEqual(self.upload(self.u,id,"new.txt",b"small").status_code,201)
        with self.db.connection() as db:
            removed=db.execute("SELECT content,filename,deleted_at,deleted_by FROM attachments WHERE id=?",
                               (first["id"],)).fetchone()
            self.assertIsNone(removed["content"])
            self.assertEqual(removed["filename"],"first.txt")
            self.assertIsNotNone(removed["deleted_at"])
            self.assertEqual(removed["deleted_by"],self.employee["id"])
        self.assertTrue(any(r["action"]=="Attachment removed" for r in self.a.get(f"/api/tickets/{id}/activity").json()))

    def test_archived_read_only_and_attachment_alert(self):
        ticket=self.create()
        id=ticket["id"]
        self.a.patch(f"/api/tickets/{id}",json={"version":ticket["version"],"assignee_id":self.engineer["id"]})
        attachment=self.upload(self.e,id,"log.txt",b"error").json()
        inbox=self.u.get("/api/notifications").json()["items"]
        self.assertTrue(any(r["kind"]=="attachment" for r in inbox))
        url=f"/api/tickets/{id}/attachments"
        self.assertEqual(self.a.delete(f"/api/tickets/{id}").status_code,204)
        self.assertEqual(self.a.get(url).json()[0]["id"],attachment["id"])
        self.assertEqual(self.a.get(url+f"/{attachment['id']}/download").status_code,200)
        self.assertEqual(self.e.get(url).status_code,404)
        self.assertEqual(self.a.delete(url+f"/{attachment['id']}").status_code,404)
        self.assertEqual(self.upload(self.a,id).status_code,404)

    def test_corrupt_content_and_csrf(self):
        ticket=self.create()
        url=f"/api/tickets/{ticket['id']}/attachments"
        response=self.u.post(url+"?filename=error.txt",content=b"test",headers={**BINARY,"X-Helpdesk-Request":""})
        self.assertEqual(response.status_code,403)
        item=self.upload(self.u,ticket["id"],"error.txt",b"test").json()
        with self.db.connection() as db:
            db.execute("UPDATE attachments SET content=? WHERE id=?",(b"oops",item["id"]))
        self.assertEqual(self.u.get(url+f"/{item['id']}/download").status_code,500)
