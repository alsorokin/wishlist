import json
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app import library, wishlist
from app.database import sqlite_engine
from app.main import create_app
from app.migrate import initialize, upgrade
from app.models import Profile


@pytest.fixture
def client(tmp_path):
    engine = initialize(tmp_path / "library.db")
    with TestClient(create_app(engine), base_url="http://localhost:8000") as client:
        yield client


def owned(client, store, titles, source="manual"):
    return client.post("/api/library/import", json={"store": store, "titles": titles, "source": source})


def snapshot(client):
    return client.get("/api/library").json()


def cards(client):
    return client.get("/api/wishlist").json()["games"]


def add(client, title, product_id):
    return client.post("/api/games", json={
        "store": "steam", "title": title, "product_id": product_id,
    }).json()["id"]


def decide(client, record, entry, status="confirmed"):
    return client.post("/api/library/matches", json={
        "record_id": record, "entry_id": entry, "status": status,
    })


STEAM = json.dumps({"response": {"game_count": 1, "games": [{"appid": 10, "name": "Game"}]}})


def test_review_after_add_is_per_pair_and_does_not_add_offers(client):
    assert owned(client, "gog", "Ｇame\n  game \n").json() == {
        "added": 1, "skipped": 1, "excluded_dlc": 0, "failed": 0}
    assert cards(client) == []
    record = snapshot(client)["games"][0]["id"]
    first, second = add(client, "Game", "10"), add(client, "GAME", "11")
    assert {m["entry_id"] for m in snapshot(client)["matches"]} == {first, second}
    assert all(not card["owned_stores"] for card in cards(client))
    assert decide(client, record, first, "dismissed").is_success
    assert owned(client, "gog", "Game").json()["added"] == 0
    assert {m["entry_id"]: m["status"] for m in snapshot(client)["matches"]} == {
        first: "dismissed", second: "pending"}
    assert decide(client, record, second).is_success
    assert decide(client, record, first).status_code == 409
    matched, other = cards(client)
    assert matched["owned_stores"] == ["gog"] and other["owned_stores"] == []
    assert [offer["store"] for offer in matched["offers"]] == ["steam"]
    client.delete(f"/api/library/matches/{record}/{second}")
    assert cards(client)[0]["owned_stores"] == []
    assert decide(client, record, second).is_success
    client.delete(f"/api/games/{second}")
    assert snapshot(client)["matches"][0]["status"] == "dismissed"
    client.delete(f"/api/library/matches/{record}/{first}")
    assert snapshot(client)["matches"][0]["status"] == "pending"
    client.delete(f"/api/games/{first}")
    assert snapshot(client)["games"][0]["id"] == record
    assert snapshot(client)["matches"] == []


def test_identity_merge_and_removal_preserve_independent_sources(client):
    owned(client, "steam", STEAM, "export")
    owned(client, "steam", "Game")
    owned(client, "epic", "Other title")
    epic, manual, export = snapshot(client)["games"]
    entry = add(client, "Different title", "10")
    assert cards(client)[0]["owned_stores"] == ["steam"]
    assert decide(client, epic["id"], entry).is_success
    assert cards(client)[0]["owned_stores"] == ["epic", "steam"]
    for other in [manual, export]:
        assert client.post(f"/api/library/merge/{epic['id']}/{other['id']}", json={}).is_success
    game, = snapshot(client)["games"]
    assert len(game["claims"]) == 3
    assert owned(client, "steam", STEAM, "export").json()["skipped"] == 1
    client.delete(f"/api/library/claims/{export['claims'][0]['id']}")
    assert snapshot(client)["matches"][0]["status"] == "confirmed"
    assert cards(client)[0]["owned_stores"] == ["epic", "steam"]
    assert client.post(f"/api/library/claims/{manual['claims'][0]['id']}/split", json={}).is_success
    assert cards(client)[0]["owned_stores"] == ["epic"]
    client.delete(f"/api/library/claims/{epic['claims'][0]['id']}")
    assert cards(client)[0]["owned_stores"] == []
    assert snapshot(client)["matches"] == []
    assert len(snapshot(client)["games"]) == 1
    assert owned(client, "epic", "Other title").json()["added"] == 1


def test_direct_link_overrides_then_restores_confirmation(client):
    owned(client, "steam", STEAM, "export")
    owned(client, "epic", "Another")
    other, game = snapshot(client)["games"]
    first = add(client, "Other edition", "15")
    assert decide(client, game["id"], first).is_success
    second = client.post("/api/games", json={
        "store": "gog", "title": "Another", "slug": "another", "product_id": "10",
    }).json()["id"]
    assert decide(client, other["id"], second).is_success
    assert client.post(f"/api/library/merge/{game['id']}/{other['id']}", json={}).status_code == 409
    assert client.post(f"/api/games/{second}/offers", json={"store": "steam", "product_id": "10"}).is_success
    assert [c["owned_stores"] for c in cards(client)] == [["epic", "steam"], []]
    client.delete(f"/api/games/{second}/offers/steam")
    assert [c["owned_stores"] for c in cards(client)] == [["epic"], ["steam"]]


