import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import app


class StoreTests(unittest.TestCase):
    @patch("app.fetch_json")
    def test_steam_price_uses_country_and_preserves_discount(self, fetch):
        fetch.return_value = {"10": {"success": True, "data": {"price_overview": {
            "currency": "EUR", "initial": 2000, "final": 500, "discount_percent": 75,
            "initial_formatted": "20,00€", "final_formatted": "5,00€",
        }}}}
        result = app.get_price({"store": "steam", "product_id": "10"}, "DE")
        self.assertEqual(fetch.call_args.args[1]["cc"], "DE")
        self.assertEqual((result["final"], result["currency"], result["discount"]), (500, "EUR", 75))
        self.assertEqual(result["final_formatted"], "5,00€")

    @patch("app.fetch_json")
    def test_steam_missing_price_and_free_are_distinct(self, fetch):
        offer = {"store": "steam", "product_id": "10"}
        fetch.return_value = {"10": {"success": True, "data": {}}}
        self.assertEqual(app.get_price(offer, "US")["status"], "unavailable")
        fetch.return_value = {"10": {"success": True, "data": {"is_free": True}}}
        self.assertEqual(app.get_price(offer, "US")["status"], "free")

    @patch("app.fetch_json")
    def test_gog_uses_store_currency_and_country(self, fetch):
        fetch.return_value = {"_embedded": {"prices": [
            {"currency": {"code": "EUR"}, "basePrice": "999 EUR", "finalPrice": "149 EUR"},
            {"currency": {"code": "USD"}, "basePrice": "999 USD", "finalPrice": "999 USD"},
        ]}}
        result = app.get_price({"store": "gog", "product_id": "123"}, "DE")
        self.assertEqual(fetch.call_args.args[1]["countryCode"], "DE")
        self.assertEqual((result["currency"], result["final"], result["discount"]), ("EUR", 149, 85))


class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.old_db, cls.old_port = app.DB_PATH, app.PORT
        app.DB_PATH = Path(cls.temp.name) / "test.db"
        app.init_db()
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        app.PORT = cls.server.server_port
        cls.base = f"http://127.0.0.1:{app.PORT}"
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.thread.join()
        cls.server.server_close()
        app.DB_PATH, app.PORT = cls.old_db, cls.old_port
        cls.temp.cleanup()

    def setUp(self):
        with app.connect() as db:
            db.execute("DELETE FROM games")
            db.execute("DELETE FROM settings")

    def request(self, path, body=None, method=None, headers=None):
        request = Request(self.base + path, data=json.dumps(body).encode() if body is not None else None,
                          method=method, headers=headers or ({"Content-Type": "application/json"} if body is not None else {}))
        try:
            with urlopen(request) as response:
                return response.status, json.load(response)
        except HTTPError as error:
            with error:
                return error.code, json.load(error)

    def test_add_link_prices_region_and_remove(self):
        steam = {"store": "steam", "product_id": "10", "title": "Game", "image": "", "slug": ""}
        gog = {"store": "gog", "product_id": "20", "title": "Game", "image": "", "slug": "game"}
        self.assertEqual(self.request("/api/settings", {"country": "de"})[1]["country"], "DE")
        status, created = self.request("/api/games", steam)
        self.assertEqual(status, 201)
        game_id = created["id"]
        self.assertEqual(self.request(f"/api/games/{game_id}/offers", gog)[0], 201)
        self.assertEqual(self.request("/api/games", steam)[0], 409)
        wishlist = self.request("/api/wishlist")[1]
        self.assertEqual(wishlist["country"], "DE")
        self.assertEqual(len(wishlist["games"]), 1)
        self.assertEqual(len(wishlist["games"][0]["offers"]), 2)
        with patch("app.get_price", return_value={"status": "unavailable"}) as get_price:
            prices = self.request("/api/prices")[1]
            self.assertEqual(len(prices["prices"]), 2)
            self.assertTrue(all(call.args[1] == "DE" for call in get_price.call_args_list))
        self.assertEqual(self.request(f"/api/games/{game_id}/offers/gog", method="DELETE")[0], 200)
        self.assertEqual(len(self.request("/api/wishlist")[1]["games"][0]["offers"]), 1)
        self.assertEqual(self.request(f"/api/games/{game_id}/offers/steam", method="DELETE")[0], 409)
        self.request(f"/api/games/{game_id}", method="DELETE")
        self.assertEqual(self.request("/api/wishlist")[1]["games"], [])
        with app.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM offers").fetchone()[0], 0)

    def test_invalid_input_and_cross_origin_rejected(self):
        self.assertEqual(self.request("/api/settings", {"country": "USA"})[0], 400)
        self.assertEqual(self.request("/api/games", {"store": "gog", "product_id": "1", "slug": "../evil", "title": "x"})[0], 400)
        self.assertEqual(self.request("/api/settings", {"country": "US"}, headers={
            "Content-Type": "application/json", "Origin": "https://example.com",
        })[0], 403)

    @patch("app.search_store")
    def test_search_retains_results_when_one_store_fails(self, search):
        def result(store, term, country):
            if store == "gog":
                raise OSError("offline")
            return [{"store": store, "title": term}]
        search.side_effect = result
        status, data = self.request("/api/search?q=game")
        self.assertEqual(status, 200)
        self.assertEqual(data["errors"], ["gog"])
        self.assertEqual(data["results"][0]["store"], "steam")


if __name__ == "__main__":
    unittest.main()
