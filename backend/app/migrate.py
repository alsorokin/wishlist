import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from alembic import command
from alembic.config import Config

from .database import DEFAULT_DB, ROOT, sqlite_engine


def utc_timestamp(value):
    if value is None:
        return None
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo:
        stamp = stamp.astimezone(timezone.utc).replace(tzinfo=None)
    return stamp.isoformat(" ", timespec="microseconds")


def upgrade(engine):
    config = Config(ROOT / "backend/alembic.ini")
    with engine.begin() as db:
        db.exec_driver_sql("BEGIN IMMEDIATE")
        config.attributes["connection"] = db
        command.upgrade(config, "head")


def copy_legacy(source: Path, destination: Path):
    """Publish a new database only after a consistent, validated import."""
    if destination.exists():
        raise FileExistsError(f"Will not overwrite {destination}")
    with TemporaryDirectory(dir=destination.parent) as directory:
        target = Path(directory) / "new.db"
        engine = sqlite_engine(target)
        try:
            upgrade(engine)
            with engine.begin() as db:
                run = db.exec_driver_sql
                db.connection.driver_connection.create_function("utc_timestamp", 1, utc_timestamp)
                run("ATTACH DATABASE ? AS legacy", (source.resolve().as_uri() + "?mode=ro",))
                run("BEGIN")
                if run("PRAGMA legacy.integrity_check").scalar() != "ok" or run(
                    "PRAGMA legacy.foreign_key_check"
                ).first():
                    raise ValueError("Legacy database failed integrity checks.")
                run("""UPDATE profiles SET
                       country=COALESCE((SELECT value FROM legacy.settings WHERE key='country'), 'US'),
                       auto_sync=EXISTS(SELECT 1 FROM legacy.settings WHERE key='auto_sync' AND value='true')
                       WHERE id=1""")
                run("""INSERT INTO wishlist_entries(id, profile_id, title, image, created_at)
                       SELECT id, 1, title, image, created_at FROM legacy.games""")
                run("""INSERT INTO store_products(store, product_id, slug)
                       SELECT store, product_id, slug FROM legacy.offers""")
                run("""INSERT INTO wishlist_listings(profile_id, entry_id, store, product_id)
                       SELECT 1, game_id, store, product_id FROM legacy.offers""")
                run("""INSERT INTO regional_prices
                       (store, product_id, country, price, checked_at, attempted_at, refresh_failed)
                       SELECT p.store, o.product_id, p.country, p.price,
                              utc_timestamp(p.checked_at), utc_timestamp(p.attempted_at), p.refresh_failed
                       FROM legacy.price_cache p JOIN legacy.offers o USING(game_id, store)""")
                for old, new in (("games", "wishlist_entries"), ("offers", "wishlist_listings"),
                                 ("offers", "store_products"), ("price_cache", "regional_prices")):
                    if run(f"SELECT count(*) FROM legacy.{old}").scalar() != run(
                        f"SELECT count(*) FROM {new}"
                    ).scalar():
                        raise ValueError(f"Row count mismatch for {new}")
                if run("PRAGMA main.foreign_key_check").first():
                    raise ValueError("Migrated database failed foreign key checks.")
        finally:
            engine.dispose()
        target.chmod(0o600)
        os.link(target, destination)


def initialize(path):
    legacy = ROOT / "wishlist.db"
    if path == DEFAULT_DB and not path.exists() and legacy.is_file():
        copy_legacy(legacy, path)
    engine = sqlite_engine(path)
    upgrade(engine)
    return engine


def backup(source: Path, destination: Path):
    with TemporaryDirectory(dir=destination.parent) as directory:
        target = Path(directory) / "snapshot.db"
        src = sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)
        dst = sqlite3.connect(target)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        target.chmod(0o600)
        os.link(target, destination)
