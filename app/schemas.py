"""Typed request/response contracts and validation."""
from enum import Enum
from typing import Annotated
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator


class Priority(str, Enum):
    LOW = "Low"
    MEDIUM = "Medium"
    HIGH = "High"
    CRITICAL = "Critical"


class Category(str, Enum):
    HARDWARE = "Hardware"
    NETWORK = "Network"
    SOFTWARE = "Software"
    ACCESS = "Access"
    SECURITY = "Security"
    OTHER = "Other"


class Status(str, Enum):
    OPEN = "Open"
    ASSIGNED = "Assigned"
    IN_PROGRESS = "In Progress"
    RESOLVED = "Resolved"
    CLOSED = "Closed"


class Role(str, Enum):
    EMPLOYEE = "employee"
    ENGINEER = "engineer"
    ADMIN = "admin"


ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Description = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
Email = Annotated[str, StringConstraints(strip_whitespace=True, to_lower=True, max_length=254, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$")]
Password = Annotated[str, StringConstraints(min_length=12, max_length=128)]


class Register(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: ShortText
    email: Email
    password: Password


class UserCreate(Register):
    role: Role


class Login(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: Email
    password: Annotated[str, StringConstraints(min_length=1, max_length=128)]


class User(BaseModel):
    id: int
    name: str
    email: str
    role: Role
    created_at: str


class TicketCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: ShortText
    description: Description
    priority: Priority = Priority.MEDIUM


class TicketUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(ge=1)
    title: ShortText | None = None
    description: Description | None = None
    priority: Priority | None = None
    status: Status | None = None
    assignee_id: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def validate_updates(self):
        fields = self.model_fields_set - {"version"}
        if not fields:
            raise ValueError("Provide at least one field to update")
        for field in fields - {"assignee_id"}:
            if getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        return self


class Ticket(TicketCreate):
    # Public response intentionally omits internal prediction storage fields.
    model_config = ConfigDict(extra="ignore")
    id: int
    category: Category
    triage_reviewed_at: str | None
    employee: str
    created_by: int | None
    status: Status
    assignee: str | None
    assignee_id: int | None
    created_at: str
    updated_at: str
    due_at: str
    version: int
    archived: bool


class TicketList(BaseModel):
    items: list[Ticket]
    total: int = Field(ge=0)


class Summary(BaseModel):
    total: int
    open: int
    active: int
    resolved: int
    critical: int
    overdue: int


class CommentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    body: Description


class Comment(BaseModel):
    id: int
    ticket_id: int
    author: str
    body: str
    created_at: str


class Activity(BaseModel):
    id: int
    actor: str
    action: str
    detail: str
    created_at: str


class Notification(BaseModel):
    id: int
    ticket_id: int
    kind: str
    message: str
    created_at: str
    read_at: str | None


class NotificationList(BaseModel):
    items: list[Notification]
    total: int = Field(ge=0)
    unread: int = Field(ge=0)


class Attachment(BaseModel):
    id: int
    ticket_id: int
    filename: str
    media_type: str
    size_bytes: int = Field(gt=0)
    sha256: str
    uploaded_by: int
    uploader: str
    created_at: str


class SkillsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    skills: list[Category] = Field(max_length=6)


class EngineerSkills(BaseModel):
    id: int
    name: str
    active_tickets: int = Field(ge=0)
    skills: list[Category]


class EngineerRecommendation(BaseModel):
    id: int
    name: str
    active_tickets: int = Field(ge=0)
    matched_skill: Category


class TriageReview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(ge=1)
    category: Category
    priority: Priority | None = None
    assignee_id: int | None = Field(default=None, ge=1)


class TriageResult(BaseModel):
    category: Category
    predicted_category: Category
    model_score: float = Field(ge=0, le=1)
    suggested_priority: Priority
    category_reason: str
    priority_reason: str
    triage_model: str
    triage_reviewed_at: str | None
    triage_reviewed_by: int | None
    ranking_category: Category
    recommendations: list[EngineerRecommendation]
