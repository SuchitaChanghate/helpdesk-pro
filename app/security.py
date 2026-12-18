"""Password hashing and opaque, expiring server-side sessions."""

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

from app.database import Database

PBKDF2_ROUNDS = 600_000
SESSION_HOURS = 12
COOKIE_NAME = "helpdesk_session"


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def password_hash(password: str) -> str:
    salt = secrets.token_bytes(16)
    result = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, PBKDF2_ROUNDS)
    return f"pbkdf2_sha256${PBKDF2_ROUNDS}${salt.hex()}${result.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algorithm, rounds, salt, expected = stored.split("$")
        if algorithm != "pbkdf2_sha256" or int(rounds) != PBKDF2_ROUNDS:
            return False
        actual = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(rounds))
        return hmac.compare_digest(actual.hex(), expected)
    except (ValueError, TypeError):
        return False


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class AccountExists(Exception):
    pass


class AuthRepository:
    def __init__(self, database: Database):
        self.database = database
        # Used for nonexistent accounts so failed logins perform the same hash work.
        self.dummy_hash = password_hash(secrets.token_urlsafe(24))

    def create_user(self, name, email, password, role="employee"):
        digest = password_hash(password)
        with self.database.connection() as db:
            row = db.execute(
                """INSERT INTO users (name,email,password_hash,role,created_at)
                   VALUES (?,?,?,?,?) ON CONFLICT(email) DO NOTHING
                   RETURNING id,name,email,role,created_at""",
                (name, email.lower(), digest, role, now()),
            ).fetchone()
            if row is None:
                raise AccountExists("An account with this email already exists")
            return dict(row)

    def authenticate(self, email, password):
        with self.database.connection() as db:
            row = db.execute("SELECT * FROM users WHERE email=?", (email.lower(),)).fetchone()
        digest = row["password_hash"] if row else self.dummy_hash
        if not verify_password(password, digest) or row is None:
            return None
        user = dict(row)
        del user["password_hash"]
        return user

    def session(self, user_id):
        token = secrets.token_urlsafe(32)
        expiry = (datetime.now(timezone.utc) + timedelta(hours=SESSION_HOURS)).isoformat(timespec="seconds")
        with self.database.connection() as db:
            db.execute("DELETE FROM sessions WHERE expires_at<=?", (now(),))
            db.execute("INSERT INTO sessions(token_hash,user_id,expires_at) VALUES (?,?,?)",
                       (token_digest(token), user_id, expiry))
        return token

    def current_user(self, token):
        if not token or len(token) > 256:
            return None
        with self.database.connection() as db:
            row = db.execute("""SELECT u.id,u.name,u.email,u.role,u.created_at
                FROM users u JOIN sessions s ON s.user_id=u.id
                WHERE s.token_hash=? AND s.expires_at>?""", (token_digest(token), now())).fetchone()
        return dict(row) if row else None

    def revoke(self, token):
        if token:
            with self.database.connection() as db:
                db.execute("DELETE FROM sessions WHERE token_hash=?", (token_digest(token),))

    def list_users(self, role=None):
        with self.database.connection() as db:
            sql = "SELECT id,name,email,role,created_at FROM users"
            if role:
                return [dict(r) for r in db.execute(sql + " WHERE role=? ORDER BY name,id", (role,)).fetchall()]
            return [dict(r) for r in db.execute(sql + " ORDER BY name,id").fetchall()]
