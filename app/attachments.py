"""Bounded, access-controlled ticket attachments backed by the application database."""

import hashlib
import unicodedata
from pathlib import PurePath
from urllib.parse import quote

from app.notifications import enqueue
from app.repository import TicketRepository, visibility
from app.security import now

MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_TICKET_BYTES = 25 * 1024 * 1024
MAX_TICKET_FILES = 10
ALLOWED_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".pdf": "application/pdf",
    ".txt": "text/plain",
    ".log": "text/plain",
    ".csv": "text/csv",
}


class AttachmentNotFound(Exception):
    pass


class AttachmentDenied(Exception):
    pass


class InvalidAttachment(Exception):
    pass


class AttachmentTooLarge(Exception):
    pass


class AttachmentQuota(Exception):
    pass


class AttachmentCorrupt(Exception):
    pass


def validate_filename(filename: str) -> tuple[str, str]:
    """Keep a display name only; never interpret it as a filesystem path."""
    name = unicodedata.normalize("NFC", filename)
    if (
        not 1 <= len(name) <= 120
        or name != name.strip()
        or name.startswith(".")
        or ".." in name
        or name.endswith(".")
        or any(ch in name for ch in '<>:"/\\|?*')
        or any(unicodedata.category(ch).startswith("C") for ch in name)
    ):
        raise InvalidAttachment("Use a filename without paths, control characters or reserved punctuation.")
    if name.split(".", 1)[0].upper() in {
        "CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))
    }:
        raise InvalidAttachment("Use a different filename.")
    extension = PurePath(name).suffix.lower()
    if extension not in ALLOWED_TYPES:
        raise InvalidAttachment("Allowed file types: PNG, JPG, JPEG, PDF, TXT, LOG and CSV.")
    return name, extension


def validate_payload(name: str, content: bytes) -> tuple[str, str, str]:
    filename, ext = validate_filename(name)
    if not content:
        raise InvalidAttachment("Empty files are not accepted.")
    if len(content) > MAX_FILE_BYTES:
        raise AttachmentTooLarge("Each file must be 5 MB or smaller.")
    if ext == ".png":
        valid = content.startswith(b"\x89PNG\r\n\x1a\n") and content.endswith(b"IEND\xaeB`\x82")
    elif ext in {".jpg", ".jpeg"}:
        valid = content.startswith(b"\xff\xd8\xff") and content.endswith(b"\xff\xd9")
    elif ext == ".pdf":
        valid = content.startswith(b"%PDF-") and b"%%EOF" in content[-1024:]
    else:
        try:
            decoded = content.decode("utf-8-sig")
            valid = not any(unicodedata.category(ch) == "Cc" and ch not in "\t\r\n" for ch in decoded)
        except UnicodeDecodeError:
            valid = False
    if not valid:
        raise InvalidAttachment("The file contents do not match the allowed file type.")
    return filename, ALLOWED_TYPES[ext], hashlib.sha256(content).hexdigest()


def content_disposition(filename: str) -> str:
    return "attachment; filename=\"download\"; filename*=UTF-8''" + quote(filename, safe="")


