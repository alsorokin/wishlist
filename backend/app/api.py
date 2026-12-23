from concurrent.futures import ThreadPoolExecutor
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, StrictBool
from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session

from . import auth, prices, schemas, stores, wishlist
from .imports import import_wishlist
from .models import Profile, WishlistEntry, WishlistListing
from .schemas import Store

router = APIRouter(prefix="/api")
DB = Annotated[Session, Depends(auth.session)]
User = Annotated[Profile, Depends(auth.profile)]


class Settings(BaseModel):
    country: str = Field(pattern=r"^[A-Za-z]{2}$")
    auto_sync: StrictBool | None = None


class ImportRequest(BaseModel):
    store: Literal["steam", "gog"]
    source: str


class Listing(BaseModel):
    store: Store
    product_id: str
    slug: str = ""


class Product(Listing):
    title: str = Field(min_length=1, max_length=300)
    image: str = Field(default="", max_length=2000)


class Addition(Product):
    candidates: list[Product] = Field(default_factory=list, max_length=36)


class SearchResults(BaseModel):
    results: list[Product]
    errors: list[Store]


@router.get("/wishlist")
def get_wishlist(db: DB, user: User) -> schemas.Wishlist:
    return {"games": wishlist.snapshot(db, user.id), "country": user.country,
            "auto_sync": user.auto_sync, "prices": prices.list_cached_prices(db, user.id, user.country)}


@router.post("/settings")
def settings(data: Settings, db: DB, user: User) -> schemas.Preferences:
    user.country = data.country.upper()
    if data.auto_sync is not None:
        user.auto_sync = data.auto_sync
    db.commit()
    return {"country": user.country, "auto_sync": user.auto_sync}


@router.get("/search", response_model=SearchResults)
def search(q: str, user: User):
    term = q.strip()
    if not 2 <= len(term) <= 100:
        raise ValueError("Search for 2 to 100 characters.")
    results, errors = [], []
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = {pool.submit(stores.search_store, store, term, user.country): store for store in stores.STORES}
        for future, store in futures.items():
            try:
                results.extend(future.result())
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                errors.append(store)
    return {"results": results, "errors": errors}


@router.get("/prices")
def refresh_all(db: DB, user: User, stale: int | None = Query(default=None, ge=0, le=2**31 - 1)) -> schemas.PriceList:
    country = user.country
    return {"country": country, "prices": prices.refresh(db, user.id, country, stale)}


@router.get("/prices/{game_id}/{store}")
def refresh_one(game_id: int, store: Store, db: DB, user: User) -> schemas.SinglePrice:
    country = user.country
    result = prices.refresh(db, user.id, country, single=(game_id, store))
    if not result:
        raise HTTPException(404, "Offer not found.")
    key = f"{game_id}:{store}"
    return {"country": country, "key": key, "price": result[key]}


@router.post("/import")
def import_games(data: ImportRequest, db: DB, user: User) -> schemas.ImportResult:
    try:
        return import_wishlist(db, user.id, user.country, data.store, data.source)
    except (OSError, KeyError, TypeError, AttributeError):
        raise HTTPException(502, "Could not import the wishlist. Check your access and try again.") from None


@router.post("/games", status_code=201)
def add(data: Addition, db: DB, user: User) -> schemas.Added:
    if not data.title.strip():
        raise ValueError("Invalid title.")
    product = data.model_dump()
    candidates = product.pop("candidates")
    return wishlist.add_game(db, user.id, product, candidates)


def owned_entry(db, profile_id, game_id):
    db.execute(text("BEGIN IMMEDIATE"))
    entry = db.scalar(select(WishlistEntry).filter_by(id=game_id, profile_id=profile_id))
    if entry is None:
        raise HTTPException(404, "Game not found.")
    return entry


@router.post("/games/{game_id}/offers", status_code=201)
def add_listing(game_id: int, data: Listing, db: DB, user: User):
    owned_entry(db, user.id, game_id)
    wishlist.link(db, user.id, game_id, data.model_dump())
    db.commit()
    return {"ok": True}


@router.delete("/games/{game_id}/offers/{store}")
def remove_listing(game_id: int, store: Store, db: DB, user: User):
    owned_entry(db, user.id, game_id)
    if db.scalar(select(func.count()).select_from(WishlistListing).filter_by(entry_id=game_id)) <= 1:
        raise HTTPException(409, "A game must have at least one linked listing.")
    db.execute(delete(WishlistListing).filter_by(profile_id=user.id, entry_id=game_id, store=store))
    db.commit()
    return {"ok": True}


@router.delete("/games/{game_id}")
def remove(game_id: int, db: DB, user: User):
    db.delete(owned_entry(db, user.id, game_id))
    db.commit()
    return {"ok": True}
