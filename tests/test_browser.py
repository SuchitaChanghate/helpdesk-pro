"""Optional Chromium end-to-end dashboard test (CI uses a temporary local database)."""
import os
import socket
import threading
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

RUN = os.getenv("HELPDESK_RUN_BROWSER_TESTS") == "1"


@unittest.skipUnless(RUN, "Set HELPDESK_RUN_BROWSER_TESTS=1 and install Playwright Chromium")
class BrowserTests(unittest.TestCase):
    def test_ticket_attachment_browser_workflow(self):
        import uvicorn
        from playwright.sync_api import expect, sync_playwright
        from app.database import Database
        from app.main import create_app
        from app.security import AuthRepository

        with TemporaryDirectory() as directory:
            root = Path(directory)
            db = Database(root / "browser.db")
            db.initialize()
            password = "Browser-Test-Password!"
            AuthRepository(db).create_user("Browser Admin", "browser@example.com", password, "admin")
            engineer=AuthRepository(db).create_user("Browser Engineer", "engineer@example.com", password, "engineer")
            listener = socket.socket()
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
            server = uvicorn.Server(uvicorn.Config(create_app(db.path), log_level="warning"))
            thread = threading.Thread(target=lambda: server.run(sockets=[listener]), daemon=True)
            thread.start()
            try:
                deadline = time.monotonic()+15
                while not server.started and time.monotonic()<deadline:
                    time.sleep(0.05)
                self.assertTrue(server.started, "Local test server did not start")
                with sync_playwright() as p:
                    browser=p.chromium.launch(headless=True)
                    try:
                        page=browser.new_page(viewport={"width":1440,"height":900},accept_downloads=True)
                        page_errors=[]
                        page.on("pageerror",lambda error: page_errors.append(str(error)))
                        page.goto(f"http://127.0.0.1:{port}")
                        page.locator("#auth-form input[name=email]").fill("browser@example.com")
                        page.locator("#auth-form input[name=password]").fill(password)
                        page.get_by_role("button",name="Sign in",exact=True).click()
                        expect(page.get_by_role("heading",name="Ticket management")).to_be_visible()
                        page.get_by_role("button",name="Team management",exact=True).click()
                        page.locator("#skill-engineer").select_option(str(engineer["id"]))
                        page.locator('#skills-form input[value="Network"]').check()
                        page.locator("#save-skills").click()
                        expect(page.locator("#skill-message")).to_have_text("Engineer skills saved.")
                        page.get_by_role("button",name="Tickets",exact=True).click()
                        page.get_by_role("button",name="New ticket").click()
                        page.get_by_label("Issue title").fill("Browser attachment test")
                        page.get_by_label("Description").fill("VPN connection timeout, remote network fails")
                        page.get_by_role("button",name="Save ticket").click()
                        expect(page.get_by_text("Browser attachment test",exact=True)).to_be_visible()
                        page.get_by_role("button",name="Manage",exact=True).click()
                        expect(page.get_by_text("No attachments yet.")).to_be_visible()
                        payload=b"Browser-only log file."
                        page.locator("#attachment-file").set_input_files({
                            "name":"browser-error.log","mimeType":"text/plain","buffer":payload
                        })
                        page.get_by_role("button",name="Upload file").click()
                        expect(page.get_by_text("browser-error.log",exact=True).first).to_be_visible()
                        with page.expect_download() as download_info:
                            page.get_by_role("link",name="Download",exact=True).click()
                        download=download_info.value
                        self.assertEqual(download.suggested_filename,"browser-error.log")
                        target=root/"downloaded.log"
                        download.save_as(target)
                        self.assertEqual(target.read_bytes(),payload)
                        page.on("dialog",lambda d:d.accept())
                        page.get_by_role("button",name="Remove",exact=True).click()
                        expect(page.get_by_text("No attachments yet.")).to_be_visible()
                        expect(page.locator("#predicted-category")).to_have_text("Network")
                        page.locator("#triage-form select[name=assignee_id]").select_option(str(engineer["id"]))
                        page.get_by_role("button",name="Confirm triage").click()
                        expect(page.locator("#triage-state")).to_have_text("Reviewed")
                        expect(page.locator("#ticket-form select[name=assignee_id]")).to_have_value(str(engineer["id"]))
                        page.locator("#close-dialog").click()
                        page.locator("#nav-reports").click()
                        expect(page.locator("#report-metrics strong").first).to_have_text("1")
                        expect(page.locator("#engineer-report")).to_contain_text("Browser Engineer")
                        page.locator("#report-filters select[name=days]").select_option("7")
                        expect(page.locator("#daily-bars div")).to_have_count(7)
                        with page.expect_download() as export:
                            page.locator("#xlsx-export").click()
                        self.assertTrue(export.value.suggested_filename.endswith(".xlsx"))
                        page.locator("#nav-assistant").click()
                        page.get_by_role("button",name="My VPN keeps timing out").click()
                        expect(page.locator(".chat-answer summary")).to_contain_text("VPN connection timeouts")
                        page.get_by_role("button",name="Draft ticket").click()
                        expect(page.locator("#ticket-form textarea")).to_have_value("My VPN keeps timing out")
                        page.locator("#close-dialog").click()
                        page.locator("#clear-chat").click()
                        expect(page.locator("#chat-log article")).to_have_count(0)
                        self.assertFalse(page_errors,page_errors)
                    finally:
                        browser.close()
            finally:
                server.should_exit=True
                thread.join(timeout=10)
                listener.close()
