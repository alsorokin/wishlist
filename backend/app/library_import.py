import csv
import json
from io import StringIO
from time import monotonic

from sqlalchemy import insert, select, text

from . import stores
from .models import LibraryClaim, LibraryRecord


def clean_title(value):
    title = " ".join(value.split()) if isinstance(value, str) else ""
    if not title or len(title) > 300 or "\0" in title or not title.isprintable():
        raise ValueError("Each game needs a title of 1 to 300 characters.")
    return title


def product_id(value):
    if type(value) is not int or not 0 < value < 2**32:
        raise ValueError("Invalid product ID in the library export.")
    return str(value)


def legendary_games(raw):
    try:
        rows = csv.reader(StringIO(raw.lstrip("\ufeff")), strict=True)
        if next(rows, None) != ["App name", "App title", "Version", "Is DLC"]:
            raise ValueError
        for app, title, _, dlc in rows:
            if not app.strip() or len(app) > 300 or not app.isprintable() or dlc not in ("True", "False"):
                raise ValueError
            if dlc == "False":
                yield app, clean_title(title)
    except (csv.Error, ValueError):
        raise ValueError("Invalid Epic library. Paste the CSV from legendary list-games --csv.") from None


def parse(store, source, raw):
    if source == "manual":
        if raw.lstrip().startswith(("{", "<!DOCTYPE", "<html", "App name,App title,Version,Is DLC")):
            raise ValueError("Paste game titles only, not a web page or export.")
        for line in raw.splitlines():
            if line.strip():
                title = clean_title(line)
                yield stores.normalized_title(title), title
        return
    if store == "epic":
        yield from legendary_games(raw)
        return

    try:
        data = json.loads(raw)
        if store == "steam":
            response = data["response"]
            games = response["games"]
            if not isinstance(games, list) or type(response["game_count"]) is not int or response["game_count"] != len(games):
                raise ValueError
            for game in games:
                yield product_id(game["appid"]), clean_title(game["name"])
        elif store == "gog" and isinstance(data["owned"], list):
            for item in data["owned"]:
                yield product_id(item), None
        else:
            raise ValueError
    except (KeyError, TypeError, ValueError, RecursionError):
        raise ValueError("Invalid library export. Check the store and paste the full owned-games JSON.") from None


def gog_titles(ids, *, include_dlc):
    titles = {}
    excluded_dlc = set()
    omitted = []
    deadline = monotonic() + 30
    for start in range(0, len(ids), 50):
        if monotonic() >= deadline:
            break
        batch = ids[start:start + 50]
        try:
            products = stores.fetch_json("https://api.gog.com/products", {"ids": ",".join(batch)})
            if not isinstance(products, list):
                break
        except (OSError, ValueError):
            break
        missing = set(batch)
        for item in products:
            try:
                key = product_id(item["id"])
                if key not in batch or key in titles or key in excluded_dlc:
                    continue
                missing.discard(key)
                kind = item.get("game_type", "game")
                if kind == "dlc" and not include_dlc:
                    excluded_dlc.add(key)
                elif kind in ("game", "pack", "dlc"):
                    # A pack's ID identifies the collection, not each individual game.
                    titles[key] = clean_title(item["title"])
            except (KeyError, TypeError, ValueError):
                continue
        omitted.extend(key for key in batch if key in missing)

    # Delisted packs can survive in GamesDB even when the store omits them.
    # Keep individual lookups bounded and inside the same import time budget.
    for key in omitted[:10]:
        if monotonic() >= deadline:
            break
        try:
            release = stores.fetch_json(f"https://gamesdb.gog.com/platforms/gog/external_releases/{key}", {})
            if release["platform_id"] != "gog" or release["external_id"] != key:
                continue
            if release["type"] == "dlc" and not include_dlc:
                excluded_dlc.add(key)
            elif release["type"] in ("game", "pack", "dlc", "spam"):
                # GamesDB also labels GOG collections as "spam".
                names = release["title"]
                titles[key] = clean_title(names.get("*") or names.get("en-US"))
        except (OSError, KeyError, TypeError, AttributeError, ValueError):
            continue
    unresolved = [key for key in ids if key not in titles and key not in excluded_dlc]
    return titles, len(excluded_dlc), unresolved


def import_games(db, profile_id, store, source, raw, *, include_dlc=False):
    items = {}
    count = 0
    for count, (key, title) in enumerate(parse(store, source, raw), 1):
        if count > 10000:
            raise ValueError("Import up to 10,000 games at a time.")
        items.setdefault(key, title)
    if not items:
        raise ValueError("No owned games found. Nothing was changed.")

    existing = select(LibraryClaim.source_identity).filter_by(
        profile_id=profile_id, store=store, source=source)
    unresolved = []
    excluded_dlc = 0
    if store == "gog" and source == "export":
        known = set(db.scalars(existing))
        missing = [key for key in items if key not in known]
        items, excluded_dlc, unresolved = gog_titles(missing, include_dlc=include_dlc)

    # Recheck after network I/O under the writer lock so concurrent pastes are idempotent.
    db.execute(text("BEGIN IMMEDIATE"))
    known = set(db.scalars(existing))
    new = [(key, title) for key, title in items.items() if key not in known]
    if new:
        ids = db.scalars(insert(LibraryRecord).returning(LibraryRecord.id, sort_by_parameter_order=True),
                         [{"profile_id": profile_id, "title": title} for _, title in new])
        db.execute(insert(LibraryClaim), [
            dict(profile_id=profile_id, record_id=record_id, store=store, source=source,
                 source_identity=key, title=title, normalized_title=stores.normalized_title(title),
                 # Legendary app names identify source rows, not Epic catalog offers.
                 product_id=key if source == "export" and store != "epic" else None)
            for record_id, (key, title) in zip(ids, new, strict=True)
        ])
    db.commit()
    result = {"added": len(new), "skipped": count - len(new) - len(unresolved) - excluded_dlc,
              "excluded_dlc": excluded_dlc, "failed": len(unresolved)}
    if unresolved:
        result["unresolved_ids"] = unresolved
    return result
