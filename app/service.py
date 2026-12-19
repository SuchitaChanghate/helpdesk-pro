"""Role permissions, workflow and SLA business rules."""

from app.migrations import deadline
from app.repository import Conflict


class TicketNotFound(Exception):
    pass


class WorkflowError(Exception):
    pass


class Forbidden(Exception):
    pass


TRANSITIONS = {
    "Open": {"Assigned"},
    "Assigned": {"Open", "In Progress"},
    "In Progress": {"Assigned", "Resolved"},
    "Resolved": {"In Progress", "Closed"},
    "Closed": {"Open"},
}


class TicketService:
    def __init__(self, repository):
        self.repository = repository

    def create(self, data, user):
        return self.repository.create(data.model_dump(mode="json"), user)

    def get(self, ticket_id, user, include_archived=False):
        ticket = self.repository.get(ticket_id, user, include_archived)
        if ticket is None:
            raise TicketNotFound(f"Ticket #{ticket_id} not found")
        return ticket

    def update(self, ticket_id, data, user, review=False):
        current = self.get(ticket_id, user)
        if data.version != current["version"]:
            raise Conflict("Ticket changed. Reload and try again.")
        changes = data.model_dump(mode="json", exclude_unset=True, exclude={"version"}, exclude_none=review)
        role, status = user["role"], current["status"]
        if review and role != "admin":
            raise Forbidden("Only administrators can review triage")
        if review and "assignee_id" in changes and status not in {"Open", "Assigned", "In Progress"}:
            raise WorkflowError("Only active tickets can be assigned during triage")
        if role != "admin":
            own = current["created_by"] == user["id"]
            assigned = current["assignee_id"] == user["id"] and role == "engineer"
            allowed = set()
            if own and status == "Open":
                allowed.update({"title", "description", "priority"})
            if assigned or (own and status in {"Resolved", "Closed"}):
                allowed.add("status")
            if not set(changes) <= allowed:
                raise Forbidden("You cannot change these ticket fields")
            new_status = changes.get("status", status)
            if "status" in changes and not assigned and new_status not in (
                {"Closed"} if status == "Resolved" else {"Open"} if status == "Closed" else set()
            ):
                raise Forbidden("You cannot make this status change")
        if "assignee_id" in changes:
            engineer_id = changes["assignee_id"]
            engineer = self.repository.engineer(engineer_id) if engineer_id else None
            if engineer_id and engineer is None:
                raise WorkflowError("Choose a valid engineer")
            changes["assignee"] = engineer["name"] if engineer else None
            if engineer and status == "Open" and "status" not in changes:
                changes["status"] = "Assigned"
        new_status = changes.get("status", status)
        assignee_id = changes.get("assignee_id", current["assignee_id"])
        if new_status != status and new_status not in TRANSITIONS[status]:
            raise WorkflowError(f"Cannot move from {status} to {new_status}")
        if new_status == "Open":
            changes["assignee_id"] = None
            changes["assignee"] = None
        elif not assignee_id and (not review or "assignee_id" in changes or "status" in changes):
            # Legacy assigned tickets must be mapped to an engineer by an admin.
            raise WorkflowError(f"{new_status} tickets require an engineer account")
        if "priority" in changes:
            changes["due_at"] = deadline(current["created_at"], changes["priority"])
        changes = {k: v for k, v in changes.items() if current.get(k) != v}
        if not changes and not review:
            return current
        return self.repository.update(current, changes, user, review=review)

    def archive(self, ticket_id, user):
        if user["role"] != "admin":
            raise Forbidden("Only administrators can archive tickets")
        self.repository.archive(self.get(ticket_id, user), user)
