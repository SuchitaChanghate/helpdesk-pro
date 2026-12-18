"""Request and response schemas: validation at the API boundary."""

from enum import Enum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator


class Priority(str, Enum):
    LOW = "Low"
    MEDIUM = "Medium"
    HIGH = "High"
    CRITICAL = "Critical"


class Status(str, Enum):
    OPEN = "Open"
    ASSIGNED = "Assigned"
    IN_PROGRESS = "In Progress"
    RESOLVED = "Resolved"
    CLOSED = "Closed"


ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Description = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class TicketCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    employee: ShortText
    title: ShortText
    description: Description
    priority: Priority = Priority.MEDIUM


class TicketUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    employee: ShortText | None = None
    title: ShortText | None = None
    description: Description | None = None
    priority: Priority | None = None
    status: Status | None = None
    assignee: ShortText | None = None

    @model_validator(mode="after")
    def validate_required_fields(self):
        # Only assignee can be explicitly cleared. Omitted fields remain unchanged.
        for field in self.model_fields_set - {"assignee"}:
            if getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        if not self.model_fields_set:
            raise ValueError("Provide at least one field to update")
        return self


class Ticket(TicketCreate):
    id: int
    status: Status
    assignee: str | None
    created_at: str
    updated_at: str


class TicketList(BaseModel):
    items: list[Ticket]
    total: int = Field(ge=0)


class Summary(BaseModel):
    total: int
    open: int
    active: int
    resolved: int
    critical: int
