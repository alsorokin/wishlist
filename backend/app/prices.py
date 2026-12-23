import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, text

from . import stores
from .models import RegionalPrice, StoreProduct, WishlistEntry, WishlistListing


def utc(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def cached_price(row):
    price = json.loads(row.price) if row.price else {"status": "error"}
    if row.checked_at:
        price["checked_at"] = utc(row.checked_at).isoformat()
    if row.refresh_failed and row.price:
        price["refresh_error"] = True
    return price


def list_cached_prices(db, profile_id, country):
    rows = db.execute(
        select(WishlistListing.entry_id, RegionalPrice)
        .join(RegionalPrice, (WishlistListing.store == RegionalPrice.store)
              & (WishlistListing.product_id == RegionalPrice.product_id))
        .where(WishlistListing.profile_id == profile_id, RegionalPrice.country == country)
    )
    return {f"{entry_id}:{row.store}": cached_price(row) for entry_id, row in rows}


def check_price(offer, country):
    attempted_at = datetime.now(timezone.utc)
    try:
        price = stores.get_price(offer, country)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        price = {"status": "error"}
    return price, attempted_at


def cache_price(db, profile_id, game_id, offer, country, price, attempted_at):
    store, product_id = offer["store"], offer["product_id"]
    listing = db.get(WishlistListing, (game_id, store))
    if not listing or listing.profile_id != profile_id or listing.product_id != product_id:
        return price
    row = db.get(RegionalPrice, (store, product_id, country))
    if row and utc(row.attempted_at) > attempted_at:
        return cached_price(row)
    if not row:
        row = RegionalPrice(store=store, product_id=product_id, country=country)
        db.add(row)
    row.attempted_at = attempted_at
    row.refresh_failed = price.get("status") == "error"
    if not row.refresh_failed:
        row.price = json.dumps(price)
        row.checked_at = attempted_at
    return cached_price(row)


def refresh(db, profile_id, country, stale=None, single=None):
    query = (
        select(WishlistListing.entry_id, StoreProduct.store, StoreProduct.product_id,
               StoreProduct.slug, WishlistEntry.title)
        .select_from(WishlistListing).join(StoreProduct).join(WishlistEntry)
        .where(WishlistListing.profile_id == profile_id)
    )
    if single:
        query = query.where(WishlistListing.entry_id == single[0], StoreProduct.store == single[1])
    if stale is not None:
        cutoff = datetime.now(timezone.utc) - timedelta(seconds=stale)
        query = query.where(~select(RegionalPrice.store).where(
            RegionalPrice.store == StoreProduct.store,
            RegionalPrice.product_id == StoreProduct.product_id,
            RegionalPrice.country == country, RegionalPrice.checked_at >= cutoff,
        ).exists())
    offers = [dict(row) for row in db.execute(query).mappings()]
    db.commit()
    if not offers:
        return {} if single else list_cached_prices(db, profile_id, country)
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [(offer.pop("entry_id"), offer, pool.submit(check_price, offer, country))
                   for offer in offers]
    # Never hold SQLite's writer lock while waiting for a store.
    db.execute(text("BEGIN IMMEDIATE"))
    prices = {}
    for entry_id, offer, future in futures:
        prices[f"{entry_id}:{offer['store']}"] = cache_price(
            db, profile_id, entry_id, offer, country, *future.result()
        )
    db.commit()
    return list_cached_prices(db, profile_id, country) if stale is not None else prices
