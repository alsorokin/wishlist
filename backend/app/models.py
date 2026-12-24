from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Profile(Base):
    __tablename__ = "profiles"

    id: Mapped[int] = mapped_column(primary_key=True)
    country: Mapped[str] = mapped_column(default="US")
    auto_sync: Mapped[bool] = mapped_column(default=False)


class Account(Base):
    __tablename__ = "accounts"

    profile_id: Mapped[int] = mapped_column(ForeignKey("profiles.id", ondelete="CASCADE"), primary_key=True)
    username: Mapped[str] = mapped_column(unique=True)
    password_hash: Mapped[str]


class LoginSession(Base):
    __tablename__ = "login_sessions"

    digest: Mapped[str] = mapped_column(primary_key=True)
    profile_id: Mapped[int] = mapped_column(ForeignKey("accounts.profile_id", ondelete="CASCADE"))
    expires: Mapped[int]


class StoreProduct(Base):
    __tablename__ = "store_products"
    __table_args__ = (CheckConstraint("store IN ('steam', 'gog', 'epic')"),)

    store: Mapped[str] = mapped_column(primary_key=True)
    product_id: Mapped[str] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(default="")


class WishlistEntry(Base):
    __tablename__ = "wishlist_entries"
    # The composite key lets links enforce profile ownership in the database.
    __table_args__ = (UniqueConstraint("profile_id", "id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    profile_id: Mapped[int] = mapped_column(ForeignKey("profiles.id", ondelete="CASCADE"))
    title: Mapped[str]
    image: Mapped[str] = mapped_column(default="")
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class WishlistListing(Base):
    __tablename__ = "wishlist_listings"
    __table_args__ = (
        ForeignKeyConstraint(
            ["profile_id", "entry_id"],
            ["wishlist_entries.profile_id", "wishlist_entries.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["store", "product_id"], ["store_products.store", "store_products.product_id"]
        ),
        UniqueConstraint("profile_id", "store", "product_id"),
    )

    profile_id: Mapped[int]
    entry_id: Mapped[int] = mapped_column(primary_key=True)
    store: Mapped[str] = mapped_column(primary_key=True)
    product_id: Mapped[str]


class RegionalPrice(Base):
    __tablename__ = "regional_prices"
    __table_args__ = (
        ForeignKeyConstraint(
            ["store", "product_id"],
            ["store_products.store", "store_products.product_id"],
            ondelete="CASCADE",
        ),
    )

    store: Mapped[str] = mapped_column(primary_key=True)
    product_id: Mapped[str] = mapped_column(primary_key=True)
    country: Mapped[str] = mapped_column(primary_key=True)
    price: Mapped[str | None] = mapped_column(Text)
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    refresh_failed: Mapped[bool] = mapped_column(default=False)


class LibraryRecord(Base):
    __tablename__ = "library_records"
    __table_args__ = (UniqueConstraint("profile_id", "id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    profile_id: Mapped[int] = mapped_column(ForeignKey("profiles.id", ondelete="CASCADE"))
    title: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class LibraryClaim(Base):
    __tablename__ = "library_claims"
    __table_args__ = (
        ForeignKeyConstraint(
            ["profile_id", "record_id"],
            ["library_records.profile_id", "library_records.id"],
            ondelete="CASCADE",
        ),
        CheckConstraint("store IN ('steam', 'gog', 'epic')"),
        UniqueConstraint("profile_id", "store", "source", "source_identity"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    profile_id: Mapped[int] = mapped_column()
    record_id: Mapped[int]
    store: Mapped[str]
    source: Mapped[str]
    source_identity: Mapped[str]
    title: Mapped[str]
    normalized_title: Mapped[str]
    product_id: Mapped[str | None] = mapped_column(nullable=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class LibraryMatch(Base):
    __tablename__ = "library_matches"
    __table_args__ = (
        ForeignKeyConstraint(
            ["profile_id", "record_id"],
            ["library_records.profile_id", "library_records.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["profile_id", "entry_id"],
            ["wishlist_entries.profile_id", "wishlist_entries.id"],
            ondelete="CASCADE",
        ),
        CheckConstraint("status IN ('confirmed', 'dismissed')"),
        Index("one_confirmation", "profile_id", "record_id", unique=True,
              sqlite_where=text("status = 'confirmed'")),
    )

    profile_id: Mapped[int] = mapped_column(primary_key=True)
    record_id: Mapped[int] = mapped_column(primary_key=True)
    entry_id: Mapped[int] = mapped_column(primary_key=True)
    status: Mapped[str] = mapped_column(default="confirmed")
