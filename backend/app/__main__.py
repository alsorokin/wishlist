import argparse
import os
from getpass import getpass
from pathlib import Path

import uvicorn
from sqlalchemy.orm import Session

from .auth import create_account
from .database import database_path
from .main import create_app
from .migrate import backup, copy_legacy, initialize


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(prog="python -m app")
    commands = parser.add_subparsers(dest="command")
    server = commands.add_parser("serve")
    server.add_argument("--container", action="store_true")
    commands.add_parser("migrate").add_argument("source", type=Path)
    commands.add_parser("backup").add_argument("destination", type=Path)
    account = commands.add_parser("create-user")
    account.add_argument("username")
    account.add_argument("--claim-local", action="store_true")
    args = parser.parse_args()
    path = database_path()
    if args.command == "migrate":
        copy_legacy(args.source, path)
        return
    if args.command == "backup":
        backup(path, args.destination)
        return
    engine = initialize(path)
    if args.command == "create-user":
        password = getpass("Password: ")
        if password != getpass("Confirm password: "):
            parser.error("Passwords do not match.")
        with Session(engine) as db:
            create_account(db, args.username, password, claim_local=args.claim_local)
        return
    origin = os.getenv("CHECKPOINT_ORIGIN")
    container = getattr(args, "container", False)
    if container and not origin:
        parser.error("Container hosting requires CHECKPOINT_ORIGIN.")
    port = int(os.environ.get("PORT", "8000"))
    app = create_app(engine, origin=origin, port=port)
    uvicorn.run(app, host="0.0.0.0" if container else "127.0.0.1", port=port, proxy_headers=False)


if __name__ == "__main__":
    main()
