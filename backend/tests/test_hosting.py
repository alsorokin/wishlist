import secrets

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.auth import create_account
from app.main import create_app
from app.migrate import initialize

ORIGIN = "https://checkpoint.example.test"
GAME = {"store": "steam", "product_id": "10", "title": "Example"}


def test_claim_is_explicit_and_all_game_operations_are_private(tmp_path, monkeypatch):
    engine = initialize(tmp_path / "test.db")
    password = secrets.token_urlsafe()
    with TestClient(create_app(engine), base_url="http://localhost:8000") as local:
        game_id = local.post("/api/games", json=GAME).json()["id"]
    with Session(engine) as db:
        create_account(db, "guest", password)
        create_account(db, "owner", password, claim_local=True)
        with pytest.raises(ValueError):
            create_account(db, "again", password, claim_local=True)
    with pytest.raises(ValueError):
        create_app(engine)
    with TestClient(create_app(engine, origin=ORIGIN), base_url=ORIGIN, headers={"Origin": ORIGIN}) as client:
        assert client.get("/api/session").json() == {"hosted": True, "username": None}
        assert client.get("/api/wishlist").status_code == 401
        assert client.post("/api/games", json=GAME).status_code == 401
        assert client.get("/api/session", headers={"Host": "localhost:8000"}).status_code == 403
        login = {"username": "guest", "password": password}
        assert client.post("/api/login", json=login, headers={"Origin": "https://other.test"}).status_code == 403
        assert client.post("/api/login", json=login).status_code == 200
        assert client.get("/api/wishlist").json()["games"] == []
        assert client.delete(f"/api/games/{game_id}").status_code == 404
        assert client.delete(f"/api/games/{game_id}/offers/steam").status_code == 404
        assert client.post(f"/api/games/{game_id}/offers", json=GAME).status_code == 404
        assert client.get(f"/api/prices/{game_id}/steam").status_code == 404
        other = client.post("/api/games", json={**GAME, "title": "My title"}).json()["id"]
        assert other != game_id
        monkeypatch.setattr("app.stores.get_price", lambda offer, country: {"status": "free"})
        client.get("/api/prices")
        client.post("/api/settings", json={"country": "DE"})
        assert client.post("/api/logout", json={}).status_code == 200
        assert client.get("/api/wishlist").status_code == 401
        assert client.post("/api/login", json={**login, "username": "owner"}).status_code == 200
        data = client.get("/api/wishlist").json()
        assert data["country"] == "US"
        assert [game["title"] for game in data["games"]] == ["Example"]
        assert list(data["prices"]) == [f"{game_id}:steam"]


def test_manual_add_links_only_unique_exact_results(tmp_path):
    engine = initialize(tmp_path / "test.db")
    match = {"store": "gog", "title": " Example ", "slug": "example", "product_id": "12"}
    with TestClient(create_app(engine), base_url="http://localhost:8000") as client:
        assert client.post("/api/games", json={**GAME, "candidates": [match]}).status_code == 201
        client.post("/api/games", json={**GAME, "product_id": "20", "candidates": [
            {**match, "product_id": "13"}, {**match, "product_id": "14"}
        ]})
        second, first = client.get("/api/wishlist").json()["games"]
        assert len(first["offers"]) == 2
        assert len(second["offers"]) == 1
