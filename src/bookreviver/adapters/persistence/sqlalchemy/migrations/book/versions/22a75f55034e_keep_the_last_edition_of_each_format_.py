"""Keep the last edition of each format the book was bound in, and the files a page set in type keeps.

The record of the book gains the editions, none for every existing book. The renditions a version or a scan may name
gain the setting of a page and its document of one page, the longest name of a rendition so far, so the columns that
name one grow to hold it and their checks take the two values. A version may mark its page for review for lines set
loose, which the way down takes from the versions that mark it, since the earlier revision has no such reason. No row
names a file of a set page as its full rendition, which is the image of the page.

Revision ID: 22a75f55034e
Revises: 8e1e051b348d
"""

import warnings
from typing import TYPE_CHECKING, Final

import sqlalchemy as sa
from alembic import op
from attrs import evolve

from bookreviver.adapters.persistence.sqlalchemy.migrations.operations import (
    ValueCheck,
    add_value_checks,
    drop_value_checks,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = ('data_downgrades', 'data_upgrades', 'downgrade', 'schema_downgrades', 'schema_upgrades', 'upgrade')

# Revision identifiers, used by Alembic
revision: str = '22a75f55034e'
down_revision: str | Sequence[str] | None = '8e1e051b348d'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The renditions the previous revision knows, and the ones this revision adds
RENDITIONS: Final = ('full.jpg', 'full.png', 'preview.jpg', 'thumb.jpg', 'iiif', 'mask.png', 'mesh.json', 'text.json')
SET_PAGE: Final = ('setting.json', 'page.pdf')
# The length of the columns that name a rendition, before and after: the longest value each revision knows
EARLIER_LENGTH: Final = 11
LENGTH: Final = 12
# The columns that name a rendition, with the name of the check of each
COLUMNS: Final = (('scans', 'ck_scans_rendition'), ('page_versions', 'ck_page_versions_rendition'))
EDITIONS: Final = 'editions'
# The reasons a version marks its page for review the previous revision knows, and the one this revision adds
REVIEW_CHECK: Final = ValueCheck(
    'page_versions',
    'ck_page_versions_reviewreason',
    'review',
    (
        'cut-by-edge',
        'few-lines',
        'high-residual',
        'low-confidence',
        'narrow-gutter',
        'not-applied',
        'size-differs',
        'unsure-gutter',
    ),
)
LOOSE_LINES: Final = 'loose-lines'
LOOSE_CHECK: Final = evolve(REVIEW_CHECK, values=(*REVIEW_CHECK.values, LOOSE_LINES))
NO_EDITIONS: Final = '[]'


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
    """Add the editions of the book and let the columns that name a rendition name the files of a set page."""
    with op.batch_alter_table('book_records') as batch_op:
        batch_op.add_column(sa.Column(EDITIONS, sa.JSON(), server_default=NO_EDITIONS, nullable=False))
    drop_value_checks((*_checks(RENDITIONS), REVIEW_CHECK))
    _resize(EARLIER_LENGTH, LENGTH)
    add_value_checks((*_checks((*RENDITIONS, *SET_PAGE)), LOOSE_CHECK))


def schema_downgrades() -> None:
    """Give the columns that name a rendition their earlier length and values, and remove the editions."""
    drop_value_checks((*_checks((*RENDITIONS, *SET_PAGE)), LOOSE_CHECK))
    _resize(LENGTH, EARLIER_LENGTH)
    add_value_checks((*_checks(RENDITIONS), REVIEW_CHECK))
    with op.batch_alter_table('book_records') as batch_op:
        batch_op.drop_column(EDITIONS)


def data_upgrades() -> None:
    """Leave the rows as they are: the server default gives every book no edition, and no column names a set page."""


def data_downgrades() -> None:
    """Take the review for loose lines from the versions that mark it, which the earlier checks refuse."""
    review: sa.ColumnClause[str | None] = sa.column(REVIEW_CHECK.column)
    versions = sa.table(REVIEW_CHECK.table, review)
    op.execute(sa.update(versions).where(review == LOOSE_LINES).values({review: None}))


def _resize(length: int, new_length: int) -> None:
    """Change the length of the columns that name a rendition.

    :param length: Their length now.
    :type length: int
    :param new_length: Their new length.
    :type new_length: int
    """
    for table, _ in COLUMNS:
        with op.batch_alter_table(table) as batch_op:
            batch_op.alter_column('renditions_full', existing_type=sa.String(length), type_=sa.String(new_length))


def _checks(values: tuple[str, ...]) -> tuple[ValueCheck, ...]:
    """Build the checks of the columns that name a rendition, over the values they may hold.

    :param values: The values of the renditions.
    :type values: tuple[str, ...]
    :returns: One check for each column.
    :rtype: tuple[ValueCheck, ...]
    """
    return tuple(ValueCheck(table, name, 'renditions_full', values) for table, name in COLUMNS)
