"""Administrative CLI. No default accounts or hardcoded credentials."""
import argparse
from getpass import getpass

from app.database import Database
from app.schemas import UserCreate
from app.security import AccountExists, AuthRepository


def main():
    parser = argparse.ArgumentParser(description="Manage HelpDesk Pro")
    parser.add_argument("command", choices=["create-admin"])
    parser.add_argument("--name", required=True)
    parser.add_argument("--email", required=True)
    args = parser.parse_args()
    password = getpass("Administrator password (12+ characters): ")
    if password != getpass("Confirm password: "):
        parser.error("Passwords do not match")
    try:
        data = UserCreate(name=args.name, email=args.email, password=password, role="admin")
    except ValueError:
        parser.error("Invalid name, email or password (password must have 12–128 characters)")
    database = Database()
    database.initialize()
    try:
        AuthRepository(database).create_user(data.name, data.email, data.password, data.role.value)
    except AccountExists:
        parser.error("Account already exists")
    print("Administrator account created.")


if __name__ == "__main__":
    main()
