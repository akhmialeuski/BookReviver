"""Keep the text a step of Recognition read as a file of its version.

The renditions a version or a scan may name gain the file of the text, so the checks of the columns that name one take
its value too. No row names it yet, and the way down refuses nothing for the same reason.

Revision ID: 8e1e051b348d
Revises: 3d3736f26f9b
"""

import warnings
from typing import TYPE_CHECKING, Final

from bookreviver.adapters.persistence.sqlalchemy.migrations.operations import (
    ValueCheck,
    add_value_checks,
    drop_value_checks,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = ('data_downgrades', 'data_upgrades', 'downgrade', 'schema_downgrades', 'schema_upgrades', 'upgrade')

# Revision identifiers, used by Alembic
revision: str = '8e1e051b348d'
down_revision: str | Sequence[str] | None = '3d3736f26f9b'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The renditions the previous revision knows, and the one this revision adds
RENDITIONS: Final = ('full.jpg', 'full.png', 'preview.jpg', 'thumb.jpg', 'iiif', 'mask.png', 'mesh.json')
TEXT: Final = 'text.json'
# The columns that name a rendition, with the name of the check of each
COLUMNS: Final = (('scans', 'ck_scans_rendition'), ('page_versions', 'ck_page_versions_rendition'))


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
    """Let the columns that name a rendition name the file of the text."""
    drop_value_checks(_checks(RENDITIONS))
    add_value_checks(_checks((*RENDITIONS, TEXT)))


def schema_downgrades() -> None:
    """Give the checks of the columns that name a rendition their earlier values."""
    drop_value_checks(_checks((*RENDITIONS, TEXT)))
    add_value_checks(_checks(RENDITIONS))


def data_upgrades() -> None:
    """Leave the rows as they are: no column names the file of the text, which a version keeps beside its image."""


def data_downgrades() -> None:
    """Leave the rows as they are, since no row names the file of the text."""


def _checks(values: tuple[str, ...]) -> tuple[ValueCheck, ...]:
    """Build the checks of the columns that name a rendition, over the values they may hold.

    :param values: The values of the renditions.
    :type values: tuple[str, ...]
    :returns: One check for each column.
    :rtype: tuple[ValueCheck, ...]
    """
    return tuple(ValueCheck(table, name, 'renditions_full', values) for table, name in COLUMNS)
