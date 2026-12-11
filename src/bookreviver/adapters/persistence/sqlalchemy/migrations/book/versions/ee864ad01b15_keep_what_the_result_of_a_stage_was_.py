"""Keep what the result of a stage was accepted under.

A stage record gets ``basis_id``, the identifier the inputs of its stage gave when its current version was accepted,
which the upkeep of the book compares with what the inputs give now. The revision empties the processors the book was
checked against, so the first opening of the book judges every record.

A run names the version it makes by what the version was made from, so an up-to-date record a recipe made gets the
identifier of its current version as its basis: it stays up to date while its inputs still give that version, and reads
stale at the first opening when a processor of its recipe was replaced meanwhile, or when the user chose an older
version by hand, which the inputs do not give. An up-to-date record no recipe made, such as the base version of a page,
has no basis and takes the inputs the book has at that opening. A record that is stale gets an empty basis, which no
inputs of a stage that reaches a version give, so it stays stale until its stage is run again.

Revision ID: ee864ad01b15
Revises: 9de43a6c0594
Create Date: 2026-12-11 20:52:17.693643
"""

import warnings
from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = ('data_downgrades', 'data_upgrades', 'downgrade', 'schema_downgrades', 'schema_upgrades', 'upgrade')

# Revision identifiers, used by Alembic
revision: str = 'ee864ad01b15'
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
    with op.batch_alter_table('page_stages', schema=None) as batch_op:
        batch_op.add_column(sa.Column('basis_id', sa.String(length=16), nullable=True))


def schema_downgrades() -> None:
    """Change the schema back to the previous revision."""
    with op.batch_alter_table('page_stages', schema=None) as batch_op:
        batch_op.drop_column('basis_id')


def data_upgrades() -> None:
    """Give the records the basis their state says they have, and have the first opening of the book judge them."""
    op.execute(sa.text("UPDATE page_stages SET basis_id = '' WHERE state = 'stale'"))
    op.execute(
        sa.text("UPDATE page_stages SET basis_id = head_version_id WHERE state = 'fresh' AND recipe_id IS NOT NULL")
    )
    op.execute(sa.text("UPDATE book_records SET checked_processors = '[]'"))


def data_downgrades() -> None:
    """Change the rows back, before the schema change is reverted."""
