"""Durable, user-scoped notification inbox and optional email outbox."""

import os
from datetime import datetime, timedelta, timezone

from app.security import now

MAX_EMAIL_ATTEMPTS = 3


def email_enabled():
    return os.getenv("HELPDESK_EMAIL_ENABLED", "0") == "1"


def future(seconds):
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat(timespec="seconds")


def enqueue(db, ticket_id, recipients, kind, event_key, message, actor_id=None):
    """Insert notifications in the same transaction as the business operation."""
    stamp = now()
    for recipient in set(recipients) - {None, actor_id}:
        db.execute("""INSERT INTO notifications
            (recipient_id,ticket_id,kind,event_key,message,created_at,email_state,next_attempt_at)
            VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(recipient_id,event_key) DO NOTHING""",
            (recipient, ticket_id, kind, event_key, message, stamp,
             "pending" if email_enabled() else "disabled", stamp))


def admins(db):
    return [row["id"] for row in db.execute("SELECT id FROM users WHERE role='admin'").fetchall()]


def ticket_created(db, ticket, actor):
    enqueue(db, ticket["id"], admins(db), "created", f"ticket:{ticket['id']}:created",
            f"New ticket #{ticket['id']} needs review.", actor["id"])


def ticket_updated(db, previous, ticket, actor):
    ticket_id = ticket["id"]
    key = f"ticket:{ticket_id}:version:{ticket['version']}"
    if ticket["assignee_id"] != previous["assignee_id"] and ticket["assignee_id"]:
        enqueue(db, ticket_id, [ticket["assignee_id"]], "assigned", key + ":assigned",
                f"Ticket #{ticket_id} was assigned to you.", actor["id"])
    if ticket["status"] != previous["status"]:
        recipients = [ticket["created_by"]]
        if ticket["assignee_id"] == previous["assignee_id"]:
            recipients.append(ticket["assignee_id"])
        enqueue(db, ticket_id, recipients, "status",
                key + ":status", f"Ticket #{ticket_id} moved to {ticket['status']}.", actor["id"])


def comment_added(db, ticket, actor, comment_id):
    enqueue(db, ticket["id"], [ticket["created_by"], ticket["assignee_id"]], "comment",
            f"comment:{comment_id}", f"A new comment was added to ticket #{ticket['id']}.", actor["id"])


class NotificationRepository:
    def __init__(self, database):
        self.database = database

    def list(self, user_id, unread=False, limit=30, offset=0):
        where = "recipient_id=?" + (" AND read_at IS NULL" if unread else "")
        with self.database.connection() as db:
            total = db.execute("SELECT COUNT(*) AS total FROM notifications WHERE " + where, (user_id,)).fetchone()["total"]
            rows = db.execute("""SELECT id,ticket_id,kind,message,created_at,read_at
                FROM notifications WHERE """ + where + " ORDER BY id DESC LIMIT ? OFFSET ?",
                (user_id, limit, offset)).fetchall()
            unread_count = db.execute("""SELECT COUNT(*) AS total FROM notifications
                WHERE recipient_id=? AND read_at IS NULL""", (user_id,)).fetchone()["total"]
        return {"items": [dict(row) for row in rows], "total": total, "unread": unread_count}

    def mark_read(self, notification_id, user_id):
        with self.database.connection() as db:
            result = db.execute("""UPDATE notifications SET read_at=COALESCE(read_at,?)
                WHERE id=? AND recipient_id=?""", (now(), notification_id, user_id))
            return result.rowcount == 1

    def mark_all_read(self, user_id):
        with self.database.connection() as db:
            return db.execute("""UPDATE notifications SET read_at=?
                WHERE recipient_id=? AND read_at IS NULL""", (now(), user_id)).rowcount

    def escalate_overdue(self, limit=100):
        """Detect overdue active tickets once per ticket/deadline, even on worker retries."""
        stamp = now()
        with self.database.connection() as db:
            candidates = db.execute("""SELECT t.id,t.version,t.due_at FROM tickets t
                WHERE t.archived=0 AND t.status NOT IN ('Resolved','Closed') AND t.due_at<?
                AND NOT EXISTS (SELECT 1 FROM sla_escalations e WHERE e.ticket_id=t.id AND e.due_at=t.due_at)
                ORDER BY t.due_at,t.id LIMIT ?""", (stamp, limit)).fetchall()
        count = 0
        for candidate in candidates:
            with self.database.connection() as db:
                # Conditional write locks the ticket and rechecks status/deadline after concurrent changes.
                ticket = db.execute("""UPDATE tickets SET version=version
                    WHERE id=? AND version=? AND archived=0 AND due_at=? AND due_at<?
                    AND status NOT IN ('Resolved','Closed') RETURNING *""",
                    (candidate["id"], candidate["version"], candidate["due_at"], stamp)).fetchone()
                if not ticket:
                    continue
                event = db.execute("""INSERT INTO sla_escalations(ticket_id,due_at,created_at)
                    VALUES (?,?,?) ON CONFLICT(ticket_id,due_at) DO NOTHING RETURNING id""",
                    (ticket["id"], ticket["due_at"], stamp)).fetchone()
                if not event:
                    continue
                enqueue(db, ticket["id"], [*admins(db), ticket["assignee_id"], ticket["created_by"]],
                        "sla", f"escalation:{event['id']}",
                        f"Ticket #{ticket['id']} exceeded its SLA resolution deadline.")
                count += 1
        return count

    def claim_email(self):
        """Atomically claim one due email. An expired lease permits recovery after a crash."""
        import secrets
        stamp, lease = now(), future(120)
        token = secrets.token_hex(16)
        with self.database.connection() as db:
            # A last-attempt crash must not leave a permanently leased row.
            db.execute("""UPDATE notifications SET email_state='failed',email_error='Delivery lease expired',
                lease_token=NULL,lease_until=NULL WHERE email_state='sending' AND lease_until<=?
                AND email_attempts>=?""", (stamp, MAX_EMAIL_ATTEMPTS))
            row = db.execute("""UPDATE notifications SET email_state='sending',email_attempts=email_attempts+1,
                lease_token=?,lease_until=? WHERE id=(
                    SELECT id FROM notifications WHERE email_attempts<?
                    AND ((email_state='pending' AND next_attempt_at<=?) OR (email_state='sending' AND lease_until<=?))
                    ORDER BY id LIMIT 1)
                AND email_attempts<? AND ((email_state='pending' AND next_attempt_at<=?)
                    OR (email_state='sending' AND lease_until<=?))
                RETURNING id,recipient_id,message,email_attempts,lease_token""",
                (token, lease, MAX_EMAIL_ATTEMPTS, stamp, stamp, MAX_EMAIL_ATTEMPTS, stamp, stamp)).fetchone()
            if not row:
                return None
            email = db.execute("SELECT email FROM users WHERE id=?", (row["recipient_id"],)).fetchone()["email"]
            return {**dict(row), "email": email}

    def finish_email(self, item, success):
        attempt = item["email_attempts"]
        state = "sent" if success else "failed" if attempt >= MAX_EMAIL_ATTEMPTS else "pending"
        # Only the lease owner may finalize a delivery.
        with self.database.connection() as db:
            db.execute("""UPDATE notifications SET email_state=?,email_error=?,next_attempt_at=?,
                lease_token=NULL,lease_until=NULL WHERE id=? AND lease_token=? AND email_state='sending'""",
                (state, None if success else "SMTP delivery failed", future(30 * 2 ** (attempt - 1)),
                 item["id"], item["lease_token"]))
