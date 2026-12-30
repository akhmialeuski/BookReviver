"""Give the type of the page to Text size.

Margins kept the targets of the type in its parameters: the resolution of the book, the height of the letter and of
the line, whether a page keeps its type and how far it may change. Text size now owns them and chooses the factor of the
type, which Margins applies. The schema stays as it is, and the fields move in every place a step keeps its settings:
the parameters of the recipes and of the profiles, the settings a page changes, the values of the odd pages, the even
pages and the groups, and the changes of the history of the pages, so an undo finds each layer as its change left it.
A change that held the type and other fields too becomes two changes of one batch, one for each step, which one undo
takes back together.

A Geometry recipe whose Margins step has no Text size step before it gets one, which measures the type by the ink of the
block, as Margins did, and a Text size step that was off is turned on with that measure. Such a step leaves behind the
settings of the scan it held without effect, which the measure would apply and which would change the placement of the
book. A Text size step placed after Margins is put right before it. Text size measures in the frame of Select content,
so a box a page redrew on Margins, which the earlier release measured the type in, becomes the frame of the Select
content step that runs right before Text size, where the page has no frame of its own. The downgrade moves the fields
back to Margins and drops the measure from Text size. A Text size step that measured by the lines is turned off, which
is how the earlier release measured the type by the ink, and the steps the upgrade added stay in their recipes, off.
Both directions take the fields out of the parameters the recipes keep for the types a step had before, which the
release on the other side refuses. The downgrade takes back the frames the upgrade carried. Both directions log what
they changed.

Revision ID: 211af69e44cf
Revises: 905792d03dba
Create Date: 2026-12-24 21:49:27.714202
"""

import hashlib
import itertools
import json
import logging
import warnings
from collections import defaultdict
from datetime import UTC, datetime
from itertools import starmap
from typing import TYPE_CHECKING, Any, Final, NamedTuple
from uuid import uuid4

import advanced_alchemy.types.datetime
import advanced_alchemy.types.guid
import sqlalchemy as sa
from alembic import op
from fractional_indexing import generate_key_between

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence
    from uuid import UUID

__all__ = ('data_downgrades', 'data_upgrades', 'downgrade', 'schema_downgrades', 'schema_upgrades', 'upgrade')

# Revision identifiers, used by Alembic
revision: str = '211af69e44cf'
down_revision: str | Sequence[str] | None = '905792d03dba'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger(__name__)

GEOMETRY: Final = 'geometry'
MARGINS: Final = 'geometry.normalize'
TEXT_SIZE: Final = 'geometry.text_size'
SELECT_CONTENT: Final = 'geometry.crop'
# The editors of the box Margins places and of the frame of Select content, as an edit stores them, and the field of
# the editor and the length of the hash of an edit, which the application computes the same way
CONTENT_BOX_EDIT: Final = 'content-box'
FRAME_EDIT: Final = 'rect'
EDIT_KIND: Final = 'kind'
EDIT_HASH_LENGTH: Final = 16
# The parameters of the type that move from Margins to Text size
TYPE_FIELDS: Final = ('book_dpi', 'letter_height', 'keep_type', 'line_height', 'max_scale_change')
# What a Text size step that was off held without effect, and the measure by the lines would apply
DORMANT_FIELDS: Final = ('source_dpi', 'max_note_reduction')
# The measure of Text size, and the one by the ink of the block that Margins made
METHOD: Final = 'method'
BY_THE_LINES: Final = 'lines'
# The layer of the settings in the history of a page, the one that holds the fields of the type, and the scope of the
# changes of one page
SETTINGS: Final = 'settings'
PAGES_SCOPE: Final = 'pages'
# The keys of a step in the JSON list of a profile
PROCESSOR_KEY: Final = 'processor_key'
PARAMS: Final = 'params'
ENABLED: Final = 'enabled'
STEP_ID: Final = 'step_id'

_GUID: Final = advanced_alchemy.types.guid.GUID(length=16)
_MOMENT: Final = advanced_alchemy.types.datetime.DateTimeUTC(timezone=True)


class Place(NamedTuple):
    """The place of a step in a recipe of the Geometry stage, with the type of the step.

    :ivar recipe_id: The recipe.
    :ivar step_id: The step.
    :ivar order_key: The fractional key that orders the steps of the recipe.
    :ivar enabled: Whether the step runs in the recipe.
    :ivar type_key: Key of the processor of the step.
    """

    recipe_id: UUID
    step_id: UUID
    order_key: str
    enabled: bool
    type_key: str


class Layer(NamedTuple):
    """One row of a layer of values of a step: what a page, a part of the book or a group gives it.

    :ivar owner: The page, the part or the group, as the column that tells the rows apart holds it, whose type is
                 that of the column.
    :ivar step_id: The step.
    :ivar params: The fields the row gives the step.
    """

    owner: Any
    step_id: UUID
    params: dict[str, Any]


