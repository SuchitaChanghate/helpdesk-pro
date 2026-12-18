"""Run SLA scans and optionally deliver queued email via SMTP with bounded retries."""

import argparse
import logging
import os
import smtplib
import ssl
import time
from email.message import EmailMessage

from app.database import Database
from app.notifications import NotificationRepository, email_enabled

log = logging.getLogger("helpdesk.worker")


class SMTPTransport:
    def __init__(self):
        self.host = os.getenv("HELPDESK_SMTP_HOST")
        self.sender = os.getenv("HELPDESK_SMTP_FROM")
        self.mode = os.getenv("HELPDESK_SMTP_MODE", "starttls").lower()
        self.port = int(os.getenv("HELPDESK_SMTP_PORT", "465" if self.mode == "ssl" else "587"))
        self.username = os.getenv("HELPDESK_SMTP_USERNAME")
        self.password = os.getenv("HELPDESK_SMTP_PASSWORD")
        if not self.host or not self.sender or self.mode not in {"ssl", "starttls"}:
            raise ValueError("Set SMTP_HOST, SMTP_FROM and use SMTP_MODE=starttls or ssl (HELPDESK_ prefix)")
        if bool(self.username) != bool(self.password):
            raise ValueError("Set both SMTP username and password, or neither")

    def send(self, item):
        message = EmailMessage()
        message["From"] = self.sender
        message["To"] = item["email"]
        message["Subject"] = "HelpDesk Pro notification"
        message["Message-ID"] = f"<helpdesk-notification-{item['id']}@{self.sender.rsplit('@',1)[-1]}>"
        message.set_content(item["message"] + "\n\nSign in to HelpDesk Pro to review the request.")
        context = ssl.create_default_context()
        if self.mode == "ssl":
            client = smtplib.SMTP_SSL(self.host, self.port, timeout=10, context=context)
        else:
            client = smtplib.SMTP(self.host, self.port, timeout=10)
        with client:
            if self.mode == "starttls":
                client.ehlo()
                client.starttls(context=context)
                client.ehlo()
            if self.username:
                client.login(self.username, self.password)
            if client.send_message(message):
                raise RuntimeError("SMTP recipient refused")


def run_cycle(repository, transport=None, email_limit=25):
    escalated = repository.escalate_overdue()
    sent, failed = 0, 0
    if transport is not None:
        for _ in range(email_limit):
            item = repository.claim_email()
            if item is None:
                break
            try:
                transport.send(item)
            except Exception:
                # Do not log SMTP credentials, recipient addresses or ticket contents.
                log.warning("Email delivery failed (notification %s, attempt %s)", item["id"], item["email_attempts"])
                repository.finish_email(item, False)
                failed += 1
            else:
                repository.finish_email(item, True)
                sent += 1
    return {"escalated": escalated, "email_sent": sent, "email_failed": failed}


def main():
    parser = argparse.ArgumentParser(description="HelpDesk notification and SLA worker")
    parser.add_argument("--once", action="store_true", help="Run one cycle, then exit")
    parser.add_argument("--interval", type=int, default=30, help="Seconds between cycles")
    args = parser.parse_args()
    if args.interval < 1:
        parser.error("Interval must be positive")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    database = Database()
    database.initialize()
    repo = NotificationRepository(database)
    try:
        transport = SMTPTransport() if email_enabled() else None
    except ValueError as exc:
        parser.error(str(exc))
    while True:
        try:
            log.info("Worker cycle: %s", run_cycle(repo, transport))
        except Exception:
            # Keep the worker running on transient database failures, without exposing connection strings.
            log.error("Worker cycle failed; check database availability")
            if args.once:
                raise SystemExit(1)
        if args.once:
            break
        time.sleep(args.interval)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log.info("Worker stopped")
