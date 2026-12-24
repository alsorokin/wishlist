"""Keep dismissals per pair and identify each source claim independently."""
from alembic import op
import sqlalchemy as sa

revision = "0003"
down_revision = "0002"


def upgrade():
    op.execute("DELETE FROM library_claims WHERE NOT active")
    op.execute("""DELETE FROM library_records WHERE NOT EXISTS
                  (SELECT 1 FROM library_claims WHERE record_id = library_records.id)""")
    op.execute("UPDATE library_claims SET source_identity = normalized_title WHERE source = 'manual'")
    op.rename_table("library_claims", "old_claims")
    op.create_table(
        "library_claims",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("profile_id", sa.Integer, nullable=False),
        sa.Column("record_id", sa.Integer, nullable=False),
        sa.Column("store", sa.String, nullable=False),
        sa.Column("source", sa.String, nullable=False),
        sa.Column("source_identity", sa.String, nullable=False),
        sa.Column("title", sa.String, nullable=False),
        sa.Column("normalized_title", sa.String, nullable=False),
        sa.Column("product_id", sa.String),
        sa.Column("created_at", sa.DateTime, server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("store IN ('steam', 'gog', 'epic')"),
        sa.UniqueConstraint("profile_id", "store", "source", "source_identity"),
        sa.ForeignKeyConstraint(["profile_id", "record_id"],
                                ["library_records.profile_id", "library_records.id"], ondelete="CASCADE"),
        sqlite_autoincrement=True,
    )
    op.execute("""INSERT INTO library_claims SELECT id, profile_id, record_id, store, source,
                  source_identity, title, normalized_title, product_id, created_at FROM old_claims""")
    op.drop_table("old_claims")
    op.rename_table("library_matches", "old_matches")
    op.create_table(
        "library_matches",
        sa.Column("profile_id", sa.Integer, primary_key=True),
        sa.Column("record_id", sa.Integer, primary_key=True),
        sa.Column("entry_id", sa.Integer, primary_key=True),
        sa.Column("status", sa.String, nullable=False),
        sa.CheckConstraint("status IN ('confirmed', 'dismissed')"),
        sa.ForeignKeyConstraint(["profile_id", "record_id"],
                                ["library_records.profile_id", "library_records.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["profile_id", "entry_id"],
                                ["wishlist_entries.profile_id", "wishlist_entries.id"], ondelete="CASCADE"),
    )
    op.create_index("one_confirmation", "library_matches", ["profile_id", "record_id"],
                    unique=True, sqlite_where=sa.text("status = 'confirmed'"))
    op.execute("INSERT INTO library_matches SELECT profile_id, record_id, entry_id, status FROM old_matches")
    op.drop_table("old_matches")


def downgrade():
    raise RuntimeError("Restore a backup rather than dropping personal data.")