# The tables as the data moves read and write them, typed so identifiers, times and JSON convert
RECIPES: Final = sa.table('recipes', sa.column('id', _GUID), sa.column('stage', sa.String()))
STEPS: Final = sa.table(
    'steps',
    sa.column('id', _GUID),
    sa.column('stage', sa.String()),
    sa.column('type_key', sa.String()),
    sa.column('origin_step_id', _GUID),
    sa.column('created_at', _MOMENT),
    sa.column('removed_at', _MOMENT),
)
PLACES: Final = sa.table(
    'recipe_steps',
    sa.column('recipe_id', _GUID),
    sa.column('step_id', _GUID),
    sa.column('stage', sa.String()),
    sa.column('order_key', sa.String()),
    sa.column('enabled', sa.Boolean()),
)
STEP_PARAMS: Final = sa.table(
    'recipe_step_params',
    sa.column('recipe_id', _GUID),
    sa.column('step_id', _GUID),
    sa.column('type_key', sa.String()),
    sa.column('params', sa.JSON()),
)
RECORDS: Final = sa.table(
    'page_stages', sa.column('page_id', _GUID), sa.column('stage', sa.String()), sa.column('recipe_id', _GUID)
)
PAGE_STATES: Final = sa.table(
    'page_step_states',
    sa.column('page_id', _GUID),
    sa.column('stage', sa.String()),
    sa.column('step_id', _GUID),
    sa.column('type_key', sa.String()),
    sa.column('params', sa.JSON()),
    sa.column('kind', sa.String()),
    sa.column('geometry', sa.JSON()),
    sa.column('mask_key', sa.String()),
    sa.column('edit_hash', sa.String()),
    sa.column('edit_saved_at', _MOMENT),
    sa.column('updated_at', _MOMENT),
)
STEP_VALUES: Final = sa.table(
    'step_values',
    sa.column('step_id', _GUID),
    sa.column('type_key', sa.String()),
    sa.column('scope', sa.String()),
    sa.column('stage', sa.String()),
    sa.column('params', sa.JSON()),
    sa.column('updated_at', _MOMENT),
)
GROUP_VALUES: Final = sa.table(
    'group_values',
    sa.column('step_id', _GUID),
    sa.column('type_key', sa.String()),
    sa.column('group_id', sa.Integer()),
    sa.column('stage', sa.String()),
    sa.column('params', sa.JSON()),
    sa.column('updated_at', _MOMENT),
)
PROFILES: Final = sa.table(
    'recipe_profiles', sa.column('id', _GUID), sa.column('stage', sa.String()), sa.column('steps', sa.JSON())
)
CHANGES: Final = sa.table(
    'step_changes',
    sa.column('id', _GUID),
    sa.column('stage', sa.String()),
    sa.column('step_id', _GUID),
    sa.column('type_key', sa.String()),
    sa.column('layer', sa.String()),
    sa.column('scope', sa.String()),
    sa.column('group_id', sa.Integer()),
    sa.column('before', sa.JSON()),
    sa.column('after', sa.JSON()),
    sa.column('source', sa.String()),
    sa.column('batch_id', _GUID),
    sa.column('undoes_id', _GUID),
    sa.column('created_at', _MOMENT),
)
HISTORY: Final = sa.table(
    'page_history', sa.column('page_id', _GUID), sa.column('sequence', sa.Integer()), sa.column('change_id', _GUID)
)
# The column that tells the rows of a layer of values apart, besides the step and its type
LAYERS: Final = ((STEP_VALUES, 'scope'), (GROUP_VALUES, 'group_id'))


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
    """Leave the schema as it is, since only the parameters move."""


def schema_downgrades() -> None:
    """Leave the schema as it is, since only the parameters move back."""


def data_upgrades() -> None:
    """Move the fields of the type from Margins to Text size, adding the Text size step a recipe lacks."""
    move = TypeMove(op.get_bind(), source=MARGINS, target=TEXT_SIZE)
    dormant = move.off_everywhere(TEXT_SIZE)

    pairs = move.recipes_up()
    move.strip(MARGINS, TYPE_FIELDS)
    move.layers(pairs)
    move.history(pairs)

    move.forget(dormant, DORMANT_FIELDS)

    for profile_id, steps in move.profiles():
        move.save_profile(profile_id, profile_up(steps))

    framed = FrameCarry(op.get_bind()).up(move.places())
    logger.info(
        'Gave the type of the page to Text size in %d recipes and %d boxes to Select content', len(pairs), framed
    )


def data_downgrades() -> None:
    """Move the fields of the type back to Margins, and drop the measure of Text size."""
    move = TypeMove(op.get_bind(), source=TEXT_SIZE, target=MARGINS)
    pairs = move.recipes_down()
    move.strip(TEXT_SIZE, (*TYPE_FIELDS, METHOD))
    move.layers(pairs)
    move.history(pairs)

    for profile_id, steps in move.profiles():
        move.save_profile(profile_id, profile_down(steps))

    framed = FrameCarry(op.get_bind()).down()
    logger.info('Gave the type of the page back to Margins in %d recipes and took %d frames back', len(pairs), framed)


