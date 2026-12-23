"""profile scoped wishlists and shared catalog

Revision ID: 0001
Revises:
Create Date: 2026-12-24 00:38:35.803561

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0001'
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    if 'games' in sa.inspect(op.get_bind()).get_table_names():
        raise RuntimeError("Legacy database: use 'python -m app migrate SOURCE' with a new destination.")
    op.create_table('profiles',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('country', sa.String(), nullable=False),
    sa.Column('auto_sync', sa.Boolean(), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('store_products',
    sa.Column('store', sa.String(), nullable=False),
    sa.Column('product_id', sa.String(), nullable=False),
    sa.Column('slug', sa.String(), nullable=False),
    sa.CheckConstraint("store IN ('steam', 'gog', 'epic')"),
    sa.PrimaryKeyConstraint('store', 'product_id')
    )
    op.create_table('accounts',
    sa.Column('profile_id', sa.Integer(), nullable=False),
    sa.Column('username', sa.String(), nullable=False),
    sa.Column('password_hash', sa.String(), nullable=False),
    sa.ForeignKeyConstraint(['profile_id'], ['profiles.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('profile_id'),
    sa.UniqueConstraint('username')
    )
    op.create_table('regional_prices',
    sa.Column('store', sa.String(), nullable=False),
    sa.Column('product_id', sa.String(), nullable=False),
    sa.Column('country', sa.String(), nullable=False),
    sa.Column('price', sa.Text(), nullable=True),
    sa.Column('checked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('attempted_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('refresh_failed', sa.Boolean(), nullable=False),
    sa.ForeignKeyConstraint(['store', 'product_id'], ['store_products.store', 'store_products.product_id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('store', 'product_id', 'country')
    )
    op.create_table('wishlist_entries',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('profile_id', sa.Integer(), nullable=False),
    sa.Column('title', sa.String(), nullable=False),
    sa.Column('image', sa.String(), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.text('(CURRENT_TIMESTAMP)'), nullable=False),
    sa.ForeignKeyConstraint(['profile_id'], ['profiles.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('profile_id', 'id')
    )
    op.create_table('login_sessions',
    sa.Column('digest', sa.String(), nullable=False),
    sa.Column('profile_id', sa.Integer(), nullable=False),
    sa.Column('expires', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['profile_id'], ['accounts.profile_id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('digest')
    )
    op.create_table('wishlist_listings',
    sa.Column('profile_id', sa.Integer(), nullable=False),
    sa.Column('entry_id', sa.Integer(), nullable=False),
    sa.Column('store', sa.String(), nullable=False),
    sa.Column('product_id', sa.String(), nullable=False),
    sa.ForeignKeyConstraint(['profile_id', 'entry_id'], ['wishlist_entries.profile_id', 'wishlist_entries.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['store', 'product_id'], ['store_products.store', 'store_products.product_id'], ),
    sa.PrimaryKeyConstraint('entry_id', 'store'),
    sa.UniqueConstraint('profile_id', 'store', 'product_id')
    )
    op.execute("INSERT INTO profiles (country, auto_sync) VALUES ('US', false)")


def downgrade() -> None:
    """Downgrade schema."""
    raise RuntimeError("Restore a backup rather than dropping personal data.")
