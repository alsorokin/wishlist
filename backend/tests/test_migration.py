import sqlite3
from datetime import datetime, timezone

import pytest
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.migrate import backup, copy_legacy, initialize, upgrade
from app.models import Profile, RegionalPrice
from app.prices import list_cached_prices
from app.wishlist import snapshot


def test_copy_preserves_personal_data_and_cache_across_upgrades(tmp_path):
    source, target = tmp_path / "old #1.db", tmp_path / "new.db"
    db = sqlite3.connect(source)
    db.executescript("""
        CREATE TABLE games(id, title, image, created_at);
        INSERT INTO games VALUES(17, 'Game', 'cover', '2025-01-02 03:04:05');
        CREATE TABLE offers(game_id, store, product_id, slug);
        INSERT INTO offers VALUES(17, 'gog', '12', 'game'), (17, 'steam', '12', '');
        CREATE TABLE settings(key, value);
        INSERT INTO settings VALUES('country', 'DE'), ('auto_sync', 'true');
        CREATE TABLE price_cache(game_id, store, country, price, checked_at, attempted_at, refresh_failed);
        INSERT INTO price_cache VALUES
          (17,'steam','DE','{"status":"free"}','2025-01-03T02:00:00+02:00','2025-01-04T00:00:00+00:00',1),
          (17,'gog','US',NULL,NULL,'2025-01-01T00:00:00.123456+00:00',1);
    """)
    db.close()
    original = source.read_bytes()
    copy_legacy(source, target)
    assert source.read_bytes() == original
    with pytest.raises(FileExistsError):
        copy_legacy(source, target)
    engine = initialize(target)
    upgrade(engine)
    with Session(engine) as session:
        profile = session.get(Profile, 1)
        assert (profile.country, profile.auto_sync) == ("DE", True)
        game, = snapshot(session, 1)
        assert (game["id"], game["title"], game["image"], game["created_at"]) == (
            17, "Game", "cover", "2025-01-02 03:04:05"
        )
        assert [item["store"] for item in game["offers"]] == ["gog", "steam"]
        assert list_cached_prices(session, 1, "DE") == {
            "17:steam": {"status": "free", "checked_at": "2025-01-03T00:00:00+00:00", "refresh_error": True}
        }
        assert list_cached_prices(session, 1, "US") == {"17:gog": {"status": "error"}}
        attempted = session.scalar(select(RegionalPrice.attempted_at).filter_by(store="gog"))
        assert attempted.replace(tzinfo=timezone.utc) == datetime(2025, 1, 1, microsecond=123456, tzinfo=timezone.utc)
    engine.dispose()
    saved = tmp_path / "backup.db"
    backup(target, saved)
    restored = initialize(saved)
    with Session(restored) as session:
        assert snapshot(session, 1) == [game]
    restored.dispose()


def test_failed_copy_never_publishes_partial_database(tmp_path):
    source, target = tmp_path / "old.db", tmp_path / "target.db"
    source.touch()
    with pytest.raises(OperationalError):
        copy_legacy(source, target)
    assert not target.exists()
