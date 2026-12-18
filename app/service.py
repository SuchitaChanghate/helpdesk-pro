"""Business logic: allowed workflow transitions and assignment requirements."""

from app.repository import TicketRepository
from app.schemas import TicketCreate, TicketUpdate


class TicketNotFound(Exception):
    pass


class WorkflowError(Exception):
    pass


TRANSITIONS = {
    "Open": {"Assigned"},
    "Assigned": {"Open", "In Progress"},
    "In Progress": {"Assigned", "Resolved"},
    "Resolved": {"In Progress", "Closed"},
    "Closed": {"Open"},
}


class TicketService:
    def __init__(self, repository: TicketRepository):
        self.repository = repository

    def create(self, data: TicketCreate):
        return self.repository.create(data.model_dump(mode="json"))

    def get(self, ticket_id: int):
        ticket = self.repository.get(ticket_id)
        if ticket is None:
            raise TicketNotFound(f"Ticket #{ticket_id} not found")
        return ticket

    def update(self, ticket_id: int, data: TicketUpdate):
        current = self.get(ticket_id)
        changes = data.model_dump(mode="json", exclude_unset=True)
        status = changes.get("status", current["status"])
        assignee = changes.get("assignee", current["assignee"])
        if status != current["status"] and status not in TRANSITIONS[current["status"]]:
            raise WorkflowError(f"Cannot move from {current['status']} to {status}")
        if status in {"Assigned", "In Progress", "Resolved", "Closed"} and not assignee:
            raise WorkflowError(f"{status} tickets require an assignee")
        updated = self.repository.update(ticket_id, changes)
        if updated is None:
            raise TicketNotFound(f"Ticket #{ticket_id} not found")
        return updated

    def delete(self, ticket_id: int):
        if not self.repository.delete(ticket_id):
            raise TicketNotFound(f"Ticket #{ticket_id} not found")
