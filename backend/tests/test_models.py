from datetime import datetime, timezone

import pytest
from sqlalchemy import delete, insert, select
from sqlalchemy.exc import IntegrityError

from app.database import make_engine
from app.models import Base, Profile, RegionalPrice, StoreProduct, WishlistEntry, WishlistListing


@pytest.fixture
def db():
    engine = make_engine("sqlite://")
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        conn.execute(insert(Profile), [{"id": 1}, {"id": 2}])
        conn.execute(insert(WishlistEntry), [
            {"id": 10, "profile_id": 1, "title": "Game"},
            {"id": 11, "profile_id": 1, "title": "Another edition"},
            {"id": 20, "profile_id": 2, "title": "My edition"},
        ])
        conn.execute(insert(StoreProduct), [
            {"store": "steam", "product_id": "123"},
            {"store": "steam", "product_id": "456"},
            {"store": "gog", "product_id": "123"},
        ])
        conn.execute(insert(WishlistListing), {
            "profile_id": 1, "entry_id": 10, "store": "steam", "product_id": "123",
        })
        yield conn
    engine.dispose()


@pytest.mark.parametrize("profile,entry,product", [
    (2, 11, "123"),  # Another profile's entry
    (1, 11, "123"),  # Already grouped by this profile
    (1, 10, "456"),  # Same store twice on one entry
])
def test_invalid_groupings(db, profile, entry, product):
    with pytest.raises(IntegrityError), db.begin_nested():
        db.execute(insert(WishlistListing), {
            "profile_id": profile, "entry_id": entry, "store": "steam", "product_id": product,
        })


def test_personal_groupings_share_products_and_regional_prices(db):
    db.execute(insert(WishlistListing), [
        {"profile_id": 2, "entry_id": 20, "store": "steam", "product_id": "123"},
        {"profile_id": 1, "entry_id": 10, "store": "gog", "product_id": "123"},
    ])
    for country in ("US", "DE"):
        db.execute(insert(RegionalPrice), {
            "store": "steam", "product_id": "123", "country": country,
            "attempted_at": datetime.now(timezone.utc),
        })

    db.execute(delete(Profile).where(Profile.id == 1))
    assert db.execute(select(WishlistEntry.id)).scalars().all() == [20]
    assert db.execute(select(WishlistListing.entry_id, WishlistListing.store)).all() == [(20, "steam")]
    assert set(db.scalars(select(RegionalPrice.country))) == {"US", "DE"}
