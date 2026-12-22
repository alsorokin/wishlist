#!/usr/bin/env python3
"""A local wishlist with live Steam and GOG prices."""

import concurrent.futures
import json
import os
import re
import sqlite3
import threading
import unicodedata
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen

ROOT = Path(__file__).resolve().parent
DB_PATH = Path(os.environ.get("WISHLIST_DB", ROOT / "wishlist.db"))
PORT = int(os.environ.get("PORT", "8000"))
STORES = ("steam", "gog", "epic")
STORE_REQUESTS = {store: threading.BoundedSemaphore(3) for store in STORES}


def connect():
    db = sqlite3.connect(DB_PATH, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return db


def init_db():
    with connect() as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS games (
                id INTEGER PRIMARY KEY,
                title TEXT NOT NULL,
                image TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS offers (
                game_id INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
                store TEXT NOT NULL,
                product_id TEXT NOT NULL,
                slug TEXT NOT NULL DEFAULT '',
                PRIMARY KEY (game_id, store),
                UNIQUE (store, product_id)
            );
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS price_cache (
                game_id INTEGER NOT NULL,
                store TEXT NOT NULL,
                country TEXT NOT NULL,
                price TEXT,
                checked_at TEXT,
                attempted_at TEXT NOT NULL,
                refresh_failed INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (game_id, store, country),
                FOREIGN KEY (game_id, store) REFERENCES offers(game_id, store) ON DELETE CASCADE
            );
        """)


def country_code(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z]{2}", value):
        raise ValueError("Enter a two-letter country code, such as US or DE.")
    return value.upper()


def get_country(db):
    row = db.execute("SELECT value FROM settings WHERE key = 'country'").fetchone()
    return row["value"] if row else "US"


def get_auto_sync(db):
    row = db.execute("SELECT value FROM settings WHERE key = 'auto_sync'").fetchone()
    return row["value"] == "true" if row else False


def fetch_json(url, params):
    host = urlparse(url).hostname
    store = {
        "store.steampowered.com": "steam",
        "api.steampowered.com": "steam",
        "api.gog.com": "gog",
        "catalog.gog.com": "gog",
    }.get(host)
    if not store:
        raise ValueError("Unknown store endpoint.")
    request = Request(url + "?" + urlencode(params), headers={
        "User-Agent": "LocalGameWishlist/1.0",
        "Accept": "application/json",
    })
    with STORE_REQUESTS[store], urlopen(request, timeout=8) as response:
        return json.load(response)


def fetch_graphql(query, variables):
    request = Request("https://store.epicgames.com/graphql",
                      data=json.dumps({"query": query, "variables": variables}).encode(),
                      headers={
                          "User-Agent": "LocalGameWishlist/1.0",
                          "Accept": "application/json",
                          "Content-Type": "application/json",
                      }, method="POST")
    with STORE_REQUESTS["epic"], urlopen(request, timeout=8) as response:
        return json.load(response)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def steam_profile_id(source):
    if re.fullmatch(r"[0-9]{17}", source):
        return source
    profile = urlparse(source)
    if profile.scheme not in ("http", "https") or profile.netloc.lower() != "steamcommunity.com":
        raise ValueError("Enter a SteamID64 or a Steam Community profile URL.")
    numeric = re.fullmatch(r"/profiles/([0-9]{17})/?", profile.path)
    if numeric:
        return numeric.group(1)
    vanity = re.fullmatch(r"/id/([A-Za-z0-9_-]{1,128})/?", profile.path)
    if not vanity:
        raise ValueError("Enter a SteamID64 or a Steam Community profile URL.")
    url = f"https://steamcommunity.com/id/{vanity.group(1)}/?xml=1"
    request = Request(url, headers={"User-Agent": "LocalGameWishlist/1.0", "Accept": "application/xml"})
    with STORE_REQUESTS["steam"], build_opener(NoRedirect()).open(request, timeout=8) as response:
        xml = response.read(1024 * 1024 + 1)
    if len(xml) > 1024 * 1024 or b"<!DOCTYPE" in xml.upper():
        raise ValueError("Steam returned an invalid profile response.")
    try:
        profile_id = ET.fromstring(xml).findtext("steamID64")
    except ET.ParseError:
        raise ValueError("Steam returned an invalid profile response.") from None
    if not profile_id or not re.fullmatch(r"[0-9]{17}", profile_id):
        raise ValueError("Steam profile not found or unavailable.")
    return profile_id


def steam_wishlist(source):
    steam_id = steam_profile_id(source.strip())
    data = fetch_json("https://api.steampowered.com/IWishlistService/GetWishlist/v1/", {
        "steamid": steam_id,
    })
    response = data.get("response")
    if not isinstance(response, dict) or not isinstance(response.get("items", []), list):
        raise ValueError("Steam returned an invalid wishlist response.")
    return [str(item["appid"]) for item in response.get("items", [])], not response.get("items")


def gog_wishlist(source):
    try:
        data = json.loads(source)
    except (ValueError, RecursionError):
        raise ValueError("Paste the complete JSON from the GOG wishlist page.") from None
    if not isinstance(data, dict):
        raise ValueError("Paste the complete JSON from the GOG wishlist page.")
    wishlist = data.get("wishlist")
    if wishlist == []:
        return [], False
    if not isinstance(wishlist, dict):
        raise ValueError("GOG wishlist data is missing. Make sure you are signed in to GOG.")
    return list(wishlist), False


WISHLIST_SOURCES = {"steam": steam_wishlist, "gog": gog_wishlist}


def import_product(store, product_id, country):
    if store == "steam":
        data = fetch_json("https://store.steampowered.com/api/appdetails", {
            "appids": product_id, "cc": country, "l": "english",
        }).get(product_id, {})
        if not data.get("success"):
            raise ValueError("Product unavailable.")
        product = data["data"]
        return {"store": store, "product_id": product_id, "title": product["name"],
                "image": product.get("header_image") or "", "slug": ""}
    if store == "gog":
        product = fetch_json(f"https://api.gog.com/products/{product_id}", {})
        images = product.get("images") or {}
        def image_url(value):
            return "https:" + value if value.startswith("//") else value
        image = image_url(images.get("logo2x") or images.get("logo") or "")
        try:
            results = search_store("gog", product["title"], country)
            cover = next((item["image"] for item in results if item["product_id"] == product_id and item["image"]), "")
            if cover:
                image = cover
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass
        return {"store": store, "product_id": product_id, "title": product["title"],
                "image": image, "slug": product["slug"],
                "old_image": image_url(images.get("background") or "")}
    if store == "epic":
        results = search_store("epic", product_id, country)
        product = next((item for item in results if item["product_id"] == product_id), None)
        if not product:
            raise ValueError("Product unavailable.")
        return product
    raise ValueError("Unknown store.")


def normalized_title(title):
    return " ".join(unicodedata.normalize("NFKC", title).lower().split())


def import_wishlist(db, store, source):
    if not isinstance(store, str) or store not in WISHLIST_SOURCES or not isinstance(source, str):
        raise ValueError("Invalid import request.")
    if len(source) > (512 * 1024 if store == "gog" else 4096):
        raise ValueError("Invalid import request.")
    ids, ambiguous_empty = WISHLIST_SOURCES[store](source)
    if len(ids) > 10000 or any(not re.fullmatch(r"[0-9]{1,20}", item) for item in ids):
        raise ValueError("The store returned an invalid wishlist.")
    ids = list(dict.fromkeys(ids))
    existing = {row["product_id"]: dict(row) for row in db.execute(
        "SELECT o.product_id, g.id, g.title, g.image FROM offers o JOIN games g ON g.id = o.game_id WHERE o.store = ?",
        (store,)
    )}
    pending = [item for item in ids if item not in existing]
    repair_ids = [item for item in ids if item in existing and store == "gog"
                  and re.fullmatch(r"https://images(?:-[0-9]+)?\.(?:gog-statics\.com|gog\.com)/.+",
                                   existing[item]["image"])]
    products, repairs, failed, cover_failed = [], [], 0, 0
    country = get_country(db)
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(import_product, store, item, country) for item in pending + repair_ids]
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
            if game_id is not None and db.execute(
                "SELECT 1 FROM offers WHERE game_id = ? AND store = ?", (game_id, other_store)
            ).fetchone():
                continue
            searches.append((product_id, title, other_store))
    store_matches, match_failed = [], 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(search_store, other_store, title, country)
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
    db.execute("BEGIN IMMEDIATE")
    titles = {}
    for row in db.execute("SELECT id, title FROM games"):
        titles.setdefault(normalized_title(row["title"]), []).append(row["id"])
    for product in products:
        existing_offer = db.execute("SELECT game_id FROM offers WHERE store = ? AND product_id = ?",
                                    (store, product["product_id"])).fetchone()
        if existing_offer:
            skipped += 1
            continue
        title = product["title"].strip()
        key = normalized_title(title)
        matches = titles.get(key, [])
        if len(matches) == 1 and not db.execute(
            "SELECT 1 FROM offers WHERE game_id = ? AND store = ?", (matches[0], store)
        ).fetchone():
            game_id = matches[0]
            linked += 1
        else:
            game_id = db.execute("INSERT INTO games (title, image) VALUES (?, ?)",
                                 (title, product["image"])).lastrowid
            titles.setdefault(key, []).append(game_id)
            added += 1
        db.execute("INSERT INTO offers VALUES (?, ?, ?, ?)",
                   (game_id, store, product["product_id"], product["slug"]))
    covers_updated = 0
    for product in repairs:
        old_image = product.get("old_image")
        if not old_image or not product["image"] or old_image == product["image"]:
            continue
        cursor = db.execute(
            "UPDATE games SET image = ? WHERE image = ? AND id = "
            "(SELECT game_id FROM offers WHERE store = ? AND product_id = ?)",
            (product["image"], old_image, store, product["product_id"]),
        )
        covers_updated += cursor.rowcount
    store_linked = 0
    claims = Counter((offer["store"], offer["product_id"]) for _, offer in store_matches)
    for product_id, offer in store_matches:
        if claims[(offer["store"], offer["product_id"])] != 1:
            continue
        row = db.execute("SELECT game_id FROM offers WHERE store = ? AND product_id = ?",
                         (store, product_id)).fetchone()
        if not row:
            continue
        game_id = row["game_id"]
        if db.execute("SELECT 1 FROM offers WHERE (game_id = ? AND store = ?) OR (store = ? AND product_id = ?)",
                      (game_id, offer["store"], offer["store"], offer["product_id"])).fetchone():
            continue
        db.execute("INSERT INTO offers VALUES (?, ?, ?, ?)",
                   (game_id, offer["store"], offer["product_id"], offer["slug"]))
        store_linked += 1
    db.commit()
    return {"added": added, "linked": linked, "skipped": len(ids) - len(pending) + skipped,
            "failed": failed, "store_linked": store_linked, "match_failed": match_failed,
            "covers_updated": covers_updated, "cover_failed": cover_failed,
            "ambiguous_empty": ambiguous_empty}


def search_store(store, term, country):
    if store == "steam":
        data = fetch_json("https://store.steampowered.com/api/storesearch/", {
            "term": term, "l": "english", "cc": country,
        })
        return [{
            "store": store, "product_id": str(item["id"]), "title": item["name"],
            "image": item.get("tiny_image", ""), "slug": "",
        } for item in data.get("items", []) if item.get("type") == "app"][:12]
    if store == "gog":
        data = fetch_json("https://catalog.gog.com/v1/catalog", {
            "query": term.replace(":", " "), "countryCode": country, "locale": "en-US",
        })
        return [{
            "store": store, "product_id": str(item["id"]), "title": item["title"],
            "image": item.get("coverHorizontal") or "", "slug": item.get("slug") or "",
        } for item in data.get("products", []) if item.get("productType") == "game"][:12]
    if store == "epic":
        data = fetch_graphql(
            """query Search($keywords:String,$count:Int,$country:String!,$locale:String){Catalog{searchStore(keywords:$keywords,count:$count,country:$country,locale:$locale){elements{id title keyImages{type url} offerMappings{pageSlug pageType} catalogNs{mappings{pageSlug pageType}} productSlug urlSlug}}}}""",
            {"keywords": term, "count": 12, "country": country, "locale": "en-US"},
        )
        elements = data.get("data", {}).get("Catalog", {}).get("searchStore", {}).get("elements", [])
        results = []
        for item in elements:
            if not isinstance(item, dict) or not item.get("id") or not item.get("title"):
                continue
            images = item.get("keyImages") or []
            image = next((image["url"] for image in images
                          if isinstance(image, dict) and image.get("type") in ("OfferImageTall", "Thumbnail")
                          and image.get("url", "").startswith("https://")), "")
            if not image:
                image = next((image["url"] for image in images
                              if isinstance(image, dict) and image.get("url", "").startswith("https://")), "")
            slug = item.get("productSlug") or item.get("urlSlug") or ""
            mappings = item.get("offerMappings") or []
            if mappings:
                slug = mappings[0].get("pageSlug") or slug
            if not slug:
                catalog_mappings = (item.get("catalogNs") or {}).get("mappings") or []
                slug = next((mapping.get("pageSlug") for mapping in catalog_mappings
                             if mapping.get("pageType") == "productHome"), "")
            results.append({"store": "epic", "product_id": str(item["id"]), "title": item["title"],
                            "image": image, "slug": slug})
        return results
    raise ValueError("Unknown store.")


def get_price(offer, country):
    store, product_id = offer["store"], offer["product_id"]
    if store == "steam":
        data = fetch_json("https://store.steampowered.com/api/appdetails", {
            "appids": product_id, "cc": country, "l": "english",
        }).get(product_id, {})
        if not data.get("success"):
            return {"status": "unavailable"}
        product = data["data"]
        if product.get("is_free"):
            return {"status": "free"}
        price = product.get("price_overview")
        if not price:
            return {"status": "unavailable"}
        return {
            "status": "priced", "currency": price["currency"],
            "initial": price["initial"], "final": price["final"],
            "initial_formatted": price.get("initial_formatted", ""),
            "final_formatted": price.get("final_formatted", ""),
            "discount": price.get("discount_percent", 0),
        }
    if store == "gog":
        data = fetch_json(f"https://api.gog.com/products/{product_id}/prices", {
            "countryCode": country,
        })
        prices = data.get("_embedded", {}).get("prices", [])
        if not prices:
            return {"status": "unavailable"}
        price = prices[0]
        initial = int(price["basePrice"].split()[0])
        final = int(price["finalPrice"].split()[0])
        return {
            "status": "priced", "currency": price["currency"]["code"],
            "initial": initial, "final": final,
            "discount": round((initial - final) * 100 / initial) if initial else 0,
        }
    if store == "epic":
        data = fetch_graphql(
            """query Price($keywords:String,$count:Int,$country:String!,$locale:String){Catalog{searchStore(keywords:$keywords,count:$count,country:$country,locale:$locale){elements{id price(country:$country){totalPrice{discountPrice originalPrice currencyCode currencyInfo{decimals}}}}}}}""",
            {"keywords": offer.get("title") or offer.get("slug") or product_id,
             "count": 12, "country": country, "locale": "en-US"},
        )
        elements = data.get("data", {}).get("Catalog", {}).get("searchStore", {}).get("elements", [])
        element = next((item for item in elements if item.get("id") == product_id), None)
        if not element:
            return {"status": "unavailable"}
        price = (element.get("price") or {}).get("totalPrice")
        if not price:
            return {"status": "unavailable"}
        decimals = (price.get("currencyInfo") or {}).get("decimals", 2)
        try:
            factor = 10 ** int(decimals)
        except (TypeError, ValueError):
            factor = 100
        initial = int(price["originalPrice"]) * 100 // factor
        final = int(price["discountPrice"]) * 100 // factor
        currency = price["currencyCode"]
        if initial == 0 or final == 0:
            if final == 0:
                return {"status": "free"}
        discount = round((initial - final) * 100 / initial) if initial else 0
        return {"status": "priced", "currency": currency,
                "initial": initial, "final": final, "discount": discount}
    return {"status": "unavailable"}


def store_url(offer):
    if offer["store"] == "steam":
        return f"https://store.steampowered.com/app/{offer['product_id']}/"
    if offer["store"] == "gog":
        return f"https://www.gog.com/en/game/{offer['slug']}"
    return f"https://store.epicgames.com/en-US/p/{offer['slug']}"


def valid_offer(data):
    store = data.get("store")
    product_id = str(data.get("product_id", ""))
    slug = data.get("slug", "")
    if store not in STORES:
        raise ValueError("Invalid store or product ID.")
    if store == "epic":
        if not re.fullmatch(r"[0-9a-f]{32}", product_id):
            raise ValueError("Invalid Epic Games product ID.")
        if not isinstance(slug, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,199}", slug):
            raise ValueError("Invalid Epic Games product link.")
    elif store == "gog":
        if not re.fullmatch(r"[0-9]{1,20}", product_id):
            raise ValueError("Invalid store or product ID.")
        if not isinstance(slug, str) or not re.fullmatch(r"[a-z0-9_-]{1,200}", slug):
            raise ValueError("Invalid GOG product link.")
    elif not re.fullmatch(r"[0-9]{1,20}", product_id):
        raise ValueError("Invalid store or product ID.")
    if not isinstance(slug, str):
        raise ValueError("Invalid product link.")
    return store, product_id, slug


def list_games(db):
    games = [dict(row) for row in db.execute("SELECT * FROM games ORDER BY id DESC")]
    for game in games:
        game["offers"] = [dict(row) for row in db.execute(
            "SELECT store, product_id, slug FROM offers WHERE game_id = ? ORDER BY store", (game["id"],)
        )]
        for offer in game["offers"]:
            offer["url"] = store_url(offer)
    return games


def cached_price(row):
    price = json.loads(row["price"]) if row["price"] else {"status": "error"}
    if row["checked_at"]:
        price["checked_at"] = row["checked_at"]
    if row["refresh_failed"] and row["price"]:
        price["refresh_error"] = True
    return price


def list_cached_prices(db, country):
    return {f"{row['game_id']}:{row['store']}": cached_price(row) for row in db.execute(
        "SELECT * FROM price_cache WHERE country = ?", (country,)
    )}


def check_price(offer, country):
    attempted_at = datetime.now(timezone.utc).isoformat(timespec="microseconds")
    try:
        price = get_price(offer, country)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        price = {"status": "error"}
    return price, attempted_at


def cache_price(db, game_id, offer, country, price, attempted_at):
    failed = price.get("status") == "error"
    db.execute("""
        INSERT INTO price_cache
            (game_id, store, country, price, checked_at, attempted_at, refresh_failed)
        SELECT game_id, store, ?, ?, ?, ?, ? FROM offers
        WHERE game_id = ? AND store = ? AND product_id = ?
        ON CONFLICT (game_id, store, country) DO UPDATE SET
            price = CASE WHEN excluded.refresh_failed THEN price_cache.price ELSE excluded.price END,
            checked_at = CASE WHEN excluded.refresh_failed THEN price_cache.checked_at ELSE excluded.checked_at END,
            attempted_at = excluded.attempted_at,
            refresh_failed = excluded.refresh_failed
        WHERE excluded.attempted_at >= price_cache.attempted_at
    """, (country, None if failed else json.dumps(price), None if failed else attempted_at,
          attempted_at, int(failed), game_id, offer["store"], offer["product_id"]))
    db.commit()
    row = db.execute(
        "SELECT price_cache.* FROM price_cache JOIN offers USING (game_id, store) "
        "WHERE game_id = ? AND store = ? AND country = ? AND product_id = ?",
        (game_id, offer["store"], country, offer["product_id"]),
    ).fetchone()
    return cached_price(row) if row else price


class Handler(BaseHTTPRequestHandler):
    def send_json(self, status, value):
        body = json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def body_json(self):
        if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
            raise ValueError("Expected JSON.")
        length = int(self.headers.get("Content-Length", "0"))
        max_length = 1024 * 1024 if self.path == "/api/import" else 16384
        if length < 1 or length > max_length:
            raise ValueError("Invalid request size.")
        data = json.loads(self.rfile.read(length))
        if not isinstance(data, dict):
            raise ValueError("Expected a JSON object.")
        return data

    def safe_origin(self):
        host = self.headers.get("Host", "")
        if host not in (f"localhost:{PORT}", f"127.0.0.1:{PORT}"):
            return False
        origin = self.headers.get("Origin")
        return not origin or origin in (f"http://localhost:{PORT}", f"http://127.0.0.1:{PORT}")

    def do_GET(self):
        if not self.safe_origin():
            return self.send_json(403, {"error": "Invalid origin."})
        parsed = urlparse(self.path)
        try:
            with connect() as db:
                if parsed.path == "/api/wishlist":
                    country = get_country(db)
                    return self.send_json(200, {"country": country, "games": list_games(db),
                                                "prices": list_cached_prices(db, country),
                                                "auto_sync": get_auto_sync(db)})
                offer_match = re.fullmatch(r"/api/prices/([0-9]+)/(steam|gog|epic)", parsed.path)
                if offer_match:
                    game_id = int(offer_match.group(1))
                    store = offer_match.group(2)
                    row = db.execute(
                        "SELECT o.store, o.product_id, o.slug, g.title "
                        "FROM offers o JOIN games g ON g.id = o.game_id "
                        "WHERE o.game_id = ? AND o.store = ?",
                        (game_id, store),
                    ).fetchone()
                    if not row:
                        return self.send_json(404, {"error": "Offer not found."})
                    country = get_country(db)
                    offer = dict(row)
                    price, attempted_at = check_price(offer, country)
                    price = cache_price(db, game_id, offer, country, price, attempted_at)
                    return self.send_json(200, {
                        "country": country,
                        "key": f"{game_id}:{store}",
                        "price": price,
                    })
                if parsed.path == "/api/search":
                    params = parse_qs(parsed.query)
                    term = params.get("q", [""])[0].strip()
                    if not 2 <= len(term) <= 100:
                        raise ValueError("Search for 2 to 100 characters.")
                    country = get_country(db)
                    results, errors = [], []
                    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
                        futures = {pool.submit(search_store, store, term, country): store for store in STORES}
                        for future, store in futures.items():
                            try:
                                results.extend(future.result())
                            except (OSError, ValueError, KeyError, TypeError):
                                errors.append(store)
                    return self.send_json(200, {"results": results, "errors": errors})
                if parsed.path == "/api/prices":
                    country = get_country(db)
                    stale_seconds = parsed.query and parse_qs(parsed.query).get("stale", [""])[0]
                    stale_only = None
                    if stale_seconds:
                        try:
                            stale_only = int(stale_seconds)
                            if stale_only < 0:
                                raise ValueError
                        except (TypeError, ValueError):
                            return self.send_json(400, {"error": "Invalid stale interval."})
                    offers = [dict(row) for row in db.execute(
                        "SELECT o.game_id, o.store, o.product_id, o.slug, g.title "
                        "FROM offers o JOIN games g ON g.id = o.game_id"
                    )]
                    if stale_only is not None:
                        cutoff = datetime.now(timezone.utc) - timedelta(seconds=stale_only)
                        stale_offers = []
                        for offer in offers:
                            row = db.execute(
                                "SELECT checked_at FROM price_cache "
                                "WHERE game_id = ? AND store = ? AND country = ?",
                                (offer["game_id"], offer["store"], country),
                            ).fetchone()
                            if not row or not row["checked_at"]:
                                stale_offers.append(offer)
                                continue
                            try:
                                checked_at = datetime.fromisoformat(row["checked_at"])
                                if checked_at.tzinfo is None:
                                    checked_at = checked_at.replace(tzinfo=timezone.utc)
                                if checked_at < cutoff:
                                    stale_offers.append(offer)
                            except (TypeError, ValueError):
                                stale_offers.append(offer)
                        offers = stale_offers
                    prices = {}
                    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
                        futures = {pool.submit(check_price, offer, country): offer for offer in offers}
                        for future, offer in futures.items():
                            key = f"{offer['game_id']}:{offer['store']}"
                            price, attempted_at = future.result()
                            prices[key] = cache_price(db, offer["game_id"], offer, country, price, attempted_at)
                    if stale_only is not None:
                        prices = list_cached_prices(db, country)
                    return self.send_json(200, {"country": country, "prices": prices})
            static = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
                      "/style.css": ("style.css", "text/css")}
            if parsed.path not in static:
                return self.send_json(404, {"error": "Not found."})
            name, content_type = static[parsed.path]
            body = (ROOT / "static" / name).read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", content_type + "; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except ValueError as exc:
            self.send_json(400, {"error": str(exc)})

    def do_POST(self):
        if not self.safe_origin():
            return self.send_json(403, {"error": "Invalid origin."})
        try:
            data = self.body_json()
            with connect() as db:
                if self.path == "/api/import":
                    try:
                        result = import_wishlist(db, data.get("store"), data.get("source"))
                    except ValueError as exc:
                        return self.send_json(400, {"error": str(exc)})
                    except (OSError, KeyError, TypeError, AttributeError):
                        return self.send_json(502, {"error": "Could not import the wishlist. Check your access and try again."})
                    return self.send_json(200, result)
                if self.path == "/api/settings":
                    country = country_code(data.get("country"))
                    db.execute("INSERT OR REPLACE INTO settings VALUES ('country', ?)", (country,))
                    if "auto_sync" in data:
                        if not isinstance(data["auto_sync"], bool):
                            raise ValueError("Automatic price sync must be enabled or disabled.")
                        db.execute("INSERT OR REPLACE INTO settings VALUES ('auto_sync', ?)",
                                   ("true" if data["auto_sync"] else "false",))
                    db.commit()
                    return self.send_json(200, {"country": country, "auto_sync": get_auto_sync(db)})
                if self.path == "/api/games":
                    store, product_id, slug = valid_offer(data)
                    title, image = data.get("title"), data.get("image", "")
                    if not isinstance(title, str) or not 1 <= len(title.strip()) <= 300:
                        raise ValueError("Invalid title.")
                    if not isinstance(image, str) or len(image) > 2000:
                        raise ValueError("Invalid image.")
                    cursor = db.execute("INSERT INTO games (title, image) VALUES (?, ?)", (title.strip(), image))
                    db.execute("INSERT INTO offers VALUES (?, ?, ?, ?)", (cursor.lastrowid, store, product_id, slug))
                    db.commit()
                    return self.send_json(201, {"id": cursor.lastrowid})
                match = re.fullmatch(r"/api/games/([0-9]+)/offers", self.path)
                if match:
                    store, product_id, slug = valid_offer(data)
                    game_id = int(match.group(1))
                    if not db.execute("SELECT 1 FROM games WHERE id = ?", (game_id,)).fetchone():
                        return self.send_json(404, {"error": "Game not found."})
                    db.execute("INSERT INTO offers VALUES (?, ?, ?, ?)", (game_id, store, product_id, slug))
                    db.commit()
                    return self.send_json(201, {"ok": True})
                return self.send_json(404, {"error": "Not found."})
        except (ValueError, json.JSONDecodeError):
            self.send_json(400, {"error": "Invalid request. Check the country or product details."})
        except sqlite3.IntegrityError:
            self.send_json(409, {"error": "This store listing is already linked, or this game already has a listing for that store."})

    def do_DELETE(self):
        if not self.safe_origin():
            return self.send_json(403, {"error": "Invalid origin."})
        match = re.fullmatch(r"/api/games/([0-9]+)(?:/offers/(steam|gog|epic))?", self.path)
        if not match:
            return self.send_json(404, {"error": "Not found."})
        with connect() as db:
            if match.group(2):
                count = db.execute("SELECT COUNT(*) FROM offers WHERE game_id = ?", (int(match.group(1)),)).fetchone()[0]
                if count <= 1:
                    return self.send_json(409, {"error": "A game must have at least one linked listing."})
                db.execute("DELETE FROM offers WHERE game_id = ? AND store = ?", (int(match.group(1)), match.group(2)))
            else:
                db.execute("DELETE FROM games WHERE id = ?", (int(match.group(1)),))
            db.commit()
        self.send_json(200, {"ok": True})


def main():
    init_db()
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"Wishlist running at http://localhost:{PORT}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
