"""Keep what the book gave a version.

Revision ID: 317c6435ad9c
Revises: 9de43a6c0594
Create Date: 2026-12-12 17:54:20.766390
"""

import warnings
from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = ('data_downgrades', 'data_upgrades', 'downgrade', 'schema_downgrades', 'schema_upgrades', 'upgrade')

# Revision identifiers, used by Alembic
revision: str = '317c6435ad9c'
down_revision: str | Sequence[str] | None = '9de43a6c0594'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Change the schema, then the data, in the transaction of the migration, which commits or rolls back whole."""
    with warnings.catch_warnings():
        warnings.filterwarnings('ignore', category=UserWarning)
        schema_upgrades()
        data_upgrades()


def downgrade() -> None:
    """Revert the data, then the schema, in the transaction of the migration, which commits or rolls back whole."""
    with warnings.catch_warnings():
        warnings.filterwarnings('ignore', category=UserWarning)
        data_downgrades()
        schema_downgrades()


def schema_upgrades() -> None:
    """Change the schema to this revision."""
    with op.batch_alter_table('page_versions', schema=None) as batch_op:
        batch_op.add_column(sa.Column('book', sa.JSON(), nullable=True))


def schema_downgrades() -> None:
    """Change the schema back to the previous revision."""
    with op.batch_alter_table('page_versions', schema=None) as batch_op:
        batch_op.drop_column('book')


def data_upgrades() -> None:
    """Change the rows the schema change affects, after it."""


def data_downgrades() -> None:
    """Change the rows back, before the schema change is reverted."""