class AttachmentRepository:
    """All binary reads and writes are constrained by ticket permissions."""

    def __init__(self, database):
        self.database = database

    @staticmethod
    def _lock_ticket(db, ticket_id, user):
        scope, params = visibility(user)
        row = db.execute(f"""UPDATE tickets SET updated_at=?,version=version+1
            WHERE id=? AND archived=0 AND {scope} RETURNING *""",
            [now(), ticket_id, *params]).fetchone()
        if not row:
            raise AttachmentNotFound("Active ticket not found.")
        return dict(row)

    @staticmethod
    def _visible_scope(user):
        scope, params = visibility(user)
        if user["role"] != "admin":
            scope += " AND t.archived=0"
        return scope, params

    def list(self, ticket_id, user):
        scope, params = self._visible_scope(user)
        with self.database.connection() as db:
            # Separate ticket check allows a visible empty list but not a direct-object leak.
            row = db.execute(f"SELECT t.id FROM tickets t WHERE t.id=? AND {scope}", [ticket_id, *params]).fetchone()
            if not row:
                raise AttachmentNotFound("Ticket not found.")
            rows = db.execute(f"""SELECT a.id,a.ticket_id,a.filename,a.media_type,a.size_bytes,
                a.sha256,a.uploaded_by,u.name AS uploader,a.created_at
                FROM attachments a JOIN tickets t ON t.id=a.ticket_id JOIN users u ON a.uploaded_by=u.id
                WHERE a.ticket_id=? AND a.deleted_at IS NULL AND {scope} ORDER BY a.id DESC""",
                [ticket_id, *params]).fetchall()
            return [dict(r) for r in rows]

    def add(self, ticket_id, user, filename, content):
        name, media_type, digest = validate_payload(filename, content)
        stamp = now()
        with self.database.connection() as db:
            ticket = self._lock_ticket(db, ticket_id, user)
            usage = db.execute("""SELECT COUNT(*) AS files, COALESCE(SUM(size_bytes),0) AS bytes
                FROM attachments WHERE ticket_id=? AND deleted_at IS NULL""", (ticket_id,)).fetchone()
            if usage["files"] >= MAX_TICKET_FILES or usage["bytes"] + len(content) > MAX_TICKET_BYTES:
                raise AttachmentQuota("Ticket attachment quota reached (10 files or 25 MB total).")
            row = db.execute("""INSERT INTO attachments
                (ticket_id,filename,media_type,size_bytes,sha256,content,uploaded_by,created_at)
                VALUES (?,?,?,?,?,?,?,?) RETURNING id,ticket_id,filename,media_type,size_bytes,sha256,uploaded_by,created_at""",
                (ticket_id, name, media_type, len(content), digest, content, user["id"], stamp)).fetchone()
            TicketRepository.activity(db, ticket_id, user, "Attachment added", name)
            enqueue(db, ticket_id, [ticket["created_by"], ticket["assignee_id"]], "attachment",
                    f"attachment:{row['id']}:added", f"An attachment was added to ticket #{ticket_id}.", user["id"])
            return {**dict(row), "uploader": user["name"]}

    def download(self, ticket_id, attachment_id, user):
        scope, params = self._visible_scope(user)
        with self.database.connection() as db:
            row = db.execute(f"""SELECT a.filename,a.content,a.sha256,a.size_bytes FROM attachments a
                JOIN tickets t ON t.id=a.ticket_id WHERE a.id=? AND a.ticket_id=?
                    AND a.deleted_at IS NULL AND {scope}""", [attachment_id, ticket_id, *params]).fetchone()
        if not row or row["content"] is None:
            raise AttachmentNotFound("Attachment not found.")
        content = bytes(row["content"])
        if len(content) != row["size_bytes"] or hashlib.sha256(content).hexdigest() != row["sha256"]:
            raise AttachmentCorrupt("Attachment integrity check failed.")
        return row["filename"], content

    def remove(self, ticket_id, attachment_id, user):
        with self.database.connection() as db:
            ticket = self._lock_ticket(db, ticket_id, user)
            row = db.execute("""SELECT id,filename,uploaded_by FROM attachments
                WHERE id=? AND ticket_id=? AND deleted_at IS NULL""", (attachment_id, ticket_id)).fetchone()
            if not row:
                raise AttachmentNotFound("Attachment not found.")
            if user["role"] != "admin" and row["uploaded_by"] != user["id"]:
                raise AttachmentDenied("Only the uploader or an administrator can remove this file.")
            db.execute("""UPDATE attachments SET content=NULL,deleted_at=?,deleted_by=?
                WHERE id=? AND deleted_at IS NULL""", (now(), user["id"], attachment_id))
            TicketRepository.activity(db, ticket_id, user, "Attachment removed", row["filename"])
            enqueue(db, ticket_id, [ticket["created_by"], ticket["assignee_id"]], "attachment",
                    f"attachment:{attachment_id}:removed", f"An attachment was removed from ticket #{ticket_id}.", user["id"])
