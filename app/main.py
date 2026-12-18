"""FastAPI application: HTTP routes connect the interface to Python logic."""

import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.database import Database
from app.repository import TicketRepository
from app.schemas import Priority, Status, Summary, Ticket, TicketCreate, TicketList, TicketUpdate
from app.service import TicketNotFound, TicketService, WorkflowError

ROOT = Path(__file__).resolve().parent.parent
STATIC = Path(__file__).resolve().parent / "static"


def create_app(db_path: str | Path | None = None) -> FastAPI:
    database = Database(db_path or os.environ.get("HELPDESK_DB_PATH", str(ROOT / "helpdesk.db")))
    repository = TicketRepository(database)
    service = TicketService(repository)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        database.initialize()
        yield

    app = FastAPI(title="HelpDesk Pro", version="0.1.0", lifespan=lifespan)
    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.exception_handler(TicketNotFound)
    async def missing_ticket(request: Request, exc: TicketNotFound):
        return JSONResponse(status_code=404, content={"detail": str(exc)})

    @app.exception_handler(WorkflowError)
    async def invalid_workflow(request: Request, exc: WorkflowError):
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    @app.get("/", include_in_schema=False)
    def dashboard():
        return FileResponse(STATIC / "index.html")

    @app.get("/api/health")
    def health():
        return {"status": "ok"}

    @app.get("/api/summary", response_model=Summary)
    def summary():
        return repository.summary()

    @app.get("/api/tickets", response_model=TicketList)
    def list_tickets(
        status: Status | None = None,
        priority: Priority | None = None,
        search: str | None = Query(default=None, max_length=120),
        limit: int = Query(default=100, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
    ):
        return repository.list(status, priority, search, limit, offset)

    @app.post("/api/tickets", response_model=Ticket, status_code=201)
    def create_ticket(data: TicketCreate):
        return service.create(data)

    @app.get("/api/tickets/{ticket_id}", response_model=Ticket)
    def get_ticket(ticket_id: int):
        return service.get(ticket_id)

    @app.patch("/api/tickets/{ticket_id}", response_model=Ticket)
    def update_ticket(ticket_id: int, data: TicketUpdate):
        return service.update(ticket_id, data)

    @app.delete("/api/tickets/{ticket_id}", status_code=204)
    def delete_ticket(ticket_id: int):
        service.delete(ticket_id)
        return Response(status_code=204)

    return app


app = create_app()
