"""HTTP API, cookie sessions, role-based access and dashboard entry point."""
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from app.database import Database
from app.reports import install_reports
from app.assistant import install_assistant
from app.attachments import (AttachmentRepository, AttachmentNotFound, AttachmentDenied,
                             InvalidAttachment, AttachmentTooLarge, AttachmentQuota, AttachmentCorrupt,
                             MAX_FILE_BYTES, content_disposition, validate_filename)
from app.repository import Conflict, TicketRepository
from app.notifications import NotificationRepository
from app.triage import SkillRepository, EngineerNotFound, prediction_for
from app.schemas import (Activity, Comment, CommentCreate, Login, Priority, Register, Role,
                         Status, Summary, Ticket, TicketCreate, TicketList, TicketUpdate, User, UserCreate, NotificationList, Attachment, Category, SkillsUpdate, EngineerSkills, TriageReview, TriageResult)
from app.security import AccountExists, AuthRepository, COOKIE_NAME, SESSION_HOURS
from app.service import Forbidden, TicketNotFound, TicketService, WorkflowError

STATIC = Path(__file__).resolve().parent / "static"


def create_app(db_path=None):
    database = Database(db_path)
    repository = TicketRepository(database)
    notifications = NotificationRepository(database)
    attachments = AttachmentRepository(database)
    skills = SkillRepository(database)
    service = TicketService(repository)
    auth = AuthRepository(database)
    secure_cookie = os.getenv("HELPDESK_SECURE_COOKIE", "0") == "1"

    @asynccontextmanager
    async def lifespan(app):
        database.initialize()
        yield

    app = FastAPI(title="HelpDesk Pro", version="0.7.0", lifespan=lifespan)
    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    for error, code in [(TicketNotFound, 404), (WorkflowError, 409), (Conflict, 409),
                        (Forbidden, 403), (AccountExists, 409), (AttachmentNotFound, 404),
                        (AttachmentDenied, 403), (InvalidAttachment, 422), (AttachmentTooLarge, 413),
                        (AttachmentQuota, 409), (AttachmentCorrupt, 500), (EngineerNotFound, 404)]:
        def handler_factory(status_code):
            async def handler(request, exc):
                return JSONResponse(status_code=status_code, content={"detail": str(exc)})
            return handler
        app.add_exception_handler(error, handler_factory(code))

    @app.middleware("http")
    async def response_headers(request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    def csrf(x_helpdesk_request: str = Header(default="")):
        # Cross-origin HTML forms cannot send this header; no CORS is enabled.
        if x_helpdesk_request != "1":
            raise HTTPException(403, "Add X-Helpdesk-Request: 1 to write requests")

    def current_user(request: Request):
        user = auth.current_user(request.cookies.get(COOKIE_NAME))
        if not user:
            raise HTTPException(401, "Sign in first")
        return user

    def admin(user=Depends(current_user)):
        if user["role"] != "admin":
            raise HTTPException(403, "Administrator access required")
        return user

    install_reports(app, database, admin)
    install_assistant(app, current_user, csrf)

    @app.get("/", include_in_schema=False)
    def dashboard():
        return FileResponse(STATIC / "index.html")

    @app.get("/api/health")
    def health():
        return {"status": "ok", "version": "0.7.0"}

    @app.post("/api/auth/register", response_model=User, status_code=201, dependencies=[Depends(csrf)])
    def register(data: Register):
        return auth.create_user(data.name, data.email, data.password)

    @app.post("/api/auth/login", response_model=User, dependencies=[Depends(csrf)])
    def login(data: Login, request: Request, response: Response):
        user = auth.authenticate(data.email, data.password)
        if not user:
            raise HTTPException(401, "Invalid email or password")
        auth.revoke(request.cookies.get(COOKIE_NAME))
        response.set_cookie(COOKIE_NAME, auth.session(user["id"]), max_age=SESSION_HOURS*3600,
                            httponly=True, secure=secure_cookie, samesite="strict", path="/")
        return user

    @app.post("/api/auth/logout", status_code=204, dependencies=[Depends(csrf)])
    def logout(request: Request):
        auth.revoke(request.cookies.get(COOKIE_NAME))
        response = Response(status_code=204)
        response.delete_cookie(COOKIE_NAME, httponly=True, secure=secure_cookie, samesite="strict")
        return response

    @app.get("/api/auth/me", response_model=User)
    def me(user=Depends(current_user)):
        return user

    @app.get("/api/users", response_model=list[User])
    def users(role: Role | None = None, user=Depends(admin)):
        return auth.list_users(role.value if role else None)

    @app.post("/api/users", response_model=User, status_code=201, dependencies=[Depends(csrf)])
    def add_user(data: UserCreate, user=Depends(admin)):
        return auth.create_user(data.name, data.email, data.password, data.role.value)

    @app.get("/api/engineers/skills", response_model=list[EngineerSkills])
    def list_skills(user=Depends(admin)):
        return skills.list()

    @app.put("/api/engineers/{engineer_id}/skills", response_model=EngineerSkills, dependencies=[Depends(csrf)])
    def update_skills(engineer_id: int, data: SkillsUpdate, user=Depends(admin)):
        return skills.replace(engineer_id, [category.value for category in data.skills])

    @app.get("/api/notifications", response_model=NotificationList)
    def inbox(unread: bool = False, limit: int = Query(default=30, ge=1, le=100),
              offset: int = Query(default=0, ge=0), user=Depends(current_user)):
        return notifications.list(user["id"], unread, limit, offset)

    @app.post("/api/notifications/read-all", dependencies=[Depends(csrf)])
    def mark_all_read(user=Depends(current_user)):
        return {"updated": notifications.mark_all_read(user["id"])}

    @app.post("/api/notifications/{notification_id}/read", status_code=204, dependencies=[Depends(csrf)])
    def mark_read(notification_id: int, user=Depends(current_user)):
        if not notifications.mark_read(notification_id, user["id"]):
            raise HTTPException(404, "Notification not found")
        return Response(status_code=204)

    @app.get("/api/summary", response_model=Summary)
    def summary(user=Depends(current_user)):
        return repository.summary(user)

    @app.get("/api/tickets", response_model=TicketList)
    def list_tickets(status: Status | None = None, priority: Priority | None = None,
                     search: str | None = Query(default=None, max_length=120),
                     limit: int = Query(default=100, ge=1, le=100), offset: int = Query(default=0, ge=0),
                     archived: bool = False, overdue: bool = False, category: Category | None = None,
                     user=Depends(current_user)):
        if archived and user["role"] != "admin":
            raise HTTPException(403, "Administrator access required")
        return repository.list(user, status, priority, search, limit, offset, archived, overdue, category)

    @app.post("/api/tickets", response_model=Ticket, status_code=201, dependencies=[Depends(csrf)])
    def create_ticket(data: TicketCreate, user=Depends(current_user)):
        return service.create(data, user)

    @app.get("/api/tickets/{ticket_id}", response_model=Ticket)
    def get_ticket(ticket_id: int, user=Depends(current_user)):
        return service.get(ticket_id, user, include_archived=True)

    @app.get("/api/tickets/{ticket_id}/triage", response_model=TriageResult)
    def ticket_triage(ticket_id: int, category: Category | None = None, user=Depends(current_user)):
        ticket = service.get(ticket_id, user, include_archived=True)
        prediction = prediction_for(ticket)
        ranking = category.value if category and user["role"] == "admin" else (
            ticket["category"] if ticket["triage_reviewed_at"] else prediction["predicted_category"])
        recommendations = skills.recommend(ranking) if (
            user["role"] == "admin" and not ticket["archived"] and ticket["status"] in {"Open", "Assigned", "In Progress"}
        ) else []
        return {**prediction, "category": ticket["category"], "triage_reviewed_at": ticket["triage_reviewed_at"],
                "triage_reviewed_by": ticket["triage_reviewed_by"], "ranking_category": ranking,
                "recommendations": recommendations}

    @app.post("/api/tickets/{ticket_id}/triage/review", response_model=Ticket, dependencies=[Depends(csrf)])
    def review_triage(ticket_id: int, data: TriageReview, user=Depends(admin)):
        return service.update(ticket_id, data, user, review=True)

    @app.patch("/api/tickets/{ticket_id}", response_model=Ticket, dependencies=[Depends(csrf)])
    def update_ticket(ticket_id: int, data: TicketUpdate, user=Depends(current_user)):
        return service.update(ticket_id, data, user)

    @app.delete("/api/tickets/{ticket_id}", status_code=204, dependencies=[Depends(csrf)])
    def archive_ticket(ticket_id: int, user=Depends(admin)):
        service.archive(ticket_id, user)
        return Response(status_code=204)

    @app.get("/api/tickets/{ticket_id}/comments", response_model=list[Comment])
    def comments(ticket_id: int, user=Depends(current_user)):
        service.get(ticket_id, user, include_archived=True)
        return repository.comments(ticket_id, user)

    @app.post("/api/tickets/{ticket_id}/comments", response_model=Comment, status_code=201, dependencies=[Depends(csrf)])
    def add_comment(ticket_id: int, data: CommentCreate, user=Depends(current_user)):
        return repository.add_comment(service.get(ticket_id, user), data.body, user)

    @app.get("/api/tickets/{ticket_id}/attachments", response_model=list[Attachment])
    def list_attachments(ticket_id: int, user=Depends(current_user)):
        return attachments.list(ticket_id, user)

    @app.post("/api/tickets/{ticket_id}/attachments", response_model=Attachment, status_code=201,
              dependencies=[Depends(csrf)], openapi_extra={"requestBody": {"required": True,
              "content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}}}})
    async def add_attachment(ticket_id: int, request: Request,
                             filename: str = Query(min_length=1, max_length=120), user=Depends(current_user)):
        # Authorize before reading the body, then recheck access in the storage transaction.
        await run_in_threadpool(service.get, ticket_id, user)
        validate_filename(filename)
        if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/octet-stream":
            raise HTTPException(415, "Upload the file as application/octet-stream.")
        length = request.headers.get("content-length")
        if length is not None:
            try:
                size = int(length)
                if size < 0:
                    raise ValueError()
            except ValueError:
                raise HTTPException(400, "Invalid Content-Length.")
            if size > MAX_FILE_BYTES:
                raise AttachmentTooLarge("Each file must be 5 MB or smaller.")
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > MAX_FILE_BYTES:
                raise AttachmentTooLarge("Each file must be 5 MB or smaller.")
            body.extend(chunk)
        return await run_in_threadpool(attachments.add, ticket_id, user, filename, bytes(body))

    @app.get("/api/tickets/{ticket_id}/attachments/{attachment_id}/download",
             response_class=Response, responses={200: {"content": {"application/octet-stream": {}}}})
    def download_attachment(ticket_id: int, attachment_id: int, user=Depends(current_user)):
        name, content = attachments.download(ticket_id, attachment_id, user)
        return Response(content, media_type="application/octet-stream",
                        headers={"Content-Disposition": content_disposition(name)})

    @app.delete("/api/tickets/{ticket_id}/attachments/{attachment_id}",
                status_code=204, dependencies=[Depends(csrf)])
    def remove_attachment(ticket_id: int, attachment_id: int, user=Depends(current_user)):
        attachments.remove(ticket_id, attachment_id, user)
        return Response(status_code=204)

    @app.get("/api/tickets/{ticket_id}/activity", response_model=list[Activity])
    def history(ticket_id: int, user=Depends(current_user)):
        service.get(ticket_id, user, include_archived=True)
        return repository.history(ticket_id, user)

    return app


app = create_app()
