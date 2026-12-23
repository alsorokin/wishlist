import os
from pathlib import Path

from sqlalchemy import URL, create_engine, event

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB = ROOT / "checkpoint.db"
LOCAL_PROFILE = 1


def database_path():
    return Path(os.environ.get("WISHLIST_DB", DEFAULT_DB)).resolve()


def sqlite_engine(path):
    return make_engine(URL.create("sqlite", database=str(path)))


def make_engine(url: str | URL):
    engine = create_engine(url, connect_args={"uri": True})
    if engine.dialect.name == "sqlite":
        @event.listens_for(engine, "connect")
        def enable_foreign_keys(connection, _):
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("PRAGMA busy_timeout = 10000")

    return engine
