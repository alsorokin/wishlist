#!/usr/bin/env python3
"""A local wishlist with live Steam and GOG prices."""

import concurrent.futures
import json
import os
import re
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent
DB_PATH = Path(os.environ.get("WISHLIST_DB", ROOT / "wishlist.db"))
PORT = int(os.environ.get("PORT", "8000"))
STORES = ("steam", "gog")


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
        """)


def country_code(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z]{2}", value):
        raise ValueError("Enter a two-letter country code, such as US or DE.")
    return value.upper()


def get_country(db):
    row = db.execute("SELECT value FROM settings WHERE key = 'country'").fetchone()
    return row["value"] if row else "US"


def fetch_json(url, params):
    request = Request(url + "?" + urlencode(params), headers={
        "User-Agent": "LocalGameWishlist/1.0",
        "Accept": "application/json",
    })
    with urlopen(request, timeout=8) as response:
        return json.load(response)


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
            "query": term, "countryCode": country, "locale": "en-US",
        })
        return [{
            "store": store, "product_id": str(item["id"]), "title": item["title"],
            "image": item.get("coverHorizontal") or "", "slug": item.get("slug") or "",
        } for item in data.get("products", []) if item.get("productType") == "game"][:12]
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


def store_url(offer):
    if offer["store"] == "steam":
        return f"https://store.steampowered.com/app/{offer['product_id']}/"
    return f"https://www.gog.com/en/game/{offer['slug']}"


def valid_offer(data):
    store = data.get("store")
    product_id = str(data.get("product_id", ""))
    slug = data.get("slug", "")
    if store not in STORES or not re.fullmatch(r"[0-9]{1,20}", product_id):
        raise ValueError("Invalid store or product ID.")
    if not isinstance(slug, str) or (store == "gog" and not re.fullmatch(r"[a-z0-9_-]{1,200}", slug)):
        raise ValueError("Invalid GOG product link.")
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
        if length < 1 or length > 16384:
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
                    return self.send_json(200, {"country": get_country(db), "games": list_games(db)})
                if parsed.path == "/api/search":
                    params = parse_qs(parsed.query)
                    term = params.get("q", [""])[0].strip()
                    if not 2 <= len(term) <= 100:
                        raise ValueError("Search for 2 to 100 characters.")
                    country = get_country(db)
                    results, errors = [], []
                    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                        futures = {pool.submit(search_store, store, term, country): store for store in STORES}
                        for future, store in futures.items():
                            try:
                                results.extend(future.result())
                            except (OSError, ValueError, KeyError, TypeError):
                                errors.append(store)
                    return self.send_json(200, {"results": results, "errors": errors})
                if parsed.path == "/api/prices":
                    country = get_country(db)
                    offers = [dict(row) for row in db.execute("SELECT * FROM offers")]
                    prices = {}
                    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
                        futures = {pool.submit(get_price, offer, country): offer for offer in offers}
                        for future, offer in futures.items():
                            key = f"{offer['game_id']}:{offer['store']}"
                            try:
                                prices[key] = future.result()
                            except (OSError, ValueError, KeyError, TypeError):
                                prices[key] = {"status": "error"}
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
                if self.path == "/api/settings":
                    country = country_code(data.get("country"))
                    db.execute("INSERT OR REPLACE INTO settings VALUES ('country', ?)", (country,))
                    db.commit()
                    return self.send_json(200, {"country": country})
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
        match = re.fullmatch(r"/api/games/([0-9]+)(?:/offers/(steam|gog))?", self.path)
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
