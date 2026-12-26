"""Key the profile of a recipe to the profiles of its book.

A recipe names the profile it was made from, and the name had no key while the profiles lived in the catalogue, so the
service emptied the names itself when it deleted a profile. The profiles now live in the book beside the recipes, so a
key to them empties the name in the same statement that deletes the profile, and no recipe can name one that is gone.
The foreign keys are off while a revision runs, so a name of a profile that is no longer there is emptied first, and
logged, since the key would otherwise hold a value it refuses. The way down drops the key and changes no name.

Revision ID: 236da07f9c1f
Revises: 028d183dc11c
"""

import logging
import warnings
from typing import TYPE_CHECKING, Final

import sqlalchemy as sa
from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = ('data_downgrades', 'data_upgrades', 'downgrade', 'schema_downgrades', 'schema_upgrades', 'upgrade')

# Revision identifiers, used by Alembic
revision: str = '236da07f9c1f'
down_revision: str | Sequence[str] | None = '028d183dc11c'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger(__name__)

# Action of the warning filter that the template of the revisions runs the steps under
SILENCE: Final = 'ignore'
RECIPES: Final = 'recipes'
PROFILES: Final = 'recipe_profiles'
PROFILE_ID: Final = 'profile_id'
FOREIGN_KEY: Final = 'fk_recipes_profile_id_recipe_profiles'
SET_NULL: Final = 'SET NULL'

RECIPE_TABLE: Final = sa.table(RECIPES, sa.column(PROFILE_ID, sa.String()))
PROFILE_TABLE: Final = sa.table(PROFILES, sa.column('id', sa.String()))


def upgrade() -> None:
    """Empty the names of missing profiles, then add the key, in the transaction of the migration."""
    with warnings.catch_warnings():
        warnings.filterwarnings(SILENCE, category=UserWarning)
        data_upgrades()
        schema_upgrades()


def downgrade() -> None:
    """Revert the data, then the schema, in the transaction of the migration, which commits or rolls back whole."""
    with warnings.catch_warnings():
        warnings.filterwarnings(SILENCE, category=UserWarning)
        data_downgrades()
        schema_downgrades()


def schema_upgrades() -> None:
    """Key the profile of a recipe to the profiles of the book, emptied with the profile."""
    with op.batch_alter_table(RECIPES, schema=None) as batch_op:
        batch_op.create_foreign_key(batch_op.f(FOREIGN_KEY), PROFILES, [PROFILE_ID], ['id'], ondelete=SET_NULL)


def schema_downgrades() -> None:
    """Drop the key of the profile of a recipe."""
    with op.batch_alter_table(RECIPES, schema=None) as batch_op:
        batch_op.drop_constraint(batch_op.f(FOREIGN_KEY), type_='foreignkey')


def data_upgrades() -> None:
    """Empty the name of every profile a recipe names that the book no longer holds, and log how many there were."""
    profile = RECIPE_TABLE.c[PROFILE_ID]
    missing = op.get_bind().execute(
        sa.update(RECIPE_TABLE)
        .where(profile.is_not(None), profile.not_in(sa.select(PROFILE_TABLE.c.id)))
        .values({PROFILE_ID: None})
    )
    if missing.rowcount:
        logger.warning('%d recipes named a profile the book no longer holds, and name none now.', missing.rowcount)


def data_downgrades() -> None:
    """Change no row, since the names the key emptied belonged to profiles that are gone."""
