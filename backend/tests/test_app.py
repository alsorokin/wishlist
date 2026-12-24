import io
import concurrent.futures
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import call, patch
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app import stores as app
from app import prices
from app.main import create_app
from app.migrate import initialize, upgrade


class StoreTests(unittest.TestCase):
    def test_store_request_limits_are_shared_and_independent(self):
        release = threading.Event()
        ready = threading.Event()
        lock = threading.Lock()
        active = {"steam": 0, "gog": 0, "epic": 0}
        peak = active.copy()

        def open_request(request, timeout):
            host = request.host
            store = ("steam" if host in ("store.steampowered.com", "api.steampowered.com", "steamcommunity.com")
                     else "gog" if host == "api.gog.com" else "epic")
            with lock:
                active[store] += 1
                peak[store] = max(peak[store], active[store])
                if active["steam"] == 3 and active["gog"] == 1 and active["epic"] == 1:
                    ready.set()
            try:
                if not release.wait(5):
                    raise TimeoutError("Test request timed out")
                body = (b"<profile><steamID64>76561198000000000</steamID64></profile>"
                        if host == "steamcommunity.com" else b"{}")
                return io.BytesIO(body)
            finally:
                with lock:
                    active[store] -= 1

        with patch("app.stores.urlopen", side_effect=open_request), patch("app.stores.build_opener") as opener:
            opener.return_value.open.side_effect = open_request
            with concurrent.futures.ThreadPoolExecutor(max_workers=7) as pool:
                futures = [
                    pool.submit(app.fetch_json, "https://store.steampowered.com/api/appdetails", {}),
                    pool.submit(app.fetch_json, "https://api.steampowered.com/wishlist", {}),
                    pool.submit(app.steam_profile_id, "https://steamcommunity.com/id/example"),
                    pool.submit(app.fetch_json, "https://store.steampowered.com/api/storesearch", {}),
                    pool.submit(app.fetch_json, "https://api.gog.com/products", {}),
                    pool.submit(app.fetch_graphql, "query { test }", {}),
                ]
                try:
                    self.assertTrue(ready.wait(3), "Requests to separate stores did not run independently")
                    with lock:
                        self.assertEqual(active, {"steam": 3, "gog": 1, "epic": 1})
                finally:
                    release.set()
                for future in futures:
                    future.result(timeout=5)
        self.assertEqual(peak, {"steam": 3, "gog": 1, "epic": 1})

    @patch("app.stores.fetch_graphql")
    def test_epic_search_and_validation(self, graphql):
        graphql.return_value = {"data": {"Catalog": {"searchStore": {"elements": [{
            "id": "9064fdd49de04718abe631788ad5a759",
            "title": "The Witcher 3",
            "keyImages": [{"type": "OfferImageTall", "url": "https://cdn.example.com/cover.jpg"}],
            "productSlug": "the-witcher-3",
        }]}}}}
        result = app.search_store("epic", "witcher", "US")
        self.assertEqual(result, [{"store": "epic", "product_id": "9064fdd49de04718abe631788ad5a759",
                                   "title": "The Witcher 3", "image": "https://cdn.example.com/cover.jpg",
                                   "slug": "the-witcher-3"}])
        self.assertEqual(graphql.call_args.args[1]["country"], "US")
        self.assertEqual(app.valid_offer(result[0])[0], "epic")

    @patch("app.stores.fetch_graphql")
    def test_epic_price_handles_currency_and_free_games(self, graphql):
        graphql.return_value = {"data": {"Catalog": {"searchStore": {"elements": [{
            "id": "9064fdd49de04718abe631788ad5a759",
            "price": {"totalPrice": {
                "discountPrice": 1999, "originalPrice": 4999,
                "currencyCode": "USD", "currencyInfo": {"decimals": 2},
            }},
        }]}}}}
        offer = {"store": "epic", "product_id": "9064fdd49de04718abe631788ad5a759",
                 "slug": "witcher", "title": "The Witcher 3"}
        result = app.get_price(offer, "US")
        self.assertEqual((result["currency"], result["initial"], result["final"], result["discount"]),
                         ("USD", 4999, 1999, 60))
        self.assertEqual(graphql.call_args.args[1]["keywords"], "The Witcher 3")
        graphql.return_value["data"]["Catalog"]["searchStore"]["elements"][0]["price"]["totalPrice"]["discountPrice"] = 0
        graphql.return_value["data"]["Catalog"]["searchStore"]["elements"][0]["price"]["totalPrice"]["originalPrice"] = 4999
        self.assertEqual(app.get_price(offer, "US")["status"], "free")

    @patch("app.stores.fetch_graphql")
    def test_epic_zero_price_before_and_after_offer_starts(self, graphql):
        offer = {"store": "epic", "product_id": "7463adc01f5743f68f19f694f1c00d2f", "title": "Nivalis Nights"}
        price = {"discountPrice": 0, "originalPrice": 0, "currencyCode": "USD"}
        item = {"id": offer["product_id"], "effectiveDate": "2099-01-01T00:00:00.000Z",
                "price": {"totalPrice": price}}
        graphql.return_value = {"data": {"Catalog": {"searchStore": {"elements": [item]}}}}
        self.assertEqual(app.get_price(offer, "US"), {"status": "unavailable"})
        self.assertIn("effectiveDate", graphql.call_args.args[0])
        item["effectiveDate"] = "2020-01-01T00:00:00.000Z"
        self.assertEqual(app.get_price(offer, "US"), {"status": "free"})

    @patch("app.stores.search_store")
    @patch("app.stores.fetch_json")
    def test_gog_import_uses_matching_catalog_cover_and_falls_back_to_logo(self, fetch, search):
        fetch.return_value = {"title": "Game", "slug": "game", "images": {
            "background": "//images-4.gog-statics.com/background.jpg",
            "logo2x": "//images-4.gog-statics.com/logo.jpg",
        }}
        search.return_value = [
            {"product_id": "other", "image": "https://images.gog-statics.com/wrong.png"},
            {"product_id": "123", "image": "https://images.gog-statics.com/cover.png"},
        ]
        result = app.import_product("gog", "123", "US")
        self.assertEqual(result["image"], "https://images.gog-statics.com/cover.png")
        self.assertEqual(result["old_image"], "https://images-4.gog-statics.com/background.jpg")
        search.side_effect = OSError("offline")
        self.assertEqual(app.import_product("gog", "123", "US")["image"],
                         "https://images-4.gog-statics.com/logo.jpg")

    @patch("app.stores.fetch_json")
    def test_gog_search_removes_colons_but_preserves_apostrophes(self, fetch):
        fetch.return_value = {"products": []}
        app.search_store("gog", "Wizard's Game: The Return", "US")
        self.assertEqual(fetch.call_args.args[1]["query"], "Wizard's Game  The Return")

    @patch("app.stores.build_opener")
    @patch("app.stores.fetch_json")
    def test_steam_custom_profile_resolves_to_wishlist_id(self, fetch, opener):
        opener.return_value.open.return_value = io.BytesIO(
            b"<profile><steamID64>76561198000000000</steamID64></profile>"
        )
        fetch.return_value = {"response": {"items": [{"appid": 42}]}}
        self.assertEqual(app.steam_wishlist("https://steamcommunity.com/id/example/?tracking=1"), (["42"], False))
        request = opener.return_value.open.call_args.args[0]
        self.assertEqual(request.full_url, "https://steamcommunity.com/id/example/?xml=1")
        self.assertEqual(fetch.call_args.args[1]["steamid"], "76561198000000000")

    @patch("app.stores.build_opener")
    def test_steam_custom_profile_rejects_bad_or_missing_identity(self, opener):
        for xml in (b"<response><error>Not found</error></response>", b"not xml",
                    b"<profile><steamID64>123</steamID64></profile>",
                    b'<!DOCTYPE profile><profile><steamID64>76561198000000000</steamID64></profile>'):
            opener.return_value.open.return_value = io.BytesIO(xml)
            with self.subTest(xml=xml), self.assertRaises(ValueError):
                app.steam_profile_id("https://steamcommunity.com/id/example/")
        for source in ("https://steamcommunity.com.evil.example/id/name/",
                       "https://evil.example@steamcommunity.com/id/name/",
                       "https://steamcommunity.com/id/../"):
            with self.subTest(source=source), self.assertRaises(ValueError):
                app.steam_profile_id(source)

    @patch("app.stores.fetch_json")
    def test_steam_wishlist_validates_id_and_empty_is_ambiguous(self, fetch):
        fetch.return_value = {"response": {"items": [{"appid": 10}, {"appid": 20}]}}
        ids, ambiguous = app.steam_wishlist("https://steamcommunity.com/profiles/76561198000000000/")
        self.assertEqual(ids, ["10", "20"])
        self.assertFalse(ambiguous)
        self.assertEqual(fetch.call_args.args[1]["steamid"], "76561198000000000")
        fetch.return_value = {"response": {}}
        self.assertEqual(app.steam_wishlist("76561198000000000"), ([], True))
        with self.assertRaises(ValueError):
            app.steam_wishlist("https://example.com/profiles/76561198000000000")

    def test_gog_wishlist_parses_pasted_json(self):
        source = '{"wishlist":{"10":true,"20":true},"checksum":"example"}'
        self.assertEqual(app.gog_wishlist(source), (["10", "20"], False))
        for empty in ('{"wishlist":{}}', '{"wishlist":[]}'):
            self.assertEqual(app.gog_wishlist(empty), ([], False))
        for invalid in ("not json", "[]", '{"error":"Not logged in"}', '{"wishlist":[10]}'):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                app.gog_wishlist(invalid)

    @patch("app.stores.fetch_json")
    def test_steam_price_uses_country_and_preserves_discount(self, fetch):
        fetch.return_value = {"10": {"success": True, "data": {"price_overview": {
            "currency": "EUR", "initial": 2000, "final": 500, "discount_percent": 75,
            "initial_formatted": "20,00€", "final_formatted": "5,00€",
        }}}}
        result = app.get_price({"store": "steam", "product_id": "10"}, "DE")
        self.assertEqual(fetch.call_args.args[1]["cc"], "DE")
        self.assertEqual((result["final"], result["currency"], result["discount"]), (500, "EUR", 75))
        self.assertEqual(result["final_formatted"], "5,00€")

    @patch("app.stores.fetch_json")
    def test_steam_missing_price_and_free_are_distinct(self, fetch):
        offer = {"store": "steam", "product_id": "10"}
        fetch.return_value = {"10": {"success": True, "data": {}}}
        self.assertEqual(app.get_price(offer, "US")["status"], "unavailable")
        fetch.return_value = {"10": {"success": True, "data": {"is_free": True}}}
        self.assertEqual(app.get_price(offer, "US")["status"], "free")

    @patch("app.stores.fetch_json")
    def test_gog_uses_store_currency_and_country(self, fetch):
        fetch.return_value = {"_embedded": {"prices": [
            {"currency": {"code": "EUR"}, "basePrice": "999 EUR", "finalPrice": "149 EUR"},
            {"currency": {"code": "USD"}, "basePrice": "999 USD", "finalPrice": "999 USD"},
        ]}}
        result = app.get_price({"store": "gog", "product_id": "123"}, "DE")
        self.assertEqual(fetch.call_args.args[1]["countryCode"], "DE")
        self.assertEqual((result["currency"], result["final"], result["discount"]), ("EUR", 149, 85))


class ApiTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.engine = initialize(Path(temp) / "test.db")
        self.client = self.enterContext(TestClient(create_app(self.engine), base_url="http://localhost:8000"))
        search_patch = patch("app.stores.search_store", return_value=[])
        self.search_store = search_patch.start()
        self.addCleanup(search_patch.stop)

    def request(self, path, body=None, method=None, headers=None):
        response = self.client.request(method or ("POST" if body is not None else "GET"), path,
                                       json=body, headers=headers)
        return response.status_code, response.json()

    def test_automatic_price_sync_setting(self):
        status, wishlist = self.request("/api/wishlist")
        self.assertEqual(status, 200)
        self.assertFalse(wishlist["auto_sync"])

        status, settings = self.request("/api/settings", {"country": "US", "auto_sync": True})
        self.assertEqual(status, 200)
        self.assertTrue(settings["auto_sync"])
        self.assertTrue(self.request("/api/wishlist")[1]["auto_sync"])

        status, settings = self.request("/api/settings", {"country": "US", "auto_sync": False})
        self.assertEqual(status, 200)
        self.assertFalse(settings["auto_sync"])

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
        with patch("app.stores.get_price", return_value={"status": "unavailable"}) as get_price:
            prices = self.request("/api/prices")[1]
            self.assertEqual(len(prices["prices"]), 2)
            self.assertTrue(all(call.args[1] == "DE" for call in get_price.call_args_list))
        self.assertEqual(self.request(f"/api/games/{game_id}/offers/gog", method="DELETE")[0], 200)
        self.assertEqual(len(self.request("/api/wishlist")[1]["games"][0]["offers"]), 1)
        self.assertEqual(self.request(f"/api/games/{game_id}/offers/steam", method="DELETE")[0], 409)
        self.request(f"/api/games/{game_id}", method="DELETE")
        self.assertEqual(self.request("/api/wishlist")[1]["games"], [])
        with self.engine.connect() as db:
            self.assertEqual(db.exec_driver_sql("SELECT COUNT(*) FROM wishlist_listings").scalar(), 0)

    def test_invalid_input_and_cross_origin_rejected(self):
        self.assertEqual(self.request("/api/settings", {"country": "USA"})[0], 400)
        self.assertEqual(self.request("/api/games", {"store": "gog", "product_id": "1", "slug": "../evil", "title": "x"})[0], 400)
        self.assertEqual(self.request("/api/settings", {"country": "US"}, headers={
            "Content-Type": "application/json", "Origin": "https://example.com",
        })[0], 403)

    @patch("app.stores.get_price")
    def test_single_price_refresh_only_fetches_requested_offer(self, get_price):
        steam = {"store": "steam", "product_id": "10", "title": "Game", "image": "", "slug": ""}
        gog = {"store": "gog", "product_id": "20", "title": "Game", "image": "", "slug": "game"}
        game_id = self.request("/api/games", steam)[1]["id"]
        self.request(f"/api/games/{game_id}/offers", gog)
        get_price.return_value = {"status": "priced", "final": 500, "initial": 500, "currency": "USD", "discount": 0}
        status, result = self.request(f"/api/prices/{game_id}/gog")
        self.assertEqual((status, result["key"], result["price"]["final"]), (200, f"{game_id}:gog", 500))
        get_price.assert_called_once_with(
            {"store": "gog", "product_id": "20", "slug": "game", "title": "Game"}, "US"
        )
        self.assertEqual(self.request(f"/api/prices/{game_id}/epic")[0], 404)
        get_price.side_effect = OSError("offline")
        self.assertEqual(self.request(f"/api/prices/{game_id}/steam")[1]["price"], {"status": "error"})

    @patch("app.stores.get_price")
    def test_price_cache_persists_per_region_and_preserves_failed_refresh(self, get_price):
        game_id = self.request("/api/games", {
            "store": "steam", "product_id": "10", "title": "Game", "image": "", "slug": "",
        })[1]["id"]
        key = f"{game_id}:steam"
        get_price.return_value = {"status": "priced", "currency": "USD", "initial": 1000, "final": 500, "discount": 50}
        us_price = self.request(f"/api/prices/{game_id}/steam")[1]["price"]
        self.assertIn("checked_at", us_price)
        upgrade(self.engine)
        get_price.reset_mock()
        self.assertEqual(self.request("/api/wishlist")[1]["prices"][key], us_price)
        get_price.assert_not_called()

        get_price.side_effect = OSError("offline")
        failed = self.request(f"/api/prices/{game_id}/steam")[1]["price"]
        self.assertEqual(failed, {**us_price, "refresh_error": True})
        self.assertEqual(self.request("/api/wishlist")[1]["prices"][key], failed)

        self.request("/api/settings", {"country": "DE"})
        self.assertEqual(self.request("/api/wishlist")[1]["prices"], {})
        get_price.side_effect = None
        get_price.return_value = {"status": "free"}
        de_price = self.request("/api/prices")[1]["prices"][key]
        self.assertEqual(de_price["status"], "free")
        self.request("/api/settings", {"country": "US"})
        self.assertEqual(self.request("/api/wishlist")[1]["prices"][key], failed)
        get_price.return_value = {"status": "unavailable"}
        refreshed = self.request("/api/prices")[1]["prices"][key]
        self.assertEqual(refreshed["status"], "unavailable")
        self.assertNotIn("refresh_error", refreshed)
        self.request(f"/api/games/{game_id}", method="DELETE")
        self.assertEqual(self.request("/api/wishlist")[1]["prices"], {})

    @patch("app.stores.get_price")
    def test_stale_bulk_refresh_only_checks_old_or_missing_prices(self, get_price):
        game_id = self.request("/api/games", {
            "store": "steam", "product_id": "10", "title": "Game", "image": "", "slug": "",
        })[1]["id"]
        self.request(f"/api/games/{game_id}/offers", {
            "store": "gog", "product_id": "20", "title": "Game", "image": "", "slug": "game",
        })
        now = datetime.now(timezone.utc)
        with Session(self.engine) as db:
            prices.cache_price(db, 1, game_id, {"store": "steam", "product_id": "10"}, "US",
                            {"status": "free"}, now - timedelta(hours=7))
            prices.cache_price(db, 1, game_id, {"store": "gog", "product_id": "20"}, "US",
                            {"status": "priced", "currency": "USD", "initial": 100, "final": 100, "discount": 0},
                            now)
            db.commit()
        get_price.return_value = {"status": "free"}
        result = self.request("/api/prices?stale=21600")[1]["prices"]
        self.assertEqual(get_price.call_count, 1)
        self.assertEqual(result[f"{game_id}:steam"]["status"], "free")
        self.assertEqual(result[f"{game_id}:gog"]["status"], "priced")

    def test_price_cache_rejects_out_of_order_or_replaced_offers(self):
        game_id = self.request("/api/games", {
            "store": "steam", "product_id": "10", "title": "Game", "image": "", "slug": "",
        })[1]["id"]
        offer = {"store": "steam", "product_id": "10"}
        with Session(self.engine) as db:
            now = datetime.now(timezone.utc)
            new = prices.cache_price(db, 1, game_id, offer, "US", {"status": "free"}, now)
            old = prices.cache_price(db, 1, game_id, offer, "US", {"status": "unavailable"}, now - timedelta(days=1))
            self.assertEqual(old, new)
            wrong = prices.cache_price(db, 1, game_id, {"store": "steam", "product_id": "11"}, "US",
                                    {"status": "unavailable"}, now + timedelta(days=1))
            self.assertEqual(wrong, {"status": "unavailable"})
            self.assertEqual(prices.list_cached_prices(db, 1, "US")[f"{game_id}:steam"], new)

    @patch("app.stores.get_price")
    def test_bulk_refresh_preserves_failed_prices_and_updates_other_stores(self, get_price):
        game_id = self.request("/api/games", {
            "store": "steam", "product_id": "10", "title": "Game", "image": "", "slug": "",
        })[1]["id"]
        self.request(f"/api/games/{game_id}/offers", {
            "store": "gog", "product_id": "20", "title": "Game", "image": "", "slug": "game",
        })
        get_price.return_value = {"status": "free"}
        self.request(f"/api/prices/{game_id}/steam")
        def result(offer, country):
            if offer["store"] == "steam":
                raise OSError("offline")
            return {"status": "unavailable"}
        get_price.side_effect = result
        prices = self.request("/api/prices")[1]["prices"]
        self.assertEqual(prices[f"{game_id}:steam"]["status"], "free")
        self.assertTrue(prices[f"{game_id}:steam"]["refresh_error"])
        self.assertEqual(prices[f"{game_id}:gog"]["status"], "unavailable")
        self.assertEqual(self.request("/api/wishlist")[1]["prices"], prices)

    @patch("app.stores.import_product")
    @patch("app.stores.steam_wishlist")
    def test_import_adds_links_skips_duplicates_and_reports_failures(self, source, product):
        existing = {"store": "gog", "product_id": "20", "title": "The Game", "image": "", "slug": "the_game"}
        self.assertEqual(self.request("/api/games", existing)[0], 201)
        other = {"store": "steam", "product_id": "40", "title": "Existing", "image": "", "slug": ""}
        self.assertEqual(self.request("/api/games", other)[0], 201)
        source.return_value = (["10", "30", "40", "50", "30"], False)
        def metadata(store, product_id, country):
            if product_id == "50":
                raise OSError("offline")
            return {"store": store, "product_id": product_id,
                    "title": {"10": "the  game", "30": "New"}[product_id], "image": "", "slug": ""}
        product.side_effect = metadata
        with patch.dict(app.WISHLIST_SOURCES, {"steam": source}):
            status, result = self.request("/api/import", {"store": "steam", "source": "76561198000000000"})
            self.assertEqual(status, 200)
            self.assertEqual(result, {"added": 1, "linked": 1, "skipped": 1, "failed": 1,
                                      "store_linked": 0, "match_failed": 0, "covers_updated": 0,
                                      "cover_failed": 0, "ambiguous_empty": False})
            games = self.request("/api/wishlist")[1]["games"]
            self.assertEqual(len(games), 3)
            self.assertEqual(len(next(game for game in games if game["title"] == "The Game")["offers"]), 2)
            status, result = self.request("/api/import", {"store": "steam", "source": "76561198000000000"})
            self.assertEqual((result["added"], result["linked"], result["skipped"], result["failed"]), (0, 0, 3, 1))

    @patch("app.stores.import_product")
    def test_import_ambiguous_title_stays_separate(self, product):
        for store, product_id, slug in [("gog", "1", "same"), ("steam", "2", "")]:
            self.request("/api/games", {"store": store, "product_id": product_id,
                                        "title": "Same", "image": "", "slug": slug})
        product.return_value = {"store": "steam", "product_id": "3", "title": "same", "image": "", "slug": ""}
        with patch.dict(app.WISHLIST_SOURCES, {"steam": lambda source: (["3"], False)}):
            status, result = self.request("/api/import", {"store": "steam", "source": "id"})
        self.assertEqual((status, result["added"], result["linked"]), (200, 1, 0))
        self.assertEqual(len(self.request("/api/wishlist")[1]["games"]), 3)

    @patch("app.stores.import_product")
    def test_import_finds_matches_and_reimport_repairs_missing_listings(self, product):
        source = lambda value: (["10"], False)
        product.return_value = {"store": "steam", "product_id": "10",
                                "title": "Wizardry: Proving Grounds", "image": "", "slug": ""}
        match = {"store": "gog", "product_id": "20", "title": "Wizardry: Proving Grounds",
                 "image": "", "slug": "wizardry"}
        self.search_store.side_effect = OSError("offline")
        with patch.dict(app.WISHLIST_SOURCES, {"steam": source}):
            status, first = self.request("/api/import", {"store": "steam", "source": "id"})
            self.assertEqual((status, first["added"], first["match_failed"]), (200, 1, 2))
            self.search_store.side_effect = None
            self.search_store.return_value = [match]
            _, second = self.request("/api/import", {"store": "steam", "source": "id"})
            self.assertEqual((second["skipped"], second["store_linked"]), (1, 1))
            self.assertEqual(len(self.request("/api/wishlist")[1]["games"][0]["offers"]), 2)
            self.search_store.reset_mock()
            _, third = self.request("/api/import", {"store": "steam", "source": "id"})
            self.assertEqual(third["store_linked"], 0)
            self.search_store.assert_called_once_with("epic", "Wizardry: Proving Grounds", "US")

    @patch("app.stores.import_product")
    def test_import_links_only_unique_unclaimed_exact_matches(self, product):
        product.side_effect = lambda store, product_id, country: {
            "store": store, "product_id": product_id, "title": "Same", "image": "", "slug": ""}
        match = {"store": "gog", "product_id": "20", "title": "Same", "image": "", "slug": "same"}
        self.search_store.return_value = [match]
        with patch.dict(app.WISHLIST_SOURCES, {"steam": lambda source: (["1", "2"], False)}):
            _, result = self.request("/api/import", {"store": "steam", "source": "id"})
        self.assertEqual((result["added"], result["store_linked"]), (2, 0))
        self.assertTrue(all(len(game["offers"]) == 1 for game in self.request("/api/wishlist")[1]["games"]))

    @patch("app.stores.import_product")
    def test_import_from_gog_searches_steam_without_linking_ambiguous_results(self, product):
        product.return_value = {"store": "gog", "product_id": "20", "title": "Game",
                                "image": "", "slug": "game"}
        self.search_store.return_value = [
            {"store": "steam", "product_id": "1", "title": "Game", "image": "", "slug": ""},
            {"store": "steam", "product_id": "2", "title": "GAME", "image": "", "slug": ""},
        ]
        with patch.dict(app.WISHLIST_SOURCES, {"gog": lambda source: (["20"], False)}):
            _, result = self.request("/api/import", {"store": "gog", "source": "id"})
        self.assertEqual(result["store_linked"], 0)
        self.assertEqual(self.search_store.call_args_list, [
            call("steam", "Game", "US"),
            call("epic", "Game", "US"),
        ])

    @patch("app.stores.import_product")
    def test_import_does_not_steal_an_existing_store_listing(self, product):
        self.request("/api/games", {"store": "gog", "product_id": "20", "title": "Different title",
                                    "image": "", "slug": "game"})
        product.return_value = {"store": "steam", "product_id": "1", "title": "Game", "image": "", "slug": ""}
        self.search_store.return_value = [{"store": "gog", "product_id": "20", "title": "Game",
                                           "image": "", "slug": "game"}]
        with patch.dict(app.WISHLIST_SOURCES, {"steam": lambda source: (["1"], False)}):
            _, result = self.request("/api/import", {"store": "steam", "source": "id"})
        self.assertEqual((result["added"], result["store_linked"]), (1, 0))
        self.assertEqual(len(self.request("/api/wishlist")[1]["games"]), 2)

    def test_import_rejects_bad_requests_and_reports_store_errors(self):
        self.assertEqual(self.request("/api/import", {"store": "other", "source": "x"})[0], 400)
        self.assertEqual(self.request("/api/import", {"store": [], "source": "x"})[0], 400)
        with patch.dict(app.WISHLIST_SOURCES, {"steam": lambda source: (_ for _ in ()).throw(OSError("offline"))}):
            self.assertEqual(self.request("/api/import", {"store": "steam", "source": "id"})[0], 502)

    @patch("app.stores.fetch_json")
    def test_import_gog_wishlist_with_product_metadata(self, fetch):
        fetch.return_value = {"id": 123, "title": "GOG Game", "slug": "gog_game",
                              "images": {"background": "//images.gog.com/background.jpg",
                                         "logo2x": "//images.gog.com/cover.jpg"}}
        status, result = self.request("/api/import", {
            "store": "gog", "source": '{"wishlist":{"123":true},"checksum":"example"}',
        })
        self.assertEqual((status, result["added"], result["failed"]), (200, 1, 0))
        game = self.request("/api/wishlist")[1]["games"][0]
        self.assertEqual(game["image"], "https://images.gog.com/cover.jpg")
        self.assertEqual(game["offers"][0]["url"], "https://www.gog.com/en/game/gog_game")

    @patch("app.stores.import_product")
    def test_reimport_replaces_only_the_old_gog_background(self, product):
        for product_id, image in [("1", "https://images-4.gog-statics.com/background.jpg"),
                                  ("2", "https://images-4.gog-statics.com/custom.jpg")]:
            self.request("/api/games", {"store": "gog", "product_id": product_id, "title": "Game " + product_id,
                                        "image": image, "slug": "game" + product_id})
        product.side_effect = lambda store, product_id, country: {
            "store": store, "product_id": product_id, "title": "Game " + product_id, "slug": "game" + product_id,
            "old_image": "https://images-4.gog-statics.com/background.jpg",
            "image": "https://images.gog-statics.com/cover" + product_id + ".png",
        }
        source = '{"wishlist":{"1":true,"2":true}}'
        _, result = self.request("/api/import", {"store": "gog", "source": source})
        self.assertEqual((result["skipped"], result["covers_updated"], result["cover_failed"]), (2, 1, 0))
        games = {game["title"]: game for game in self.request("/api/wishlist")[1]["games"]}
        self.assertEqual(games["Game 1"]["image"], "https://images.gog-statics.com/cover1.png")
        self.assertEqual(games["Game 2"]["image"], "https://images-4.gog-statics.com/custom.jpg")

    def test_import_gog_reports_invalid_json_and_accepts_long_wishlist_data(self):
        status, result = self.request("/api/import", {"store": "gog", "source": '{"error":"not logged in"}'})
        self.assertEqual(status, 400)
        self.assertIn("signed in", result["error"])
        status, result = self.request("/api/import", {"store": "gog", "source": '{"wishlist":{}}' + " " * 20000})
        self.assertEqual((status, result["added"], result["failed"]), (200, 0, 0))
        self.assertEqual(self.request("/api/import", {"store": "gog", "source": " " * (512 * 1024 + 1)})[0], 400)

    def test_search_ranks_exact_titles_before_other_stores_fuzzy_matches(self):
        titles = {"steam": ["Nivalis Nights"], "gog": ["Tavern Legends", "Hotel Magnate"],
                  "epic": ["Nivalis Nights"]}
        self.search_store.side_effect = lambda store, term, country: [
            {"store": store, "title": title, "product_id": str(i)} for i, title in enumerate(titles[store])
        ]
        status, data = self.request("/api/search?q=nivalis%20%20nights")
        self.assertEqual(status, 200)
        self.assertEqual([(item["store"], item["title"]) for item in data["results"]], [
            ("steam", "Nivalis Nights"), ("epic", "Nivalis Nights"),
            ("gog", "Tavern Legends"), ("gog", "Hotel Magnate"),
        ])

    @patch("app.stores.search_store")
    def test_search_retains_results_when_one_store_fails(self, search):
        def result(store, term, country):
            if store == "gog":
                raise OSError("offline")
            return [{"store": store, "title": term, "product_id": "123"}]
        search.side_effect = result
        status, data = self.request("/api/search?q=game")
        self.assertEqual(status, 200)
        self.assertEqual(data["errors"], ["gog"])
        self.assertEqual(data["results"][0]["store"], "steam")


if __name__ == "__main__":
    unittest.main()
