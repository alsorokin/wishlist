from typing import Literal

from typing_extensions import NotRequired, TypedDict

Store = Literal["steam", "gog", "epic"]


class SessionInfo(TypedDict):
    hosted: bool
    username: str | None


class Preferences(TypedDict):
    country: str
    auto_sync: bool


class Offer(TypedDict):
    store: Store
    product_id: str
    slug: NotRequired[str]
    url: str


class Game(TypedDict):
    id: int
    title: str
    image: str
    created_at: str
    offers: list[Offer]
    owned_stores: NotRequired[list[Store]]


class PriceState(TypedDict):
    checked_at: NotRequired[str]
    refresh_error: NotRequired[bool]


class Priced(PriceState):
    status: Literal["priced"]
    currency: str
    initial: int
    final: int
    discount: int
    initial_formatted: NotRequired[str]
    final_formatted: NotRequired[str]


class OtherPrice(PriceState):
    status: Literal["free", "unavailable", "error"]


class PriceList(TypedDict):
    country: str
    prices: dict[str, Priced | OtherPrice]


class SinglePrice(TypedDict):
    country: str
    key: str
    price: Priced | OtherPrice


class Wishlist(PriceList):
    auto_sync: bool
    games: list[Game]


class Added(TypedDict):
    id: int
    link_failed: bool


class ImportResult(TypedDict):
    added: int
    linked: int
    store_linked: int
    skipped: int
    failed: int
    covers_updated: int
    cover_failed: int
    match_failed: int
    ambiguous_empty: bool


class LibraryClaim(TypedDict):
    id: int
    store: Store
    source: Literal["manual", "export"]
    title: str
    product_id: str | None


class LibraryRecord(TypedDict):
    id: int
    title: str
    created_at: str
    claims: list[LibraryClaim]


class LibraryMatch(TypedDict):
    record_id: int
    entry_id: int
    title: str
    status: Literal["pending", "confirmed", "dismissed", "direct", "confirmed_direct", "conflict", "overridden"]


class LibrarySnapshot(TypedDict):
    games: list[LibraryRecord]
    matches: list[LibraryMatch]


class LibraryImportResult(TypedDict):
    added: int
    skipped: int
    excluded_dlc: int
    failed: int
    unresolved_ids: NotRequired[list[str]]
