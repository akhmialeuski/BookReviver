"""Keep the step that made each page version.

A version of a page did not name the step of the recipe that made it, so the clear of a step, the listing of its
versions and the panel of a step found its versions by the processor and by the number of versions of their stage
each read, which named the wrong step once the steps of a recipe were reordered or one was switched on or off. A
version now names its step in ``step_id``, keyed with its stage to the step, like the other tables that name a step.

The versions a book already has are given their step from what the recipes say now. The chain of the current version
of every stage of a page is matched, from its first version, against the steps of the recipe the page was run by, as
far as the run went: a chain of one version for each step that is on takes those steps, and any other chain, made
before a step was switched on or off, takes for each version the next step of its type, on or off. A version outside
those chains takes the step at its place among the steps that are on in that recipe, or else the one step of that
place and processor that the recipes of its stage hold. The versions of the split of a scan read none, and are given
their step the same way. A version that fits no step, or several, names none: the clear of a
step leaves it, while the collection of unused versions still deletes it once nothing reads it. The way down drops the
column. Both directions log what they did, if there was anything to do.

Revision ID: 028d183dc11c
Revises: 4b7e2d9c1a6f
"""

import logging
import warnings
from collections import defaultdict
from typing import TYPE_CHECKING, Final, NamedTuple

import advanced_alchemy.types.guid
import sqlalchemy as sa
from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence
    from uuid import UUID

__all__ = ('data_downgrades', 'data_upgrades', 'downgrade', 'schema_downgrades', 'schema_upgrades', 'upgrade')

# Revision identifiers, used by Alembic
revision: str = '028d183dc11c'
down_revision: str | Sequence[str] | None = '4b7e2d9c1a6f'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger(__name__)

# Action of the warning filter that the template of the revisions runs the steps under
SILENCE: Final = 'ignore'
VERSIONS: Final = 'page_versions'
STEPS: Final = 'steps'
STEP_ID: Final = 'step_id'
STAGE: Final = 'stage'
INDEX: Final = 'ix_page_versions_step_id'
FOREIGN_KEY: Final = 'fk_page_versions_step_id_steps'
# The stage of the split of the scans, whose steps make versions that read none
SPLIT_STAGE: Final = 'page-split'
# The bound name of the identifier of a version in the update of many versions at once
VERSION_KEY: Final = 'version_key'

VERSION_TABLE: Final = sa.table(
    VERSIONS,
    sa.column('id', sa.String()),
    sa.column('page_id', advanced_alchemy.types.guid.GUID(length=16)),
    sa.column(STAGE, sa.String()),
    sa.column('processor_key', sa.String()),
    sa.column('input_id', sa.String()),
    sa.column(STEP_ID, advanced_alchemy.types.guid.GUID(length=16)),
)
STEP_TABLE: Final = sa.table(
    STEPS,
    sa.column('id', advanced_alchemy.types.guid.GUID(length=16)),
    sa.column('type_key', sa.String()),
)
PLACE_TABLE: Final = sa.table(
    'recipe_steps',
    sa.column('recipe_id', advanced_alchemy.types.guid.GUID(length=16)),
    sa.column(STEP_ID, advanced_alchemy.types.guid.GUID(length=16)),
    sa.column(STAGE, sa.String()),
    sa.column('order_key', sa.String()),
    sa.column('enabled', sa.Boolean()),
)
RECORD_TABLE: Final = sa.table(
    'page_stages',
    sa.column('page_id', advanced_alchemy.types.guid.GUID(length=16)),
    sa.column(STAGE, sa.String()),
    sa.column('recipe_id', advanced_alchemy.types.guid.GUID(length=16)),
    sa.column('head_version_id', sa.String()),
    sa.column('through_step_id', advanced_alchemy.types.guid.GUID(length=16)),
)


class StoredVersion(NamedTuple):
    """A version of a page as the fill reads it.

    :ivar id: Identifier of the version.
    :ivar page_id: The page.
    :ivar stage: The stage.
    :ivar processor_key: Key of the processor that made it.
    :ivar input_id: The version it read, or None.
    """

    id: str
    page_id: UUID
    stage: str
    processor_key: str
    input_id: str | None


class RecipeStep(NamedTuple):
    """A step of a recipe as the fill reads it.

    :ivar step_id: The step.
    :ivar type_key: Key of the processor the step runs.
    :ivar enabled: Whether the step is on in the recipe.
    """

    step_id: UUID
    type_key: str
    enabled: bool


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