def test_private_even_for_same_product(client):
    owned(client, "steam", STEAM, "export")
    record = snapshot(client)["games"][0]
    add(client, "Game", "10")
    with Session(client.app.state.engine) as db:
        db.add(Profile(id=2))
        db.commit()
        entry = wishlist.add_game(db, 2, {
            "store": "steam", "title": "Game", "image": "", "product_id": "10",
        }, [])["id"]
        assert library.snapshot(db, 2) == {"games": [], "matches": []}
        assert wishlist.snapshot(db, 2)[0]["owned_stores"] == []
    assert decide(client, record["id"], entry).status_code == 404


def test_legendary_app_name_is_not_an_epic_offer_id(client):
    app = "a" * 32
    csv = f'App name,App title,Version,Is DLC\n{app},"Game, Deluxe",1,False\nextra,DLC,1,True'
    assert owned(client, "epic", csv, "export").json()["added"] == 1
    assert owned(client, "epic", csv, "export").json()["skipped"] == 1
    client.post("/api/games", json={"store": "epic", "title": "Game, Deluxe", "product_id": app, "slug": "game"})
    assert snapshot(client)["matches"][0]["status"] == "pending"
    assert not cards(client)[0]["owned_stores"]
    assert owned(client, "epic", "Game, Deluxe").json()["added"] == 1
    assert len(snapshot(client)["games"]) == 2


def test_gog_reimport_adds_packs_and_optional_dlc_without_duplicates(client, monkeypatch):
    def fetch(url, params):
        ids = [int(key) for key in params["ids"].split(",")]
        assert len(ids) <= 50
        return [{"id": key, "title": f"Product {key}",
                 "game_type": "game" if key <= 65 else "dlc" if key <= 86 else "pack"}
                for key in ids]

    monkeypatch.setattr("app.stores.fetch_json", fetch)
    games = json.dumps({"owned": list(range(1, 66))})
    assert owned(client, "gog", games, "export").json()["added"] == 65
    full = json.dumps({"owned": list(range(1, 100))})
    assert owned(client, "gog", full, "export").json() == {
        "added": 13, "skipped": 65, "excluded_dlc": 21, "failed": 0}
    assert client.post("/api/library/import", json={
        "store": "gog", "source": "export", "titles": full, "include_dlc": True,
    }).json() == {"added": 21, "skipped": 78, "excluded_dlc": 0, "failed": 0}
    assert owned(client, "gog", full, "export").json()["skipped"] == 99
    assert len(snapshot(client)["games"]) == 99


def test_gog_missing_products_use_exact_release_ids_and_respect_dlc_setting(client, monkeypatch):
    def fetch(url, params):
        if url == "https://api.gog.com/products":
            return []
        key = url.rsplit("/", 1)[1]
        return {"platform_id": "gog", "external_id": key, "type": "dlc" if key == "2" else "spam",
                "title": {"*": "Delisted collection"}}

    monkeypatch.setattr("app.stores.fetch_json", fetch)
    assert owned(client, "gog", '{"owned":[1,2]}', "export").json() == {
        "added": 1, "skipped": 0, "excluded_dlc": 1, "failed": 0}
    game, = snapshot(client)["games"]
    assert game["title"] == "Delisted collection"
    assert game["claims"][0]["product_id"] == "1"


def test_export_failures_never_remove_games(client, monkeypatch):
    def fetch(url, params):
        if url == "https://gamesdb.gog.com/platforms/gog/external_releases/13":
            return {"platform_id": "gog", "external_id": "99", "type": "game", "title": {"*": "Wrong"}}
        assert params == {"ids": "12,13"}
        return [{"id": 12, "title": "Game"}, {"id": 99, "title": "Unexpected"}]

    monkeypatch.setattr("app.stores.fetch_json", fetch)
    assert owned(client, "gog", '{"owned":[12,13]}', "export").json() == {
        "added": 1, "skipped": 0, "excluded_dlc": 0, "failed": 1, "unresolved_ids": ["13"]}
    before = snapshot(client)
    assert before["games"][0]["claims"][0]["product_id"] == "12"
    for raw in ['{"owned":[]}', '{"owned":[true]}', '{"wishlist":{}}', 'invalid']:
        assert owned(client, "gog", raw, "export").status_code == 400
    assert owned(client, "steam", STEAM.replace('"game_count": 1', '"game_count": 2'), "export").status_code == 400
    assert owned(client, "epic", STEAM, "export").status_code == 400
    assert owned(client, "epic", "valid\n" + "x" * 301).status_code == 400
    assert snapshot(client) == before


def test_upgrade_draft_library(tmp_path):
    engine = sqlite_engine(tmp_path / "draft.db")
    config = Config(Path(__file__).parents[1] / "alembic.ini")
    with engine.begin() as db:
        config.attributes["connection"] = db
        command.upgrade(config, "0002")
        db.exec_driver_sql("INSERT INTO wishlist_entries (id, profile_id, title, image) VALUES (1,1,'Game','')")
        db.exec_driver_sql("INSERT INTO library_records (id, profile_id, title) VALUES (1,1,'Game'),(2,1,'Old')")
        db.exec_driver_sql("""INSERT INTO library_claims
            (profile_id, record_id, store, source, source_identity, title, normalized_title, active)
            VALUES (1,1,'gog','manual','manual','Game','game',1),(1,2,'gog','manual','manual','Old','old',0)""")
        db.exec_driver_sql("INSERT INTO library_matches VALUES (1,1,1,'confirmed')")
    upgrade(engine)
    with Session(engine) as db:
        assert len(library.snapshot(db, 1)["games"]) == 1
        assert library.owned_stores(db, 1) == {1: ["gog"]}
    engine.dispose()
