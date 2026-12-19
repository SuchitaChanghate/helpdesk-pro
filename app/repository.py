"""Parameterized SQL and atomic ticket/audit writes."""
from app.migrations import deadline
from app.security import now
from app.notifications import ticket_created, ticket_updated, comment_added
from app.triage import classify, prediction_for


class Conflict(Exception):
    pass


def visibility(user):
    if user["role"] == "admin":
        return "1=1", []
    if user["role"] == "engineer":
        return "(created_by=? OR assignee_id=?)", [user["id"], user["id"]]
    return "created_by=?", [user["id"]]


class TicketRepository:
    def __init__(self, database):
        self.database = database

    @staticmethod
    def activity(db, ticket_id, actor, action, detail):
        db.execute("INSERT INTO activity(ticket_id,actor_id,action,detail,created_at) VALUES (?,?,?,?,?)",
                   (ticket_id, actor["id"], action, detail, now()))

    def create(self, data, user):
        created = now()
        prediction = classify(data["title"], data["description"])
        with self.database.connection() as db:
            row = db.execute("""INSERT INTO tickets
                (employee,title,description,priority,status,created_at,updated_at,created_by,due_at,
                category,predicted_category,model_score,suggested_priority,category_reason,priority_reason,triage_model)
                VALUES (?,?,?,?,'Open',?,?,?,?,?,?,?,?,?,?,?) RETURNING *""",
                (user["name"], data["title"], data["description"], data["priority"], created, created,
                 user["id"], deadline(created, data["priority"]), prediction["predicted_category"],
                 prediction["predicted_category"], prediction["model_score"], prediction["suggested_priority"],
                 prediction["category_reason"], prediction["priority_reason"], prediction["triage_model"])).fetchone()
            self.activity(db, row["id"], user, "Created", "Ticket created")
            ticket_created(db, row, user)
            return dict(row)

    def get(self, ticket_id, user, include_archived=False):
        scope, params = visibility(user)
        archive = "" if include_archived and user["role"] == "admin" else " AND archived=0"
        with self.database.connection() as db:
            row = db.execute(f"SELECT * FROM tickets WHERE id=? AND {scope}{archive}", [ticket_id, *params]).fetchone()
            return dict(row) if row else None

    def list(self, user, status=None, priority=None, search=None, limit=100, offset=0, archived=False, overdue=False, category=None):
        scope, params = visibility(user)
        conditions = [scope, "archived=?"]
        params.append(int(archived and user["role"] == "admin"))
        if status:
            conditions.append("status=?")
            params.append(status)
        if priority:
            conditions.append("priority=?")
            params.append(priority)
        if category:
            conditions.append("category=?")
            params.append(category)
        if overdue:
            conditions.append("due_at<? AND status NOT IN ('Resolved','Closed')")
            params.append(now())
        if search:
            conditions.append("(LOWER(title) LIKE ? OR LOWER(description) LIKE ? OR LOWER(employee) LIKE ? OR LOWER(COALESCE(assignee,'')) LIKE ?)")
            params.extend([f"%{search.lower()}%"] * 4)
        where = " WHERE " + " AND ".join(conditions)
        with self.database.connection() as db:
            total = db.execute("SELECT COUNT(*) AS total FROM tickets" + where, params).fetchone()["total"]
            rows = db.execute("SELECT * FROM tickets" + where + " ORDER BY id DESC LIMIT ? OFFSET ?",
                              [*params, limit, offset]).fetchall()
        return {"items": [dict(row) for row in rows], "total": total}

    def update(self, ticket, changes, user, review=False):
        allowed = {"title", "description", "priority", "status", "assignee_id", "assignee", "due_at", "category"}
        if (not changes and not review) or not set(changes) <= allowed:
            raise ValueError("Invalid update fields")
        changes = dict(changes)
        if {"title", "description"} & changes.keys():
            # Text edits refresh suggestions but preserve the current category until review.
            changes.update(classify(changes.get("title", ticket["title"]), changes.get("description", ticket["description"])))
            changes.update(triage_reviewed_at=None, triage_reviewed_by=None)
        if review:
            if ticket.get("predicted_category") is None:
                changes.update(prediction_for(ticket))
            changes.update(triage_reviewed_at=now(), triage_reviewed_by=user["id"])
        # Freeze the deadline and assigned engineer when work is resolved.
        # Closing keeps the snapshot. Reopening starts a new resolution cycle.
        if changes.get("status") == "Resolved":
            changes.update(resolved_at=now(),
                           resolution_due_at=changes.get("due_at", ticket["due_at"]),
                           resolution_engineer_id=changes.get("assignee_id", ticket["assignee_id"]))
        elif ticket["status"] in ("Resolved", "Closed") and changes.get("status") in ("Open", "In Progress"):
            changes.update(resolved_at=None, resolution_due_at=None, resolution_engineer_id=None)
        assignments = ", ".join(f"{key}=?" for key in changes)
        with self.database.connection() as db:
            row = db.execute(f"""UPDATE tickets SET {assignments}, updated_at=?, version=version+1
                WHERE id=? AND version=? AND archived=0 RETURNING *""",
                [*changes.values(), now(), ticket["id"], ticket["version"]]).fetchone()
            if not row:
                raise Conflict("Ticket changed. Reload and try again.")
            details = []
            for key, value in changes.items():
                if key in {"status", "priority", "assignee", "category"}:
                    details.append(f"{key}: {ticket.get(key) or '—'} → {value or '—'}")
                elif key in {"title", "description"}:
                    details.append(f"{key} updated")
            if review:
                details.insert(0, f"Category confirmed: {row['category']}")
            self.activity(db, ticket["id"], user, "Triage reviewed" if review else "Updated",
                          "; ".join(details) or "Ticket updated")
            ticket_updated(db, ticket, row, user)
            return dict(row)

    def archive(self, ticket, user):
        with self.database.connection() as db:
            result = db.execute("""UPDATE tickets SET archived=1,version=version+1,updated_at=?
                WHERE id=? AND version=? AND archived=0""", (now(), ticket["id"], ticket["version"]))
            if not result.rowcount:
                raise Conflict("Ticket changed. Reload and try again.")
            self.activity(db, ticket["id"], user, "Archived", "Ticket archived")

    def summary(self, user):
        scope, params = visibility(user)
        with self.database.connection() as db:
            row = db.execute(f"""SELECT COUNT(*) AS total,
                COUNT(CASE WHEN status='Open' THEN 1 END) AS open,
                COUNT(CASE WHEN status IN ('Assigned','In Progress') THEN 1 END) AS active,
                COUNT(CASE WHEN status IN ('Resolved','Closed') THEN 1 END) AS resolved,
                COUNT(CASE WHEN priority='Critical' AND status NOT IN ('Resolved','Closed') THEN 1 END) AS critical,
                COUNT(CASE WHEN due_at<? AND status NOT IN ('Resolved','Closed') THEN 1 END) AS overdue
                FROM tickets WHERE archived=0 AND {scope}""", [now(), *params]).fetchone()
            return dict(row)

    def add_comment(self, ticket, body, user):
        with self.database.connection() as db:
            result = db.execute("""UPDATE tickets SET version=version+1,updated_at=?
                WHERE id=? AND version=? AND archived=0""", (now(), ticket["id"], ticket["version"]))
            if not result.rowcount:
                raise Conflict("Ticket changed. Reload and try again.")
            row = db.execute("""INSERT INTO comments(ticket_id,author_id,body,created_at)
                VALUES (?,?,?,?) RETURNING id,ticket_id,body,created_at""",
                (ticket["id"], user["id"], body, now())).fetchone()
            self.activity(db, ticket["id"], user, "Commented", "Comment added")
            comment_added(db, ticket, user, row["id"])
            return {**dict(row), "author": user["name"]}

    def comments(self, ticket_id, user):
        scope, params = visibility(user)
        with self.database.connection() as db:
            return [dict(r) for r in db.execute(f"""SELECT c.id,c.ticket_id,u.name AS author,c.body,c.created_at
                FROM comments c JOIN users u ON c.author_id=u.id JOIN tickets t ON t.id=c.ticket_id
                WHERE t.id=? AND {scope} ORDER BY c.id""", [ticket_id, *params]).fetchall()]

    def history(self, ticket_id, user):
        scope, params = visibility(user)
        with self.database.connection() as db:
            rows = db.execute(f"""SELECT a.id,u.name AS actor,a.action,a.detail,a.created_at
                FROM activity a JOIN users u ON a.actor_id=u.id JOIN tickets t ON t.id=a.ticket_id
                WHERE t.id=? AND {scope}""", [ticket_id, *params]).fetchall()
            escalations = db.execute(f"""SELECT -e.id AS id,'System' AS actor,'SLA escalated' AS action,
                'Resolution deadline exceeded' AS detail,e.created_at
                FROM sla_escalations e JOIN tickets t ON t.id=e.ticket_id WHERE t.id=? AND {scope}""",
                [ticket_id, *params]).fetchall()
            return sorted([dict(r) for r in [*rows,*escalations]], key=lambda r:(r["created_at"],abs(r["id"])), reverse=True)

    def engineer(self, user_id):
        with self.database.connection() as db:
            row = db.execute("SELECT id,name FROM users WHERE id=? AND role='engineer'", (user_id,)).fetchone()
            return dict(row) if row else None
