import concurrent.futures
import re
from collections import Counter, defaultdict

from sqlalchemy import text

from . import stores
from .models import WishlistEntry
from .stores import STORES, WISHLIST_SOURCES, normalized_title, valid_offer
from .wishlist import create_entry, link, snapshot


def import_wishlist(db, profile_id, country, store, source):
    if not isinstance(store, str) or store not in WISHLIST_SOURCES or not isinstance(source, str):
        raise ValueError("Invalid import request.")
    if len(source) > (512 * 1024 if store == "gog" else 4096):
        raise ValueError("Invalid import request.")
    ids, ambiguous_empty = WISHLIST_SOURCES[store](source)
    if len(ids) > 10000 or any(not re.fullmatch(r"[0-9]{1,20}", item) for item in ids):
        raise ValueError("The store returned an invalid wishlist.")
    ids = list(dict.fromkeys(ids))
    existing = {offer["product_id"]: game for game in snapshot(db, profile_id)
                for offer in game["offers"] if offer["store"] == store}
    db.commit()
    pending = [item for item in ids if item not in existing]
    repair_ids = [item for item in ids if item in existing and store == "gog"
                  and re.fullmatch(r"https://images(?:-[0-9]+)?\.(?:gog-statics\.com|gog\.com)/.+",
                                   existing[item]["image"])]
    products, repairs, failed, cover_failed = [], [], 0, 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(stores.import_product, store, item, country) for item in pending + repair_ids]
        for item, future in zip(pending + repair_ids, futures):
            try:
                product = future.result()
                if valid_offer(product)[:2] != (store, item):
                    raise ValueError("Invalid product.")
                title, image = product.get("title"), product.get("image")
                if not isinstance(title, str) or not 1 <= len(title.strip()) <= 300:
                    raise ValueError("Invalid title.")
                if not isinstance(image, str) or len(image) > 2000:
                    raise ValueError("Invalid image.")
                if item in existing:
                    repairs.append(product)
                else:
                    products.append(product)
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                if item in existing:
                    cover_failed += 1
                else:
                    failed += 1
    searches = []
    candidates = [(item, existing[item]["title"], existing[item]["id"]) for item in ids if item in existing]
    candidates.extend((product["product_id"], product["title"], None) for product in products)
    for product_id, title, game_id in candidates:
        for other_store in STORES:
            if other_store == store:
                continue
            if game_id is not None and any(
                item["store"] == other_store for item in existing[product_id]["offers"]
            ):
                continue
            searches.append((product_id, title, other_store))
    store_matches, match_failed = [], 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(stores.search_store, other_store, title, country)
                   for _, title, other_store in searches]
        for (product_id, title, other_store), future in zip(searches, futures):
            try:
                exact = [item for item in future.result()
                         if normalized_title(item["title"]) == normalized_title(title)]
                if len(exact) == 1 and valid_offer(exact[0])[0] == other_store:
                    store_matches.append((product_id, exact[0]))
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                match_failed += 1
    added = linked = skipped = 0
    # Serialize the duplicate check and writes against other imports and manual additions.
    db.execute(text("BEGIN IMMEDIATE"))
    titles = defaultdict(list)
    claimed = {}
    occupied = set()
    for game in snapshot(db, profile_id):
        titles[normalized_title(game["title"])].append(game["id"])
        for offer in game["offers"]:
            claimed[offer["store"], offer["product_id"]] = game["id"]
            occupied.add((game["id"], offer["store"]))
    for product in products:
        key = (store, product["product_id"])
        if key in claimed:
            skipped += 1
            continue
        matches = titles[normalized_title(product["title"])]
        if len(matches) == 1 and (matches[0], store) not in occupied:
            entry_id = matches[0]
            link(db, profile_id, entry_id, product)
            linked += 1
        else:
            entry_id = create_entry(db, profile_id, product)
            matches.append(entry_id)
            added += 1
        claimed[key] = entry_id
        occupied.add((entry_id, store))
    covers_updated = 0
    for product in repairs:
        entry_id = claimed.get((store, product["product_id"]))
        if not entry_id or not product.get("old_image") or not product["image"]:
            continue
        entry = db.get(WishlistEntry, entry_id)
        if entry.image == product["old_image"] and entry.image != product["image"]:
            entry.image = product["image"]
            covers_updated += 1
    store_linked = 0
    counts = Counter((offer["store"], offer["product_id"]) for _, offer in store_matches)
    for product_id, offer in store_matches:
        key = (offer["store"], offer["product_id"])
        entry_id = claimed.get((store, product_id))
        if not entry_id or counts[key] != 1 or key in claimed or (entry_id, offer["store"]) in occupied:
            continue
        link(db, profile_id, entry_id, offer)
        occupied.add((entry_id, offer["store"]))
        claimed[key] = entry_id
        store_linked += 1
    db.commit()
    return {"added": added, "linked": linked, "skipped": len(ids) - len(pending) + skipped,
            "failed": failed, "store_linked": store_linked, "match_failed": match_failed,
            "covers_updated": covers_updated, "cover_failed": cover_failed,
            "ambiguous_empty": ambiguous_empty}
