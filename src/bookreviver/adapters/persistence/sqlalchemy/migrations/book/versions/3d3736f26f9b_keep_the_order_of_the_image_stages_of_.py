"""Keep the order of the image stages of the book, and the cause of a stage going out of date when it changes.

Every existing book takes the order it had, Layout, Background and Cleanup, so no result changes its input.

Revision ID: 3d3736f26f9b
Revises: 211af69e44cf
"""

import warnings
from typing import TYPE_CHECKING, Final

import sqlalchemy as sa
from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = ('data_downgrades', 'data_upgrades', 'downgrade', 'schema_downgrades', 'schema_upgrades', 'upgrade')

# Revision identifiers, used by Alembic
revision: str = '3d3736f26f9b'
down_revision: str | Sequence[str] | None = '211af69e44cf'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The order every book had before it could keep one, as the column stores it
DEFAULT_ORDER: Final = '["layout", "background", "cleanup"]'
# The check of the causes of a stage going out of date, the causes the previous revision knows and the new one
REASON_CHECK: Final = 'stalereason'
REASONS: Final = ('upstream', 'recipe', 'edit', 'clear', 'undo', 'processor', 'order', 'page')
STAGES_REASON: Final = 'stages'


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
    """Add the order of the image stages, the default one for every existing book, and the cause of its change."""
    with op.batch_alter_table('book_records') as batch_op:
        batch_op.add_column(sa.Column('stage_order', sa.JSON(), server_default=DEFAULT_ORDER, nullable=False))
    with op.batch_alter_table('page_stages') as batch_op:
        batch_op.drop_constraint(REASON_CHECK, type_='check')
        batch_op.create_check_constraint(REASON_CHECK, sa.column('stale_reason').in_((*REASONS, STAGES_REASON)))


def schema_downgrades() -> None:
    """Remove the order and give the check of the causes its earlier vocabulary."""
    with op.batch_alter_table('page_stages') as batch_op:
        batch_op.drop_constraint(REASON_CHECK, type_='check')
        batch_op.create_check_constraint(REASON_CHECK, sa.column('stale_reason').in_(REASONS))
    with op.batch_alter_table('book_records') as batch_op:
        batch_op.drop_column('stage_order')


def data_upgrades() -> None:
    """Leave the rows as they are: the server default gives every book the order it had."""


def data_downgrades() -> None:
    """Forget the cause the earlier revision has no word for, which leaves those records stale for an unknown cause."""
    page_stages = sa.table('page_stages', sa.column('stale_reason', sa.String))
    op.execute(page_stages.update().where(page_stages.c.stale_reason == STAGES_REASON).values(stale_reason=None))
