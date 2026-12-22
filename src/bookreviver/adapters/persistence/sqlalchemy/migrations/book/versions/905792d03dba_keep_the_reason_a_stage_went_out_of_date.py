"""Keep the cause of a stage going out of date when the change is known, and the inputs it was last judged under.

Existing records have no reliable provenance. Leave both new columns null for them.

Revision ID: 905792d03dba
Revises: ee864ad01b15
"""

import warnings
from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = ('data_downgrades', 'data_upgrades', 'downgrade', 'schema_downgrades', 'schema_upgrades', 'upgrade')

# Revision identifiers, used by Alembic
revision: str = '905792d03dba'
down_revision: str | Sequence[str] | None = 'ee864ad01b15'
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
    """Add a nullable cause with a check on its vocabulary, and the nullable inputs a stale record was judged under."""
    reasons = ('upstream', 'recipe', 'edit', 'clear', 'undo', 'processor', 'order', 'page')
    with op.batch_alter_table('page_stages') as batch_op:
        batch_op.add_column(sa.Column('stale_reason', sa.String(length=max(map(len, reasons))), nullable=True))
        batch_op.add_column(sa.Column('judged_id', sa.String(length=16), nullable=True))
        batch_op.create_check_constraint('stalereason', sa.column('stale_reason').in_(reasons))


def schema_downgrades() -> None:
    """Remove the named check before SQLite copies the table without the columns."""
    with op.batch_alter_table('page_stages') as batch_op:
        batch_op.drop_constraint('stalereason', type_='check')
        batch_op.drop_column('judged_id')
        batch_op.drop_column('stale_reason')


def data_upgrades() -> None:
    """Leave existing causes and judged inputs unknown."""


def data_downgrades() -> None:
    """There are no other rows to restore."""
