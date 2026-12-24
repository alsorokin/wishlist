from collections import defaultdict

from sqlalchemy import select, text
from sqlalchemy.dialects.sqlite import insert

from . import library, stores
from .models import StoreProduct, WishlistEntry, WishlistListing


def snapshot(db, profile_id):
    rows = db.execute(
        select(WishlistEntry, StoreProduct)
        .join(WishlistListing, WishlistListing.entry_id == WishlistEntry.id)
        .join(StoreProduct)
        .where(WishlistEntry.profile_id == profile_id)
        .order_by(WishlistEntry.id.desc(), StoreProduct.store)
    )
    owned = library.owned_stores(db, profile_id)
    games = {}
    for entry, product in rows:
        game = games.setdefault(entry.id, {
            "id": entry.id, "title": entry.title, "image": entry.image,
            "created_at": entry.created_at.isoformat(" "), "offers": [],
            "owned_stores": owned.get(entry.id, []),
        })
        offer = {"store": product.store, "product_id": product.product_id, "slug": product.slug}
        game["offers"].append({**offer, "url": stores.store_url(offer)})
    return list(games.values())


def link(db, profile_id, entry_id, offer):
    store, product_id, slug = stores.valid_offer(offer)
    db.execute(insert(StoreProduct).values(
        store=store, product_id=product_id, slug=slug
    ).on_conflict_do_nothing())
    db.add(WishlistListing(profile_id=profile_id, entry_id=entry_id, store=store, product_id=product_id))
    db.flush()


def create_entry(db, profile_id, product):
    entry = WishlistEntry(profile_id=profile_id, title=product["title"].strip(), image=product["image"])
    db.add(entry)
    db.flush()
    link(db, profile_id, entry.id, product)
    return entry.id


def add_game(db, profile_id, product, candidates):
    db.execute(text("BEGIN IMMEDIATE"))
    entry_id = create_entry(db, profile_id, product)
    matches = defaultdict(list)
    for item in candidates:
        if item["store"] != product["store"] and (
            stores.normalized_title(item["title"]) == stores.normalized_title(product["title"])
        ):
            matches[item["store"]].append(item)
    failed = False
    for group in matches.values():
        if len(group) != 1:
            continue
        item = group[0]
        try:
            store, product_id, _ = stores.valid_offer(item)
        except ValueError:
            failed = True
            continue
        if db.scalar(select(WishlistListing.entry_id).filter_by(
            profile_id=profile_id, store=store, product_id=product_id
        )) is not None:
            failed = True
            continue
        link(db, profile_id, entry_id, item)
    db.commit()
    return {"id": entry_id, "link_failed": failed}
