import json
import re
import threading
import unicodedata
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from urllib.parse import urlencode, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen

STORES = ("steam", "gog", "epic")
STORE_REQUESTS = {store: threading.BoundedSemaphore(3) for store in STORES}


def fetch_json(url, params):
    host = urlparse(url).hostname
    store = {
        "store.steampowered.com": "steam",
        "api.steampowered.com": "steam",
        "api.gog.com": "gog",
        "gamesdb.gog.com": "gog",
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
            """query Price($keywords:String,$count:Int,$country:String!,$locale:String){Catalog{searchStore(keywords:$keywords,count:$count,country:$country,locale:$locale){elements{id effectiveDate price(country:$country){totalPrice{discountPrice originalPrice currencyCode currencyInfo{decimals}}}}}}}""",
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
        if final == 0:
            # Epic uses zero as a placeholder for coming-soon offers.
            effective = element.get("effectiveDate")
            if effective and datetime.fromisoformat(effective) > datetime.now(timezone.utc):
                return {"status": "unavailable"}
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
