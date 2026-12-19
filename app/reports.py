"""Administrator reports on non-archived tickets by creation date."""
import csv
from collections import Counter
from datetime import datetime, timedelta, timezone
from io import BytesIO, StringIO
from typing import Literal

from fastapi import Depends, Query, Response

from app.schemas import Category


def instant(value):
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def summarize(database, days, category=None, clock=None):
    now = clock or datetime.now(timezone.utc).replace(microsecond=0)
    start = now.date() - timedelta(days=days - 1)
    params = [start.isoformat(), now.isoformat()]
    condition = ""
    if category:
        condition = " AND t.category=?"
        params.append(category.value)
    with database.connection() as db:
        rows = db.execute("""
            SELECT t.id, t.created_at, t.category, t.priority, t.status, t.due_at,
                   t.resolved_at, t.resolution_due_at, u.id AS engineer_id, u.name
            FROM tickets t LEFT JOIN users u ON u.id=CASE
              WHEN t.status IN ('Resolved','Closed') THEN t.resolution_engineer_id
              ELSE t.assignee_id END
            WHERE t.archived=0 AND t.created_at>=? AND t.created_at<=?
            """ + condition + " ORDER BY t.id", params).fetchall()
    daily = {(start + timedelta(days=i)).isoformat(): 0 for i in range(days)}
    categories, engineers, tickets = Counter(), {}, []
    totals = Counter()
    for row in rows:
        created = instant(row["created_at"])
        day = created.astimezone(timezone.utc).date().isoformat()
        if day not in daily:
            continue
        daily[day] += 1
        categories[row["category"]] += 1
        done = row["status"] in ("Resolved", "Closed")
        deadline = row["resolution_due_at"] if done else row["due_at"]
        hours = None
        if not done:
            outcome = "overdue" if now > instant(deadline) else "pending"
        elif not row["resolved_at"] or not deadline:
            outcome = "unknown"
        else:
            resolved = instant(row["resolved_at"])
            hours = (resolved - created).total_seconds() / 3600
            outcome = "met" if resolved <= instant(deadline) else "missed"
        totals[outcome] += 1
        key = row["engineer_id"]
        if key is not None:
            person = engineers.setdefault(key, dict(id=key, name=row["name"], active=0,
                                                     overdue=0, resolved=0, met=0, missed=0))
            person["resolved" if done else "active"] += 1
            if outcome in ("overdue", "met", "missed"):
                person[outcome] += 1
        tickets.append([row["id"], row["created_at"], row["category"], row["priority"],
                        row["status"], row["name"], deadline, row["resolved_at"], outcome,
                        round(hours, 3) if hours is not None else None])
    measured = totals["met"] + totals["missed"]
    stats = dict(total=len(tickets), active=totals["pending"] + totals["overdue"],
                 overdue=totals["overdue"], met=totals["met"], missed=totals["missed"],
                 unknown=totals["unknown"], resolved=measured + totals["unknown"],
                 sla_percent=round(100 * totals["met"] / measured, 1) if measured else None)
    return dict(as_of=now.isoformat(), start=start.isoformat(), stats=stats, daily=daily,
                categories=dict(categories.most_common()),
                engineers=sorted(engineers.values(), key=lambda p: (-p["active"], p["id"]))), tickets


def safe_cell(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def download(report, tickets, kind):
    headers = ["Ticket ID", "Created UTC", "Category", "Priority", "Status", "Engineer",
               "SLA deadline UTC", "Resolved UTC", "SLA outcome", "Resolution hours"]
    rows = ([safe_cell(value) for value in row] for row in tickets)
    if kind == "csv":
        stream = StringIO(newline="")
        writer = csv.writer(stream)
        writer.writerow(headers)
        writer.writerows(rows)
        content = stream.getvalue().encode("utf-8-sig")
        mime = "text/csv"
    else:
        from openpyxl import Workbook
        book = Workbook(write_only=True)
        sheets = {
            "Summary": (["Metric", "Value"], [["From UTC", report["start"]], ["As of", report["as_of"]],
                                                *report["stats"].items()]),
            "Tickets": (headers, rows),
            "Engineers": (["ID", "Engineer", "Active", "Overdue", "Resolved", "Met", "Missed"],
                          ([p["id"], safe_cell(p["name"]), p["active"], p["overdue"], p["resolved"],
                            p["met"], p["missed"]] for p in report["engineers"])),
            "Daily intake": (["Date UTC", "Created"], report["daily"].items()),
        }
        for title, (labels, data) in sheets.items():
            sheet = book.create_sheet(title)
            sheet.freeze_panes = "A2"
            for i, label in enumerate(labels):
                sheet.column_dimensions[chr(65+i)].width = 30 if i < 2 or "UTC" in label else 21
            sheet.append(labels)
            for row in data:
                sheet.append(row)
        binary = BytesIO()
        book.save(binary)
        content = binary.getvalue()
        mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    return Response(content, media_type=mime, headers={
        "Content-Disposition": f'attachment; filename="helpdesk-{report["start"]}.{kind}"'})


def install_reports(app, database, admin):
    @app.get("/api/reports", dependencies=[Depends(admin)])
    def reports(days: int = Query(30, ge=1, le=90), category: Category | None = None,
                format: Literal["json", "csv", "xlsx"] = "json"):
        report, tickets = summarize(database, days, category)
        if format == "json":
            return report
        return download(report, tickets, format)
