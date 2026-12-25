"""Check the lines of the text of a page in Proofreading.

The editor of Proofreading keeps the corrections a person types into the lines of a page as the edit of a step, so the
check of the column that names the editor of an edit takes its value. A step of Proofreading sends a page to review
while lines wait for a person or a correction lost its line, so the check of the reason of a review takes both, and its
column grows to hold the longer. No row holds a new value yet. The way down takes the edits of Proofreading and its
reviews from the rows that hold them, since the earlier checks refuse them, and keeps the settings the pages changed
beside the edits.

Revision ID: 4b7e2d9c1a6f
Revises: 22a75f55034e
"""

import warnings
from typing import TYPE_CHECKING, Any, Final

import sqlalchemy as sa
from alembic import op

from bookreviver.adapters.persistence.sqlalchemy.migrations.operations import (
    ValueCheck,
    add_value_checks,
    drop_value_checks,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = ('data_downgrades', 'data_upgrades', 'downgrade', 'schema_downgrades', 'schema_upgrades', 'upgrade')

# Revision identifiers, used by Alembic
revision: str = '4b7e2d9c1a6f'
down_revision: str | Sequence[str] | None = '22a75f55034e'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The editors and the reasons of a review the previous revision knows, and those this revision adds
EDITORS: Final = ('none', 'rect', 'quad', 'line', 'rotation', 'split', 'mesh', 'brush-mask', 'regions', 'content-box')
PROOF: Final = ('proof',)
REASONS: Final = (
    'low-confidence',
    'not-applied',
    'unsure-gutter',
    'narrow-gutter',
    'cut-by-edge',
    'size-differs',
    'few-lines',
    'high-residual',
    'loose-lines',
)
WAITING: Final = ('unchecked-lines', 'stale-corrections')
# The column of the reason of a review is as long as the longest reason, which grows with the reasons of Proofreading
REVIEW_LENGTH: Final = 14
LONGER_REVIEW_LENGTH: Final = 17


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
    """Let the edits name the editor of Proofreading, and the versions the reasons of its review."""
    drop_value_checks(_checks(EDITORS, REASONS))
    _resize(REVIEW_LENGTH, LONGER_REVIEW_LENGTH)
    add_value_checks(_checks((*EDITORS, *PROOF), (*REASONS, *WAITING)))


def schema_downgrades() -> None:
    """Give the checks of the editor of an edit and of the reason of a review their earlier values."""
    drop_value_checks(_checks((*EDITORS, *PROOF), (*REASONS, *WAITING)))
    _resize(LONGER_REVIEW_LENGTH, REVIEW_LENGTH)
    add_value_checks(_checks(EDITORS, REASONS))


def data_upgrades() -> None:
    """Leave the rows as they are, since no row names the editor of Proofreading or a reason of its review."""


def data_downgrades() -> None:
    """Take the edits of Proofreading and the reasons of its review from the rows, which the earlier checks refuse."""
    kind: sa.ColumnClause[str | None] = sa.column('kind')
    geometry: sa.ColumnClause[dict[str, Any] | None] = sa.column('geometry')
    edit_hash: sa.ColumnClause[str | None] = sa.column('edit_hash')
    saved_at: sa.ColumnClause[Any] = sa.column('edit_saved_at')
    states = sa.table('page_step_states', kind, geometry, edit_hash, saved_at)
    cleared = {kind: None, geometry: None, edit_hash: None, saved_at: None}
    op.execute(sa.update(states).where(kind.in_(PROOF)).values(cleared))
    review: sa.ColumnClause[str | None] = sa.column('review')
    versions = sa.table('page_versions', review)
    op.execute(sa.update(versions).where(review.in_(WAITING)).values({review: None}))


def _resize(length: int, new_length: int) -> None:
    """Change the length of the column of the reason of a review.

    :param length: Its length now.
    :type length: int
    :param new_length: Its new length.
    :type new_length: int
    """
    with op.batch_alter_table('page_versions') as batch_op:
        batch_op.alter_column('review', existing_type=sa.String(length), type_=sa.String(new_length))


def _checks(editors: tuple[str, ...], reasons: tuple[str, ...]) -> tuple[ValueCheck, ...]:
    """Build the checks of the column of the editor of an edit and of the column of the reason of a review.

    :param editors: The editors an edit may name.
    :type editors: tuple[str, ...]
    :param reasons: The reasons a review may give.
    :type reasons: tuple[str, ...]
    :returns: The two checks.
    :rtype: tuple[ValueCheck, ...]
    """
    return (
        ValueCheck('page_step_states', 'ck_page_step_states_editorkind', 'kind', editors),
        ValueCheck('page_versions', 'ck_page_versions_reviewreason', 'review', reasons),
    )
