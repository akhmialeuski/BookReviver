"""Drop the layer of a step that no run writes.

A change of the history of a page could name the layer of what the automatic run found, which no state of a page keeps
and no release has written, so the check of the layer of a change let through a value that nothing makes and that the
domain refused to read or write. The check now lets through the settings, the hand edit and the type of the step. No
book holds a change of that layer, so the way up changes no row, and the way down lets the value through again.

Revision ID: 96befd5de03e
Revises: 236da07f9c1f
"""

import warnings
from typing import TYPE_CHECKING, Final

from alembic import op

from bookreviver.adapters.persistence.sqlalchemy.migrations.operations import REBUILD

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = ('data_downgrades', 'data_upgrades', 'downgrade', 'schema_downgrades', 'schema_upgrades', 'upgrade')

# Revision identifiers, used by Alembic
revision: str = '96befd5de03e'
down_revision: str | Sequence[str] | None = '236da07f9c1f'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Action of the warning filter that the template of the revisions runs the steps under
SILENCE: Final = 'ignore'
CHANGES: Final = 'step_changes'
# The check of the layer of a change, as the naming convention names it, and its values after and before the revision
LAYER_CHECK: Final = 'ck_step_changes_steplayer'
LAYER: Final = 'layer'
LAYERS_AFTER: Final = ('settings', 'hand', 'type')
LAYERS_BEFORE: Final = ('settings', 'found', 'hand', 'type')


def upgrade() -> None:
    """Change the schema, then the data, in the transaction of the migration, which commits or rolls back whole."""
    with warnings.catch_warnings():
        warnings.filterwarnings(SILENCE, category=UserWarning)
        schema_upgrades()
        data_upgrades()


def downgrade() -> None:
    """Revert the data, then the schema, in the transaction of the migration, which commits or rolls back whole."""
    with warnings.catch_warnings():
        warnings.filterwarnings(SILENCE, category=UserWarning)
        data_downgrades()
        schema_downgrades()


def _layers(values: Sequence[str]) -> str:
    """Give the condition of the check of the layer of a change.

    :param values: The layers the check lets through.
    :type values: Sequence[str]
    :returns: The condition over the column of the layer.
    :rtype: str
    """
    quoted = ', '.join(f"'{value}'" for value in values)
    return f'{LAYER} IN ({quoted})'


def _check(values: Sequence[str]) -> None:
    """Replace the check of the layer of a change with one that lets through the given layers.

    :param values: The layers the check lets through.
    :type values: Sequence[str]
    """
    with op.batch_alter_table(CHANGES, schema=None, recreate=REBUILD) as batch_op:
        batch_op.drop_constraint(op.f(LAYER_CHECK), type_='check')
        batch_op.create_check_constraint(op.f(LAYER_CHECK), _layers(values))


def schema_upgrades() -> None:
    """Let the check of the layer of a change through the settings, the hand edit and the type of the step alone."""
    _check(LAYERS_AFTER)


def schema_downgrades() -> None:
    """Let the check of the layer of a change through the layer of what the run found again."""
    _check(LAYERS_BEFORE)


def data_upgrades() -> None:
    """Change no row, since no change names the layer the revision drops."""


def data_downgrades() -> None:
    """Change no row, since the earlier check lets every layer of this revision through."""
