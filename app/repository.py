"""Data access: all SQL is kept separate from the API and business rules."""

from datetime import datetime, timezone

from app.database import Database


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class TicketRepository:
    def __init__(self, database: Database):
        self.database = database

    def create(self, data: dict) -> dict:
        now = utc_now()
        with self.database.connection() as connection:
            cursor = connection.execute(
                """INSERT INTO tickets
                   (employee, title, description, priority, status, assignee, created_at, updated_at)
                   VALUES (?, ?, ?, ?, 'Open', NULL, ?, ?)""",
                (data["employee"], data["title"], data["description"], data["priority"], now, now),
            )
            return dict(connection.execute(
                "SELECT * FROM tickets WHERE id = ?", (cursor.lastrowid,)
            ).fetchone())

    def get(self, ticket_id: int) -> dict | None:
        with self.database.connection() as connection:
            row = connection.execute(
                "SELECT * FROM tickets WHERE id = ?", (ticket_id,)
            ).fetchone()
            return dict(row) if row else None

    def list(self, status=None, priority=None, search=None, limit=100, offset=0):
        conditions, params = [], []
        if status:
            conditions.append("status = ?")
            params.append(status)
        if priority:
            conditions.append("priority = ?")
            params.append(priority)
        if search:
            conditions.append("(title LIKE ? OR description LIKE ? OR employee LIKE ? OR assignee LIKE ?)")
            params.extend([f"%{search}%"] * 4)
        where = " WHERE " + " AND ".join(conditions) if conditions else ""
        with self.database.connection() as connection:
            total = connection.execute("SELECT COUNT(*) FROM tickets" + where, params).fetchone()[0]
            rows = connection.execute(
                "SELECT * FROM tickets" + where + " ORDER BY id DESC LIMIT ? OFFSET ?",
                [*params, limit, offset],
            ).fetchall()
        return {"items": [dict(row) for row in rows], "total": total}

    def update(self, ticket_id: int, data: dict) -> dict | None:
        allowed = {"employee", "title", "description", "priority", "status", "assignee"}
        if not data or not set(data) <= allowed:
            raise ValueError("Invalid update fields")
        # Column names come only from the allowlist; data is parameterized.
        changes = {**data, "updated_at": utc_now()}
        assignments = ", ".join(f"{key} = ?" for key in changes)
        with self.database.connection() as connection:
            cursor = connection.execute(
                f"UPDATE tickets SET {assignments} WHERE id = ?",
                [*changes.values(), ticket_id],
            )
            if not cursor.rowcount:
                return None
            return dict(connection.execute(
                "SELECT * FROM tickets WHERE id = ?", (ticket_id,)
            ).fetchone())

    def delete(self, ticket_id: int) -> bool:
        with self.database.connection() as connection:
            return connection.execute(
                "DELETE FROM tickets WHERE id = ?", (ticket_id,)
            ).rowcount == 1

    def summary(self) -> dict:
        with self.database.connection() as connection:
            row = connection.execute(
                """SELECT COUNT(*) AS total,
                    COUNT(CASE WHEN status = 'Open' THEN 1 END) AS open,
                    COUNT(CASE WHEN status IN ('Assigned','In Progress') THEN 1 END) AS active,
                    COUNT(CASE WHEN status IN ('Resolved','Closed') THEN 1 END) AS resolved,
                    COUNT(CASE WHEN priority = 'Critical' AND status NOT IN ('Resolved','Closed') THEN 1 END) AS critical
                    FROM tickets"""
            ).fetchone()
            return dict(row)