def schema_upgrades() -> None:
    """Add the step of a version, keyed with its stage to the steps."""
    with op.batch_alter_table(VERSIONS, schema=None) as batch_op:
        batch_op.add_column(sa.Column(STEP_ID, advanced_alchemy.types.guid.GUID(length=16), nullable=True))
        batch_op.create_index(INDEX, [STEP_ID, STAGE], unique=False)
        batch_op.create_foreign_key(FOREIGN_KEY, STEPS, [STEP_ID, STAGE], ['id', STAGE])


def schema_downgrades() -> None:
    """Drop the step of a version."""
    with op.batch_alter_table(VERSIONS, schema=None) as batch_op:
        batch_op.drop_constraint(FOREIGN_KEY, type_='foreignkey')
        batch_op.drop_index(INDEX)
        batch_op.drop_column(STEP_ID)


class VersionSteps:
    """The step each version of the book gets, from the recipes of the book and the chains of the current versions.

    :ivar versions: Every version of the book a step may have made, which read another or split a scan, by identifier.
    :ivar recipes: The steps of every recipe in order, by recipe.
    :ivar stages: The recipes of every stage.
    :ivar given: The step given so far, by version.
    """

    def __init__(self, connection: sa.Connection) -> None:
        """Read the versions and the recipes of the book.

        :param connection: Connection of the migration.
        :type connection: sa.Connection
        """
        # A split makes the halves of a scan from nothing of the book, so its versions read no version
        made = sa.or_(VERSION_TABLE.c.input_id.is_not(None), VERSION_TABLE.c.stage == SPLIT_STAGE)
        rows = connection.execute(sa.select(VERSION_TABLE).where(made))
        self.versions = {
            row.id: StoredVersion(row.id, row.page_id, row.stage, row.processor_key, row.input_id) for row in rows
        }

        places = connection.execute(
            sa.select(PLACE_TABLE, STEP_TABLE.c.type_key)
            .join(STEP_TABLE, STEP_TABLE.c.id == PLACE_TABLE.c.step_id)
            .order_by(PLACE_TABLE.c.recipe_id, PLACE_TABLE.c.order_key)
        )

        self.recipes: defaultdict[UUID, list[RecipeStep]] = defaultdict(list)
        self.stages: defaultdict[str, set[UUID]] = defaultdict(set)
        for place in places:
            self.recipes[place.recipe_id].append(RecipeStep(place.step_id, place.type_key, place.enabled))
            self.stages[place.stage].add(place.recipe_id)

        self.given: dict[str, UUID] = {}

    def follow_heads(self, connection: sa.Connection) -> None:
        """Give the versions of the chain of each current version the steps of the run that made the chain.

        :param connection: Connection of the migration.
        :type connection: sa.Connection
        """
        records = connection.execute(
            sa.select(RECORD_TABLE).where(
                RECORD_TABLE.c.head_version_id.is_not(None), RECORD_TABLE.c.recipe_id.is_not(None)
            )
        )
        for record in records:
            steps = self._ran(self.recipes.get(record.recipe_id, []), record.through_step_id)
            chain = self._chain(record.head_version_id)
            for version, step_id in zip(chain, self._match(chain, steps), strict=False):
                self.given.setdefault(version.id, step_id)

    def place_the_rest(self, connection: sa.Connection) -> None:
        """Give each other version the step at its place, in the recipe its page was run by or in the only one.

        :param connection: Connection of the migration.
        :type connection: sa.Connection
        """
        records = connection.execute(sa.select(RECORD_TABLE.c.page_id, RECORD_TABLE.c.stage, RECORD_TABLE.c.recipe_id))
        run_by = {(record.page_id, record.stage): record.recipe_id for record in records}

        for version in self.versions.values():
            if version.id in self.given:
                continue

            place = self._depth(version)
            own = run_by.get((version.page_id, version.stage))
            found = self._at(own, place, version.processor_key) if own is not None else set()
            if not found:
                found = {
                    step_id
                    for recipe_id in self.stages.get(version.stage, set())
                    for step_id in self._at(recipe_id, place, version.processor_key)
                }

            if len(found) == 1:
                self.given[version.id] = found.pop()

    def write(self, connection: sa.Connection) -> None:
        """Store the step given to each version.

        :param connection: Connection of the migration.
        :type connection: sa.Connection
        """
        if not self.given:
            return
        statement = (
            sa.update(VERSION_TABLE)
            .where(VERSION_TABLE.c.id == sa.bindparam(VERSION_KEY))
            .values(step_id=sa.bindparam(STEP_ID))
        )
        connection.execute(
            statement, [{VERSION_KEY: version_id, STEP_ID: step_id} for version_id, step_id in self.given.items()]
        )

    @staticmethod
    def _ran(steps: Sequence[RecipeStep], through_step_id: UUID | None) -> Sequence[RecipeStep]:
        """Give the steps of a recipe up to the step a run stopped at, whether they are on or off now.

        :param steps: The steps of the recipe in order.
        :type steps: Sequence[RecipeStep]
        :param through_step_id: The step the run stopped at, or None for a run of every step, as for one the recipe
                                does not hold.
        :type through_step_id: UUID | None
        :returns: The steps, in order.
        :rtype: Sequence[RecipeStep]
        """
        last = next((index for index, step in enumerate(steps) if step.step_id == through_step_id), len(steps))
        return steps[: last + 1]

    @staticmethod
    def _match(chain: Sequence[StoredVersion], steps: Sequence[RecipeStep]) -> list[UUID]:
        """Give the versions of a chain, the first first, the steps that made them, as far as the steps tell it.

        A chain of one version for each step that is on, each of its type, was made by those steps. Any other chain
        was made before a step was switched on or off, so each version takes the next step of its type in the order
        of the recipe, until a version finds none.

        :param chain: The versions of the chain, the first first.
        :type chain: Sequence[StoredVersion]
        :param steps: The steps of the recipe up to the step the run stopped at, on or off.
        :type steps: Sequence[RecipeStep]
        :returns: The step of each version from the first, as many as were found.
        :rtype: list[UUID]
        """
        enabled = [step for step in steps if step.enabled]
        kinds = [version.processor_key for version in chain]
        if kinds == [step.type_key for step in enabled]:
            return [step.step_id for step in enabled]

        matched: list[UUID] = []
        rest = iter(steps)
        for kind in kinds:
            step = next((step for step in rest if step.type_key == kind), None)
            if step is None:
                break
            matched.append(step.step_id)

        return matched

    def _chain(self, head_id: str) -> list[StoredVersion]:
        """Give the versions of the stage of a current version that made it, the first first.

        :param head_id: The current version.
        :type head_id: str
        :returns: The chain, empty for a version no step made.
        :rtype: list[StoredVersion]
        """
        chain: list[StoredVersion] = []
        cursor = self.versions.get(head_id)
        while cursor is not None and (not chain or cursor.stage == chain[-1].stage):
            chain.append(cursor)
            cursor = None if cursor.input_id is None else self.versions.get(cursor.input_id)
        return chain[::-1]

    def _depth(self, version: StoredVersion) -> int:
        """Count the versions of its own stage a version reads, which is the place of its step when it was made.

        :param version: The version.
        :type version: StoredVersion
        :returns: The count, from zero.
        :rtype: int
        """
        depth = 0
        cursor = self.versions.get(version.input_id or '')
        while cursor is not None and cursor.stage == version.stage:
            depth += 1
            cursor = None if cursor.input_id is None else self.versions.get(cursor.input_id)
        return depth

    def _at(self, recipe_id: UUID, place: int, processor_key: str) -> set[UUID]:
        """Give the step of a recipe that is on at a place and runs a processor.

        :param recipe_id: The recipe.
        :type recipe_id: UUID
        :param place: The place among the steps that are on.
        :type place: int
        :param processor_key: Key of the processor.
        :type processor_key: str
        :returns: The step, or none.
        :rtype: set[UUID]
        """
        enabled = [step for step in self.recipes.get(recipe_id, []) if step.enabled]
        if place >= len(enabled) or enabled[place].type_key != processor_key:
            return set()
        return {enabled[place].step_id}


def data_upgrades() -> None:
    """Give the versions of the book the steps that made them, where the recipes tell it, and log what was given."""
    connection = op.get_bind()
    steps = VersionSteps(connection)
    steps.follow_heads(connection)
    by_chain = len(steps.given)
    steps.place_the_rest(connection)
    steps.write(connection)

    # A book whose versions are all copies of its scans, which read no version and no step made, has nothing to tell
    if not steps.given and all(version.input_id is None for version in steps.versions.values()):
        return

    logger.warning(
        '%d of %d versions name their step, %d by the chain of a current version and %d by their place.',
        len(steps.given),
        len(steps.versions),
        by_chain,
        len(steps.given) - by_chain,
    )


def data_downgrades() -> None:
    """Log how many versions lose the step they name, which the earlier schema cannot hold, when any does."""
    connection = op.get_bind()
    named = connection.execute(
        sa.select(sa.func.count()).select_from(VERSION_TABLE).where(VERSION_TABLE.c.step_id.is_not(None))
    ).scalar_one()
    if named:
        logger.warning('%d versions lose the step they name.', named)