def split(params: dict[str, Any], names: Iterable[str]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Take some fields out of parameters.

    :param params: The parameters.
    :type params: dict[str, Any]
    :param names: The names of the fields to take out.
    :type names: Iterable[str]
    :returns: The parameters without the fields, and the fields.
    :rtype: tuple[dict[str, Any], dict[str, Any]]
    """
    taken = {name: params[name] for name in names if name in params}
    return {name: value for name, value in params.items() if name not in taken}, taken


def profile_up(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Move the fields of the type of a Geometry profile into its Text size step, adding the step it lacks.

    :param steps: The steps of the profile as its JSON list holds them.
    :type steps: list[dict[str, Any]]
    :returns: The steps with the fields moved, and a Text size step right before Margins where there was none.
    :rtype: list[dict[str, Any]]
    """
    keys = [step.get(PROCESSOR_KEY) for step in steps]
    if MARGINS not in keys:
        return steps

    margins = keys.index(MARGINS)
    kept, moved = split(dict(steps[margins].get(PARAMS, {})), TYPE_FIELDS)
    result = [dict(step) for step in steps]
    result[margins] = {**result[margins], PARAMS: kept}

    if TEXT_SIZE not in keys:
        added = {
            PROCESSOR_KEY: TEXT_SIZE,
            PARAMS: {METHOD: BY_THE_LINES, **moved},
            ENABLED: steps[margins].get(ENABLED, True),
            STEP_ID: str(uuid4()),
        }
        return [*result[:margins], added, *result[margins:]]

    text = keys.index(TEXT_SIZE)
    params = {**result[text].get(PARAMS, {}), **moved}
    if result[text].get(ENABLED) is False:
        params, _ = split(params, DORMANT_FIELDS)
        params[METHOD] = BY_THE_LINES

    # The measure runs where either step ran, since Margins applied the factor the type gave
    on = result[text].get(ENABLED, True) or steps[margins].get(ENABLED, True)
    measure = {**result[text], PARAMS: params, ENABLED: on}
    others = [step for index, step in enumerate(result) if index != text]
    place = others.index(result[margins])
    return [*others[:place], measure, *others[place:]]


def profile_down(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Move the fields of the type of a Geometry profile back into its Margins step, and drop the measure.

    :param steps: The steps of the profile as its JSON list holds them.
    :type steps: list[dict[str, Any]]
    :returns: The steps with the fields moved back.
    :rtype: list[dict[str, Any]]
    """
    keys = [step.get(PROCESSOR_KEY) for step in steps]
    if TEXT_SIZE not in keys:
        return steps

    text = keys.index(TEXT_SIZE)
    kept, moved = split(dict(steps[text].get(PARAMS, {})), TYPE_FIELDS)
    by_the_lines = kept.pop(METHOD, None) == BY_THE_LINES

    result = [dict(step) for step in steps]
    result[text] = {**result[text], PARAMS: kept}
    if by_the_lines:
        result[text][ENABLED] = False

    if MARGINS in keys:
        margins = keys.index(MARGINS)
        result[margins] = {**result[margins], PARAMS: {**result[margins].get(PARAMS, {}), **moved}}

    return result


class TypeMove:
    """Moves the fields of the type between the two steps of every Geometry recipe of one book, in one direction.

    :ivar source: Key of the processor whose step gives the fields up.
    :ivar target: Key of the processor whose step takes them.
    """

    def __init__(self, connection: sa.Connection, *, source: str, target: str) -> None:
        """Work in the transaction of the migration.

        :param connection: Connection of the migration.
        :type connection: sa.Connection
        :param source: Key of the processor whose step gives the fields up.
        :type source: str
        :param target: Key of the processor whose step takes them.
        :type target: str
        """
        self._connection = connection
        self.source = source
        self.target = target
        self._now = datetime.now(UTC)
        self._added: dict[UUID, UUID] = {}

    def recipes_up(self) -> dict[tuple[UUID, UUID], UUID]:
        """Move the fields of every Geometry recipe from Margins to its Text size step, adding the step it lacks.

        :returns: The Text size step of each recipe and Margins step it holds.
        :rtype: dict[tuple[UUID, UUID], UUID]
        """
        pairs: dict[tuple[UUID, UUID], UUID] = {}
        for recipe_id, places in self.places().items():
            margins = next((place for place in places if place.type_key == MARGINS), None)
            if margins is None:
                continue

            moved = self._take(recipe_id, margins.step_id, MARGINS, TYPE_FIELDS)
            text = next((place for place in places if place.type_key == TEXT_SIZE), None)

            if text is None:
                text_id = self._add_text_size(recipe_id, places, margins)
                self._insert_params(recipe_id, text_id, {METHOD: BY_THE_LINES, **moved})
            else:
                text_id = text.step_id
                self._place_before(recipe_id, places, text, margins)
                if not text.enabled:
                    self._take(recipe_id, text_id, TEXT_SIZE, DORMANT_FIELDS)
                extra = {} if text.enabled else {METHOD: BY_THE_LINES}
                self._give(recipe_id, text_id, TEXT_SIZE, {**moved, **extra})

                # A step that was off takes over the measure only where Margins ran and applied the factor
                if not text.enabled and margins.enabled:
                    self._switch(recipe_id, text_id, enabled=True)

            pairs[recipe_id, margins.step_id] = text_id

        return pairs

    def recipes_down(self) -> dict[tuple[UUID, UUID], UUID]:
        """Move the fields of every Geometry recipe from its Text size step back to Margins, dropping the measure.

        :returns: The Margins step of each recipe and Text size step it holds.
        :rtype: dict[tuple[UUID, UUID], UUID]
        """
        pairs: dict[tuple[UUID, UUID], UUID] = {}
        for recipe_id, places in self.places().items():
            text = next((place for place in places if place.type_key == TEXT_SIZE), None)
            if text is None:
                continue

            moved = self._take(recipe_id, text.step_id, TEXT_SIZE, (*TYPE_FIELDS, METHOD))
            if moved.pop(METHOD, None) == BY_THE_LINES:
                self._switch(recipe_id, text.step_id, enabled=False)

            margins = next((place for place in places if place.type_key == MARGINS), None)
            if margins is not None:
                self._give(recipe_id, margins.step_id, MARGINS, moved)
                pairs[recipe_id, text.step_id] = margins.step_id

        return pairs

    def layers(self, pairs: dict[tuple[UUID, UUID], UUID]) -> None:
        """Move the fields the pages, the odd and even pages and the groups give the step that gives them up.

        A page takes the step of the recipe its record of the stage names, and a value of a part of the book goes to
        the step of every recipe that holds the step it was given for.

        :param pairs: The step that takes the fields, by recipe and by the step that gives them up.
        :type pairs: dict[tuple[UUID, UUID], UUID]
        """
        takers = Takers(self._connection, pairs)

        for row in self._rows(PAGE_STATES, 'page_id'):
            self._move_row(PAGE_STATES, row, 'page_id', takers.of_page(row.owner, row.step_id))

        for table, column in LAYERS:
            for row in self._rows(table, column):
                self._move_row(table, row, column, takers.of_step(row.step_id))

    def history(self, pairs: dict[tuple[UUID, UUID], UUID]) -> None:
        """Move the fields of the type in the changes of the settings that the history of the pages keeps.

        A change that held only fields of the type goes to the step that takes them. A change that held other fields
        too keeps them, and a change of the step that takes the fields joins it in one batch and in the history of each
        page it reached, right after it, so one undo takes both back. An undo of a change names the change that took
        the fields of the type of that change.

        :param pairs: The step that takes the fields, by recipe and by the step that gives them up.
        :type pairs: dict[tuple[UUID, UUID], UUID]
        """
        split_history = HistorySplit(self._connection, Takers(self._connection, pairs), self)
        columns = CHANGES.c
        query = (
            sa.select(CHANGES)
            .where(columns.stage == GEOMETRY, columns.type_key == self.source, columns.layer == SETTINGS)
            .order_by(columns.created_at)
        )

        for row in self._connection.execute(query).all():
            split_history.split(row)

        split_history.write()

    def off_everywhere(self, type_key: str) -> set[UUID]:
        """Find the steps of a type that are off in every Geometry recipe that holds them.

        :param type_key: The type.
        :type type_key: str
        :returns: The steps.
        :rtype: set[UUID]
        """
        held: dict[UUID, bool] = {}
        for places in self.places().values():
            for place in places:
                if place.type_key == type_key:
                    held[place.step_id] = held.get(place.step_id, False) or place.enabled

        return {step_id for step_id, enabled in held.items() if not enabled}

    def forget(self, step_ids: set[UUID], names: Iterable[str]) -> None:
        """Take fields out of what the pages, the parts, the groups and the history give steps of the target type.

        :param step_ids: The steps, each of the type of the target.
        :type step_ids: set[UUID]
        :param names: The names of the fields.
        :type names: Iterable[str]
        """
        names = tuple(names)
        for table, column in ((PAGE_STATES, 'page_id'), *LAYERS):
            for row in self._rows(table, column, type_key=self.target):
                kept, taken = split(dict(row.params), names)
                if row.step_id in step_ids and taken:
                    key = self._layer_key(table, column, row.owner, row.step_id, self.target)
                    self._connection.execute(sa.update(table).where(*key).values(params=kept, updated_at=self._now))

        columns = CHANGES.c
        query = sa.select(columns.id, columns.before, columns.after).where(
            columns.stage == GEOMETRY,
            columns.type_key == self.target,
            columns.layer == SETTINGS,
            columns.step_id.in_(step_ids),
        )

        for change_id, before, after in self._connection.execute(query).all():
            values = {
                'before': split(dict(before or {}), names)[0] or None,
                'after': split(dict(after or {}), names)[0] or None,
            }
            self._connection.execute(sa.update(CHANGES).where(columns.id == change_id).values(values))

        logger.info('Left behind %s of %d Text size steps that were off', ', '.join(names), len(step_ids))

    def names(self) -> tuple[str, ...]:
        """Name the fields the step that gives them up loses, the measure of Text size among them on the way down.

        :returns: The names.
        :rtype: tuple[str, ...]
        """
        return TYPE_FIELDS if self.source == MARGINS else (*TYPE_FIELDS, METHOD)

    def profiles(self) -> list[tuple[UUID, list[dict[str, Any]]]]:
        """Read the steps of every Geometry profile of the book.

        :returns: The identifier and the steps of each profile.
        :rtype: list[tuple[UUID, list[dict[str, Any]]]]
        """
        query = sa.select(PROFILES.c.id, PROFILES.c.steps).where(PROFILES.c.stage == GEOMETRY)
        return [(row.id, list(row.steps)) for row in self._connection.execute(query)]

    def save_profile(self, profile_id: UUID, steps: list[dict[str, Any]]) -> None:
        """Store the steps of a profile.

        :param profile_id: The profile.
        :type profile_id: UUID
        :param steps: Its steps.
        :type steps: list[dict[str, Any]]
        """
        self._connection.execute(sa.update(PROFILES).where(PROFILES.c.id == profile_id).values(steps=steps))

    def places(self) -> dict[UUID, list[Place]]:
        """Read the steps of every Geometry recipe in their order, with the type of each.

        :returns: The places of the steps of each recipe, by recipe.
        :rtype: dict[UUID, list[Place]]
        """
        query = (
            sa.select(PLACES.c.recipe_id, PLACES.c.step_id, PLACES.c.order_key, PLACES.c.enabled, STEPS.c.type_key)
            .join(STEPS, sa.and_(STEPS.c.id == PLACES.c.step_id, STEPS.c.stage == PLACES.c.stage))
            .join(RECIPES, RECIPES.c.id == PLACES.c.recipe_id)
            .where(RECIPES.c.stage == GEOMETRY)
            .order_by(PLACES.c.recipe_id, PLACES.c.order_key)
        )
        places: dict[UUID, list[Place]] = defaultdict(list)
        for row in self._connection.execute(query):
            places[row.recipe_id].append(Place(*row))
        return places

    def strip(self, type_key: str, names: Iterable[str]) -> None:
        """Take fields out of every row of parameters of a type, also of the steps that have another type now.

        A recipe keeps the parameters of each type a step has had, so the step finds them again when it is given that
        type back, and the release on the other side of the revision refuses the fields its step of the type lacks.

        :param type_key: The type.
        :type type_key: str
        :param names: The names of the fields.
        :type names: Iterable[str]
        """
        names = tuple(names)
        columns = STEP_PARAMS.c
        query = sa.select(columns.recipe_id, columns.step_id, columns.params).where(columns.type_key == type_key)
        for recipe_id, step_id, params in self._connection.execute(query).all():
            kept, taken = split(dict(params), names)
            if taken:
                update = sa.update(STEP_PARAMS).where(*self._params_key(recipe_id, step_id, type_key))
                self._connection.execute(update.values(params=kept))

    def _switch(self, recipe_id: UUID, step_id: UUID, *, enabled: bool) -> None:
        """Turn a step of a recipe on or off.

        :param recipe_id: The recipe.
        :type recipe_id: UUID
        :param step_id: The step.
        :type step_id: UUID
        :param enabled: Whether the step runs.
        :type enabled: bool
        """
        places = PLACES.c
        switch = sa.update(PLACES).where(places.recipe_id == recipe_id, places.step_id == step_id)
        self._connection.execute(switch.values(enabled=enabled))

    def _params_of(self, recipe_id: UUID, step_id: UUID, type_key: str) -> dict[str, Any] | None:
        """Read the parameters a recipe gives a step of a type.

        :param recipe_id: The recipe.
        :type recipe_id: UUID
        :param step_id: The step.
        :type step_id: UUID
        :param type_key: The type of the step.
        :type type_key: str
        :returns: The parameters, or None when the recipe keeps none for the type.
        :rtype: dict[str, Any] | None
        """
        query = sa.select(STEP_PARAMS.c.params).where(*self._params_key(recipe_id, step_id, type_key))
        found = self._connection.execute(query).scalar_one_or_none()
        return None if found is None else dict(found)

    @staticmethod
    def _params_key(recipe_id: UUID, step_id: UUID, type_key: str) -> tuple[sa.ColumnElement[bool], ...]:
        """Name the row of the parameters a recipe gives a step of a type.

        :param recipe_id: The recipe.
        :type recipe_id: UUID
        :param step_id: The step.
        :type step_id: UUID
        :param type_key: The type of the step.
        :type type_key: str
        :returns: The conditions on the row.
        :rtype: tuple[sa.ColumnElement[bool], ...]
        """
        columns = STEP_PARAMS.c
        return columns.recipe_id == recipe_id, columns.step_id == step_id, columns.type_key == type_key

    def _take(self, recipe_id: UUID, step_id: UUID, type_key: str, names: Iterable[str]) -> dict[str, Any]:
        """Take fields out of the parameters a recipe gives a step.

        :param recipe_id: The recipe.
        :type recipe_id: UUID
        :param step_id: The step.
        :type step_id: UUID
        :param type_key: The type of the step.
        :type type_key: str
        :param names: The names of the fields.
        :type names: Iterable[str]
        :returns: The fields that were taken.
        :rtype: dict[str, Any]
        """
        params = self._params_of(recipe_id, step_id, type_key)
        if params is None:
            return {}
        kept, taken = split(params, names)
        if taken:
            update = sa.update(STEP_PARAMS).where(*self._params_key(recipe_id, step_id, type_key)).values(params=kept)
            self._connection.execute(update)
        return taken

    def _give(self, recipe_id: UUID, step_id: UUID, type_key: str, fields: dict[str, Any]) -> None:
        """Lay fields over the parameters a recipe gives a step.

        :param recipe_id: The recipe.
        :type recipe_id: UUID
        :param step_id: The step.
        :type step_id: UUID
        :param type_key: The type of the step.
        :type type_key: str
        :param fields: The fields.
        :type fields: dict[str, Any]
        """
        if not fields:
            return
        params = self._params_of(recipe_id, step_id, type_key)
        if params is None:
            self._insert_params(recipe_id, step_id, fields, type_key)
            return
        update = sa.update(STEP_PARAMS).where(*self._params_key(recipe_id, step_id, type_key))
        self._connection.execute(update.values(params={**params, **fields}))

    def _insert_params(self, recipe_id: UUID, step_id: UUID, params: dict[str, Any], type_key: str = TEXT_SIZE) -> None:
        """Store the parameters a recipe gives a step of a type.

        :param recipe_id: The recipe.
        :type recipe_id: UUID
        :param step_id: The step.
        :type step_id: UUID
        :param params: The parameters.
        :type params: dict[str, Any]
        :param type_key: The type of the step.
        :type type_key: str
        """
        row = {'recipe_id': recipe_id, 'step_id': step_id, 'type_key': type_key, 'params': params}
        self._connection.execute(sa.insert(STEP_PARAMS).values(row))

    def _add_text_size(self, recipe_id: UUID, places: Sequence[Place], margins: Place) -> UUID:
        """Add a Text size step to a recipe, right before its Margins step.

        The recipes that hold one Margins step share the Text size step added before it, as they share Margins.

        :param recipe_id: The recipe.
        :type recipe_id: UUID
        :param places: The places of the steps of the recipe in their order.
        :type places: Sequence[Place]
        :param margins: The place of Margins.
        :type margins: Place
        :returns: The identifier of the step.
        :rtype: UUID
        """
        step_id = self._added.get(margins.step_id)
        if step_id is None:
            step_id = self._added[margins.step_id] = uuid4()
            step = {'id': step_id, 'stage': GEOMETRY, 'type_key': TEXT_SIZE, 'created_at': self._now}
            self._connection.execute(sa.insert(STEPS).values(step))

        place = {
            'recipe_id': recipe_id,
            'step_id': step_id,
            'stage': GEOMETRY,
            'order_key': self._key_before(places, margins),
            'enabled': margins.enabled,
        }

        self._connection.execute(sa.insert(PLACES).values(place))
        return step_id

    def _place_before(self, recipe_id: UUID, places: Sequence[Place], text: Place, margins: Place) -> None:
        """Put the Text size step of a recipe right before Margins unless it stands there already.

        The earlier release measured the type on the image Margins read, so a step that stood anywhere else, such as
        one that was off before Deskew, measures the same image once it stands right before Margins.

        :param recipe_id: The recipe.
        :type recipe_id: UUID
        :param places: The places of the steps of the recipe in their order.
        :type places: Sequence[Place]
        :param text: The place of Text size.
        :type text: Place
        :param margins: The place of Margins.
        :type margins: Place
        """
        index = next(index for index, place in enumerate(places) if place.step_id == margins.step_id)
        if index and places[index - 1].step_id == text.step_id:
            return

        others = [place for place in places if place.step_id != text.step_id]
        key = self._key_before(others, margins)

        places_c = PLACES.c
        move = sa.update(PLACES).where(places_c.recipe_id == recipe_id, places_c.step_id == text.step_id)
        self._connection.execute(move.values(order_key=key))

        logger.info('Put the Text size step of recipe %s before its Margins step', recipe_id)

    @staticmethod
    def _key_before(places: Sequence[Place], margins: Place) -> str:
        """Give an order key between Margins and the step before it.

        :param places: The places of the steps of the recipe in their order.
        :type places: Sequence[Place]
        :param margins: The place of Margins.
        :type margins: Place
        :returns: The order key.
        :rtype: str
        """
        index = next(index for index, place in enumerate(places) if place.step_id == margins.step_id)
        before = places[index - 1].order_key if index else None
        return generate_key_between(before, margins.order_key)

    def _rows(self, table: sa.TableClause, column: str, *, type_key: str | None = None) -> list[Layer]:
        """Read the rows of a layer that the steps of a type have in the Geometry stage.

        :param table: The table of the layer.
        :type table: sa.TableClause
        :param column: The column that tells its rows apart besides the step.
        :type column: str
        :param type_key: The type, or None for the type of the step that gives the fields up.
        :type type_key: str | None
        :returns: The rows.
        :rtype: list[Layer]
        """
        columns = table.c
        query = sa.select(columns[column], columns.step_id, columns.params).where(
            columns.stage == GEOMETRY, columns.type_key == (type_key or self.source)
        )
        return list(starmap(Layer, self._connection.execute(query)))

    def _move_row(self, table: sa.TableClause, row: Layer, column: str, targets: Iterable[UUID]) -> None:
        """Move the fields of the type of one row of a layer to the rows of the steps that take them.

        :param table: The table of the layer.
        :type table: sa.TableClause
        :param row: The row of the step that gives the fields up.
        :type row: Layer
        :param column: The column that tells the rows apart besides the step.
        :type column: str
        :param targets: The steps that take the fields.
        :type targets: Iterable[UUID]
        """
        params = dict(row.params)
        kept, moved = split(params, self.names())
        moved.pop(METHOD, None)
        if len(kept) == len(params):
            return

        owner = row.owner
        source = self._layer_key(table, column, owner, row.step_id, self.source)
        self._connection.execute(sa.update(table).where(*source).values(params=kept, updated_at=self._now))

        for target_id in targets:
            target = self._layer_key(table, column, owner, target_id, self.target)
            found = self._connection.execute(sa.select(table.c.params).where(*target)).first()

            if found is None:
                values = {column: owner, 'step_id': target_id, 'type_key': self.target, 'stage': GEOMETRY}
                self._connection.execute(sa.insert(table).values({**values, 'params': moved, 'updated_at': self._now}))
            else:
                merged = {**(found.params or {}), **moved}
                self._connection.execute(sa.update(table).where(*target).values(params=merged, updated_at=self._now))

    @staticmethod
    def _layer_key(
        table: sa.TableClause, column: str, owner: Any, step_id: UUID, type_key: str
    ) -> tuple[sa.ColumnElement[bool], ...]:
        """Name the row of a layer that a page, a part of the book or a group keeps for a step of a type.

        :param table: The table of the layer.
        :type table: sa.TableClause
        :param column: The column that tells the rows apart besides the step.
        :type column: str
        :param owner: The value of that column.
        :type owner: Any
        :param step_id: The step.
        :type step_id: UUID
        :param type_key: The type of the step.
        :type type_key: str
        :returns: The conditions on the row.
        :rtype: tuple[sa.ColumnElement[bool], ...]
        """
        columns = table.c
        return (
            columns[column] == owner,
            columns.step_id == step_id,
            columns.type_key == type_key,
            columns.stage == GEOMETRY,
        )


class FrameCarry:
    """Carries the boxes the pages redrew on Margins to the Select content step that now frames the measure of the type.

    The earlier release measured the type inside the box Margins placed, so a box the user redrew also set the type of
    the page. Text size now measures before Margins, in the frame of Select content, so a page whose recipe runs Select
    content right before Text size gets the box as its frame, unless it has a frame of its own. Neither step changes the
    image, so the coordinates agree. The downgrade takes back each frame that is still the box the upgrade carried.
    """

    def __init__(self, connection: sa.Connection) -> None:
        """Work in the transaction of the migration.

        :param connection: Connection of the migration.
        :type connection: sa.Connection
        """
        self._connection = connection
        self._now = datetime.now(UTC)

    def up(self, places: dict[UUID, list[Place]]) -> int:
        """Give the box of every page whose recipe runs Select content right before Text size to that step.

        :param places: The steps of every Geometry recipe in their order, after the type moved.
        :type places: dict[UUID, list[Place]]
        :returns: How many frames the pages got.
        :rtype: int
        """
        framing = self._framing(places)
        query = sa.select(RECORDS.c.page_id, RECORDS.c.recipe_id).where(RECORDS.c.stage == GEOMETRY)
        recipes: dict[UUID, UUID] = dict(self._connection.execute(query).all())
        carried = 0

        for box in self._edits(MARGINS, CONTENT_BOX_EDIT):
            steps = framing.get(recipes.get(box.page_id))
            if steps is None or steps[1] != box.step_id:
                continue

            key = self._key(box.page_id, steps[0])
            found = self._connection.execute(sa.select(PAGE_STATES.c.kind).where(*key)).first()
            if found is not None and found.kind is not None:
                continue

            frame = {
                'kind': FRAME_EDIT,
                'geometry': box.geometry,
                'mask_key': None,
                'edit_hash': frame_hash(box.geometry),
                'edit_saved_at': box.edit_saved_at,
                'updated_at': self._now,
            }

            if found is None:
                owner = {'page_id': box.page_id, 'stage': GEOMETRY, 'step_id': steps[0], 'type_key': SELECT_CONTENT}
                self._connection.execute(sa.insert(PAGE_STATES).values({**owner, 'params': {}, **frame}))
            else:
                self._connection.execute(sa.update(PAGE_STATES).where(*key).values(frame))

            carried += 1

        return carried

    def down(self) -> int:
        """Take back every frame of Select content that is still the box of Margins of its page as the upgrade gave it.

        :returns: How many frames were taken back.
        :rtype: int
        """
        boxes = {box.page_id: box.geometry for box in self._edits(MARGINS, CONTENT_BOX_EDIT)}
        taken = 0

        for frame in self._edits(SELECT_CONTENT, FRAME_EDIT):
            if boxes.get(frame.page_id) != frame.geometry or frame.edit_hash != frame_hash(frame.geometry):
                continue

            none = {'kind': None, 'geometry': None, 'mask_key': None, 'edit_hash': None, 'edit_saved_at': None}
            key = self._key(frame.page_id, frame.step_id)
            self._connection.execute(sa.update(PAGE_STATES).where(*key).values({**none, 'updated_at': self._now}))
            taken += 1

        return taken

    @staticmethod
    def _framing(places: dict[UUID, list[Place]]) -> dict[UUID | None, tuple[UUID, UUID]]:
        """Find the recipes that run Select content right before Text size, with that step and their Margins step.

        :param places: The steps of every Geometry recipe in their order.
        :type places: dict[UUID, list[Place]]
        :returns: The Select content step and the Margins step, by recipe.
        :rtype: dict[UUID | None, tuple[UUID, UUID]]
        """
        framing: dict[UUID | None, tuple[UUID, UUID]] = {}
        for recipe_id, steps in places.items():
            margins = next((place for place in steps if place.type_key == MARGINS), None)
            for before, place in itertools.pairwise(steps):
                if place.type_key == TEXT_SIZE and before.type_key == SELECT_CONTENT and before.enabled and margins:
                    framing[recipe_id] = (before.step_id, margins.step_id)

        return framing

    def _edits(self, type_key: str, kind: str) -> list[sa.Row[Any]]:
        """Read the edits of one editor that the pages keep for the Geometry steps of a type.

        :param type_key: The type of the steps.
        :type type_key: str
        :param kind: The editor.
        :type kind: str
        :returns: The rows of the edits.
        :rtype: list[sa.Row[Any]]
        """
        columns = PAGE_STATES.c
        query = sa.select(PAGE_STATES).where(
            columns.stage == GEOMETRY, columns.type_key == type_key, columns.kind == kind
        )
        return list(self._connection.execute(query).all())

    @staticmethod
    def _key(page_id: UUID, step_id: UUID) -> tuple[sa.ColumnElement[bool], ...]:
        """Name the row a page keeps for a Select content step.

        :param page_id: The page.
        :type page_id: UUID
        :param step_id: The step.
        :type step_id: UUID
        :returns: The conditions on the row.
        :rtype: tuple[sa.ColumnElement[bool], ...]
        """
        columns = PAGE_STATES.c
        return (
            columns.page_id == page_id,
            columns.stage == GEOMETRY,
            columns.step_id == step_id,
            columns.type_key == SELECT_CONTENT,
        )


def frame_hash(geometry: dict[str, Any]) -> str:
    """Hash a frame as the application hashes an edit without a mask: its shape and editor in canonical JSON.

    :param geometry: The rectangle of the frame.
    :type geometry: dict[str, Any]
    :returns: The hash cut to the length of the identifier of a version.
    :rtype: str
    """
    text = json.dumps([{EDIT_KIND: FRAME_EDIT, **geometry}, None], sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(text.encode()).hexdigest()[:EDIT_HASH_LENGTH]


class Takers:
    """The steps that take the fields of the type, for a page and for the step that gives them up."""

    def __init__(self, connection: sa.Connection, pairs: dict[tuple[UUID, UUID], UUID]) -> None:
        """Read the recipe of the Geometry stage of every page.

        :param connection: Connection of the migration.
        :type connection: sa.Connection
        :param pairs: The step that takes the fields, by recipe and by the step that gives them up.
        :type pairs: dict[tuple[UUID, UUID], UUID]
        """
        self._pairs = pairs
        self._by_step: dict[UUID, set[UUID]] = defaultdict(set)
        for (_, step_id), target_id in pairs.items():
            self._by_step[step_id].add(target_id)

        query = sa.select(RECORDS.c.page_id, RECORDS.c.recipe_id).where(RECORDS.c.stage == GEOMETRY)
        self._recipes: dict[UUID, UUID] = dict(connection.execute(query).all())

    def of_step(self, step_id: UUID) -> set[UUID]:
        """Give the steps that take the fields of a step in any recipe that holds it.

        :param step_id: The step that gives the fields up.
        :type step_id: UUID
        :returns: The steps that take them.
        :rtype: set[UUID]
        """
        return set(self._by_step.get(step_id, set()))

    def of_page(self, page_id: UUID, step_id: UUID) -> set[UUID]:
        """Give the step that takes the fields of a step in the recipe of a page, or every one without a recipe.

        :param page_id: The page.
        :type page_id: UUID
        :param step_id: The step that gives the fields up.
        :type step_id: UUID
        :returns: The steps that take them.
        :rtype: set[UUID]
        """
        recipe_id = self._recipes.get(page_id)
        chosen = None if recipe_id is None else self._pairs.get((recipe_id, step_id))
        return {chosen} if chosen is not None else self.of_step(step_id)


class HistorySplit:
    """The changes of the history that move the fields of the type, and the history of every page they reached."""

    def __init__(self, connection: sa.Connection, takers: Takers, move: TypeMove) -> None:
        """Read which pages every change reached.

        :param connection: Connection of the migration.
        :type connection: sa.Connection
        :param takers: The steps that take the fields.
        :type takers: Takers
        :param move: The move of the fields, which names them and the types on both sides.
        :type move: TypeMove
        """
        self._connection = connection
        self._takers = takers
        self._move = move
        self._reached: dict[UUID, list[UUID]] = defaultdict(list)
        for page_id, change_id in connection.execute(sa.select(HISTORY.c.page_id, HISTORY.c.change_id)):
            self._reached[change_id].append(page_id)

        # The change that holds the fields of the type of a change for each step that takes them, and the twins
        self._holders: dict[UUID, dict[UUID, UUID]] = {}
        # The step a change of one page gave the fields up from, and None for a change of a part of the book
        self._origins: dict[UUID, UUID | None] = {}
        self._twins: list[dict[str, Any]] = []
        self._undoing: dict[UUID, UUID] = {}

    def split(self, row: sa.Row[Any]) -> None:
        """Move the fields of the type of one change, to the change itself or to the twins of it.

        :param row: The change, a change of the settings of a step that gives the fields up.
        :type row: sa.Row[Any]
        """
        before, type_before = split(dict(row.before or {}), self._move.names())
        after, type_after = split(dict(row.after or {}), self._move.names())
        if not (type_before or type_after):
            return

        type_before.pop(METHOD, None)
        type_after.pop(METHOD, None)
        targets = sorted(self._targets(row))
        values: dict[str, Any] = {'before': before or None, 'after': after or None}
        self._holders[row.id] = {}
        self._origins[row.id] = row.step_id if row.scope == PAGES_SCOPE else None

        if (type_before or type_after) and targets and not (before or after):
            first, *targets = targets
            moved = {'before': type_before or None, 'after': type_after or None}
            values = {**moved, 'step_id': first, 'type_key': self._move.target}
            self._holders[row.id][first] = row.id
            if row.undoes_id is not None:
                self._undoing[row.id] = row.undoes_id

        if (type_before or type_after) and targets:
            batch_id = row.batch_id or uuid4()
            values['batch_id'] = batch_id
            for target_id in targets:
                twin_id = uuid4()
                self._holders[row.id][target_id] = twin_id

                self._twins.append(
                    {
                        **row._asdict(),
                        'id': twin_id,
                        'step_id': target_id,
                        'type_key': self._move.target,
                        'before': type_before or None,
                        'after': type_after or None,
                        'batch_id': batch_id,
                    }
                )

        self._connection.execute(sa.update(CHANGES).where(CHANGES.c.id == row.id).values(values))

    def write(self) -> None:
        """Store the twins, name the changes their undos take back, and put the twins in the history of the pages."""
        for twin in self._twins:
            undone = twin['undoes_id']
            if undone is not None:
                twin['undoes_id'] = self._holders.get(undone, {}).get(twin['step_id'])

        for change_id, undone in self._undoing.items():
            holder = self._holders.get(undone, {}).get(self._holder_step(change_id), undone)
            self._connection.execute(sa.update(CHANGES).where(CHANGES.c.id == change_id).values(undoes_id=holder))

        if self._twins:
            self._connection.execute(sa.insert(CHANGES), self._twins)

        for page_id, after in self._twins_by_page().items():
            self._renumber(page_id, after)

        self._fill_layers()
        logger.info('Moved the type in %d changes of the history, adding %d', len(self._holders), len(self._twins))

    def _fill_layers(self) -> None:
        """Give every change of the step that takes the fields the whole layer it saw, as the layer is now one.

        The step that takes the fields keeps its own fields and the moved fields of the type in one layer, while each of
        its changes holds only the fields of its own kind. An undo takes a change back only while the whole layer
        equals what the change left, so the changes are replayed in the order they were made, for each page, part of
        the book or group, and each takes the fields of the other kind its layer held at that moment.
        """
        columns = CHANGES.c
        reached = sa.and_(HISTORY.c.change_id == columns.id, columns.scope == PAGES_SCOPE)

        query = (
            sa.select(
                columns.id,
                columns.step_id,
                columns.scope,
                columns.group_id,
                columns.before,
                columns.after,
                HISTORY.c.page_id,
            )
            .select_from(CHANGES.outerjoin(HISTORY, reached))
            .where(columns.stage == GEOMETRY, columns.type_key == self._move.target, columns.layer == SETTINGS)
            .order_by(columns.created_at, HISTORY.c.sequence)
        )

        layers: dict[tuple[Any, ...], dict[str, Any]] = defaultdict(dict)
        for row in self._connection.execute(query).all():
            before, after = dict(row.before or {}), dict(row.after or {})
            typed = any(name in TYPE_FIELDS for name in (*before, *after))
            owner = (row.step_id, row.scope, row.group_id, row.page_id)
            other = {name: value for name, value in layers[owner].items() if (name in TYPE_FIELDS) != typed}

            layers[owner] = {**other, **after}
            values = {'before': {**other, **before} or None, 'after': layers[owner] or None}
            self._connection.execute(sa.update(CHANGES).where(columns.id == row.id).values(values))

    def _targets(self, row: sa.Row[Any]) -> set[UUID]:
        """Give the steps that take the fields of the type of a change.

        :param row: The change.
        :type row: sa.Row[Any]
        :returns: The step of the recipe of each page a change of a page reached, or every step that takes the fields of
                  the step for a change of a part of the book.
        :rtype: set[UUID]
        """
        pages = self._reached.get(row.id, [])
        if row.scope != PAGES_SCOPE or not pages:
            return self._takers.of_step(row.step_id)
        return {target for page_id in pages for target in self._takers.of_page(page_id, row.step_id)}

    def _holder_step(self, change_id: UUID) -> UUID:
        """Give the step a change that moved whole now belongs to.

        :param change_id: The change.
        :type change_id: UUID
        :returns: The step.
        :rtype: UUID
        """
        return next(step_id for step_id, holder in self._holders[change_id].items() if holder == change_id)

    def _twins_by_page(self) -> dict[UUID, dict[UUID, list[UUID]]]:
        """Give the twins each page reached by a change takes right after it.

        A change of a page takes the twin of the step its recipe gives the fields to, none when the change itself moved
        to that step, and every twin when no recipe of the page names a step. The values of a part of the book reach
        every page of the part, whatever its recipe, so a change of them takes every twin.

        :returns: The twins of each change, by page.
        :rtype: dict[UUID, dict[UUID, list[UUID]]]
        """
        steps = {twin['id']: twin['step_id'] for twin in self._twins}
        by_page: dict[UUID, dict[UUID, list[UUID]]] = defaultdict(dict)
        for change_id, holders in self._holders.items():
            twins = [holder for holder in holders.values() if holder != change_id]
            origin = self._origins[change_id]
            for page_id in self._reached.get(change_id, []):
                wanted = None if origin is None else self._takers.of_page(page_id, origin)
                chosen = twins if wanted is None else [twin for twin in twins if steps[twin] in wanted]
                if chosen:
                    by_page[page_id][change_id] = chosen

        return by_page

    def _renumber(self, page_id: UUID, after: dict[UUID, list[UUID]]) -> None:
        """Write the history of a page again with the twins right after the changes they came from.

        :param page_id: The page.
        :type page_id: UUID
        :param after: The twins of each change of the page.
        :type after: dict[UUID, list[UUID]]
        """
        columns = HISTORY.c
        query = sa.select(columns.change_id).where(columns.page_id == page_id).order_by(columns.sequence)
        changes: list[UUID] = list(self._connection.execute(query).scalars())
        order = [held for change_id in changes for held in (change_id, *after.get(change_id, ()))]

        self._connection.execute(sa.delete(HISTORY).where(columns.page_id == page_id))
        rows = [
            {'page_id': page_id, 'sequence': place, 'change_id': change_id} for place, change_id in enumerate(order, 1)
        ]
        self._connection.execute(sa.insert(HISTORY), rows)
