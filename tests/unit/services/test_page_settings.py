"""Tests for the rules of PageSettingsService, over a book whose repositories are autospec mocks of their ports.

The book holds four pages cut from scans, then a placeholder, a plate, a second placeholder and a leaf, which no
step of the recipe processes, and the geometry recipe holds one step of the fake processor, whose strength the recipe
sets. The stubs answer what the service reads, so these tests check what it refuses, which states, values and changes
it writes, and what it lists. A change that a later one reads back, a run with the values, the undo and the freshness
of the stages stay in ``tests/integration/services/test_page_settings.py``.
"""

from datetime import UTC, datetime
from typing import TYPE_CHECKING
from unittest.mock import patch
from uuid import uuid4

import pytest
from attrs import evolve
from delayed_assert import assert_expectations, expect

from bookreviver.core.plugins import ProcessorCatalog
from bookreviver.domain.errors import InvalidParametersError, NotFoundError
from bookreviver.domain.ids import StepId
from bookreviver.domain.page_steps import StepLayer
from bookreviver.domain.pages import PageKind, PageOrigin
from bookreviver.domain.recipes import Step
from bookreviver.domain.stages import Stage, StaleReason
from bookreviver.domain.step_values import ValueScope
from bookreviver.services.page_settings import PageSettingsService
from tests.harness.builders.book_mocks import MockedBook
from tests.harness.builders.domain import (
    make_page,
    make_page_edit,
    make_page_step_state,
    make_recipe,
    make_scan,
    make_source,
    make_step_values,
    on,
    step_of_stage,
    strength_field,
)
from tests.harness.fakes.processors import (
    FAILING_PARAMETER,
    MAX_STRENGTH,
    STRENGTH_PARAMETER,
    FakeProcessor,
    PairedProcessor,
    RangedProcessor,
)

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence
    from unittest.mock import Mock

    from bookreviver.core.plugins import Processor
    from bookreviver.domain.history import PageHistoryEntry, ValueChanges
    from bookreviver.domain.ids import PageId
    from bookreviver.domain.metadata import MetadataMap
    from bookreviver.domain.page_steps import PageEdit, PageStepState
    from bookreviver.domain.pages import Page
    from bookreviver.domain.recipes import Recipe
    from bookreviver.domain.sources import Source
    from bookreviver.domain.step_values import StepValues, ValueField

pytestmark = pytest.mark.anyio

CASE_ARG: str = 'case'
STEP_ID: StepId = step_of_stage(Stage.GEOMETRY)
RECIPE_STRENGTH: int = 1
STRONGER: int = 2
OWN: int = 4
UNKNOWN_FIELD: str = 'no_such_field'
GROUP: str = 'Index'
OTHER_GROUP: str = 'Plates'
# The clock of the service, which a test fixes at ``MOMENT``
CLOCK: str = 'bookreviver.services.page_settings.datetime'
MOMENT: datetime = datetime(2026, 1, 2, tzinfo=UTC)
SOURCE: Source = make_source()
# The four pages cut from scans, in book order, so the second and the fourth are the even pages, and the third is in
# the group
PAGES: tuple[Page, ...] = tuple(
    make_page(
        order_key=f'a{number}',
        scan=make_scan(source=SOURCE, number=number),
        group_label=GROUP if number == 3 else '',
    )
    for number in range(1, 5)
)
PLACEHOLDER: Page = make_page(order_key='a5')
# A plate, which no recipe of the text pages processes, in the sixth place, so it is an even page
PLATE: Page = make_page(order_key='a6', scan=make_scan(source=SOURCE, number=6), kind=PageKind.PLATE)
# A page the program draws, in the eighth place, which no step processes
LEAF: Page = evolve(make_page(order_key='a8'), origin=PageOrigin.BLANK)
RECIPE: Recipe = evolve(
    make_recipe(),
    steps=(Step(processor_key=FakeProcessor.spec.key, params={STRENGTH_PARAMETER: RECIPE_STRENGTH}, step_id=STEP_ID),),
)
# The writes of the repositories, as MockedBook names them
SAVE_STATE: str = 'page_step_states.save'
DELETE_STATE: str = 'page_step_states.delete'
SAVE_VALUES: str = 'step_values.save'
DELETE_VALUES: str = 'step_values.delete'
ADD_CHANGES: str = 'page_history.add_many'
# The strength of the first page, of the first and the third, of the even pages and of the group
FIRST: ValueField = strength_field(STEP_ID, on(ValueScope.PAGES, PAGES[0]))
FIRST_AND_THIRD: ValueField = strength_field(STEP_ID, on(ValueScope.PAGES, PAGES[0], PAGES[2]))
EVEN: ValueField = strength_field(STEP_ID, on(ValueScope.EVEN))
IN_GROUP: ValueField = strength_field(STEP_ID, on(ValueScope.GROUP, label=GROUP))
# The fields of a step told to fail and of one told to run, which the paired processor takes with a strength
FAILS: MetadataMap = {FAILING_PARAMETER: True}
RUNS: MetadataMap = {FAILING_PARAMETER: False}


def own(index: int, params: MetadataMap, *, edit: PageEdit | None = None) -> PageStepState:
    """Build the state of the step on one of the four pages, holding fields of the page.

    :param index: Index of the page in book order.
    :type index: int
    :param params: The fields the page changes.
    :type params: MetadataMap
    :param edit: The manual edit of the step on the page, or None.
    :type edit: PageEdit | None
    :returns: The state.
    :rtype: PageStepState
    """
    return make_page_step_state(page_id=PAGES[index].id, params=params, edit=edit)


class Settings:
    """The service under test, over a mocked book that holds the pages, the recipe and the given values.

    :ivar mocked: The book, whose stubs answer what the service reads as the ports promise.
    :ivar service: The service, whose catalogue holds the processor of the step.
    """

    def __init__(
        self,
        *,
        states: Sequence[PageStepState] = (),
        parts: Sequence[StepValues] = (),
        processor: Processor | None = None,
        recipes: Sequence[Recipe] = (RECIPE,),
    ) -> None:
        """Hold the pages, the recipes, the states of the step on the pages and the values of the parts.

        :param states: The states of the step on the pages that have one.
        :type states: Sequence[PageStepState]
        :param parts: The values of the odd pages, the even pages and the groups.
        :type parts: Sequence[StepValues]
        :param processor: The processor of the step, the fake one that accepts any strength unless given.
        :type processor: Processor | None
        :param recipes: The recipes of the book, the one recipe of the text pages unless given.
        :type recipes: Sequence[Recipe]
        """
        held = (*PAGES, PLACEHOLDER, PLATE, make_page(order_key='a7'), LEAF)
        self.mocked = MockedBook()
        self.mocked.hold_pages(held)
        mocks = self.mocked.mocks

        def for_step(page_ids: Collection[PageId], stage: Stage, step_id: StepId) -> list[PageStepState]:
            """Answer the states of a step on some pages.

            :param page_ids: The pages asked for.
            :type page_ids: Collection[PageId]
            :param stage: Stage of the step.
            :type stage: Stage
            :param step_id: The step.
            :type step_id: StepId
            :returns: The states of the step held for those pages.
            :rtype: list[PageStepState]
            """
            return [
                state
                for state in states
                if state.page_id in page_ids and state.stage is stage and state.step_id == step_id
            ]

        mocks.recipes.list_for_stage.side_effect = lambda stage: [recipe for recipe in recipes if recipe.stage is stage]
        mocks.pages.count_before.side_effect = held.index

        mocks.step_values.list_for_step.side_effect = lambda step_id: [p for p in parts if p.step_id == step_id]
        mocks.step_values.list_all.return_value = list(parts)
        mocks.step_values.find.side_effect = lambda key: next((p for p in parts if p.key == key), None)

        mocks.page_step_states.list_for_step.side_effect = for_step
        mocks.page_step_states.list_for_page.side_effect = lambda page_id, stage: [
            state for state in states if state.page_id == page_id and state.stage is stage
        ]
        mocks.page_history.add_many.side_effect = list

        self.service = PageSettingsService(processors=ProcessorCatalog([processor or FakeProcessor()]))

    async def change(self, field: ValueField, value: object) -> ValueChanges:
        """Set the field to a value.

        :param field: The field and the pages it is for.
        :type field: ValueField
        :param value: The value.
        :type value: object
        :returns: What the service returns.
        :rtype: ValueChanges
        """
        return await self.service.change(self.mocked.book, field, value)

    async def reset(self, field: ValueField) -> ValueChanges:
        """Take the field back.

        :param field: The field and the pages it is taken back from.
        :type field: ValueField
        :returns: What the service returns.
        :rtype: ValueChanges
        """
        return await self.service.reset(self.mocked.book, field)

    def saved_states(self) -> list[PageStepState]:
        """Return the states the service saved, in the order of the saves.

        :returns: The states.
        :rtype: list[PageStepState]
        """
        return [save.args[0] for save in self.mocked.mocks.page_step_states.save.call_args_list]

    def saved_values(self) -> list[StepValues]:
        """Return the values of parts of the pages the service saved, in the order of the saves.

        :returns: The values.
        :rtype: list[StepValues]
        """
        return [save.args[0] for save in self.mocked.mocks.step_values.save.call_args_list]

    def caused(self) -> list[StaleReason]:
        """Name the causes the service gave the stale records of the transaction.

        :returns: The causes, in the order they were named.
        :rtype: list[StaleReason]
        """
        return [call.args[0] for call in self.mocked.mocks.page_stages.name_cause.call_args_list]


def reached(changes: ValueChanges) -> list[PageId]:
    """Name the pages the changes were written for.

    :param changes: What a change returned.
    :type changes: ValueChanges
    :returns: The page of each change, in their order.
    :rtype: list[PageId]
    """
    return [change.page_id for change in changes.changes]


def layers(change: PageHistoryEntry) -> tuple[MetadataMap | None, MetadataMap | None]:
    """Give what a change found and what it left.

    :param change: The change.
    :type change: PageHistoryEntry
    :returns: The layer before and after.
    :rtype: tuple[MetadataMap | None, MetadataMap | None]
    """
    return change.before, change.after


class TestValueOfPages:
    """Tests for PageSettingsService.change() of the pages the user named."""

    @patch(CLOCK, autospec=True)
    async def test_the_value_is_stored_for_the_page_alone_with_one_change(self, clock: Mock) -> None:
        """Verify the page gets a state holding the value, one change of its settings is kept and the stage goes stale.

        :param clock: The clock of the service, which answers ``MOMENT``.
        :type clock: Mock
        """
        clock.now.return_value = MOMENT
        settings = Settings()

        changes = await settings.change(FIRST, STRONGER)

        [saved] = settings.saved_states()
        [change] = changes.changes

        expect(settings.mocked.writes() == [SAVE_STATE, ADD_CHANGES])
        expect((saved.page_id, saved.params) == (PAGES[0].id, {STRENGTH_PARAMETER: STRONGER}))
        expect(layers(change) == (None, {STRENGTH_PARAMETER: STRONGER}))
        expect(
            (change.layer, change.scope, change.batch_id) == (StepLayer.SETTINGS, ValueScope.PAGES, changes.batch_id)
        )
        expect((saved.updated_at, change.created_at) == (MOMENT, MOMENT))
        expect(settings.caused() == [StaleReason.EDIT])

        assert_expectations()

    async def test_a_field_joins_the_fields_the_page_already_changes(self) -> None:
        """Verify the state keeps the other field of the page, and the change holds the whole layer before and after."""
        settings = Settings(states=[own(0, {FAILING_PARAMETER: True})])

        changes = await settings.change(FIRST, STRONGER)

        both = {FAILING_PARAMETER: True, STRENGTH_PARAMETER: STRONGER}
        expect([state.params for state in settings.saved_states()] == [both])
        expect([layers(change) for change in changes.changes] == [({FAILING_PARAMETER: True}, both)])
        assert_expectations()

    async def test_the_value_the_page_already_has_writes_no_change(self) -> None:
        """Verify a value the page holds writes no state and no change, and makes nothing stale."""
        settings = Settings(states=[own(0, {STRENGTH_PARAMETER: STRONGER})])

        changes = await settings.change(FIRST, STRONGER)

        expect(changes.changes == ())
        expect(not {SAVE_STATE, DELETE_STATE} & set(settings.mocked.writes()))
        expect(settings.caused() == [])
        assert_expectations()

    async def test_the_selected_pages_each_take_the_value_in_one_batch(self) -> None:
        """Verify every page named gets the value and a change of the one batch, and the pages not named get nothing."""
        settings = Settings()

        changes = await settings.change(FIRST_AND_THIRD, STRONGER)

        expect([state.page_id for state in settings.saved_states()] == [PAGES[0].id, PAGES[2].id])
        expect(reached(changes) == [PAGES[0].id, PAGES[2].id])
        expect({change.batch_id for change in changes.changes} == {changes.batch_id})
        assert_expectations()

    async def test_the_value_the_processor_checked_is_the_one_stored(self) -> None:
        """Verify the page keeps the strength as the processor returns it, a whole number for a value sent as text."""
        settings = Settings(processor=RangedProcessor())

        await settings.change(FIRST, str(STRONGER))

        assert [state.params for state in settings.saved_states()] == [{STRENGTH_PARAMETER: STRONGER}]

    @pytest.mark.parametrize(
        CASE_ARG,
        [
            pytest.param((evolve(FIRST, name=UNKNOWN_FIELD), STRONGER), id='field-the-processor-does-not-have'),
            pytest.param((FIRST, MAX_STRENGTH + 1), id='value-out-of-its-range'),
        ],
    )
    async def test_a_value_the_processor_refuses_is_refused_and_nothing_is_written(
        self, case: tuple[ValueField, int]
    ) -> None:
        """Verify the processor checks the name and the value of the field before anything is stored.

        :param case: The field and the value set.
        :type case: tuple[ValueField, int]
        """
        field, value = case
        settings = Settings(processor=RangedProcessor())

        with pytest.raises(InvalidParametersError):
            await settings.change(field, value)

        assert settings.mocked.writes() == []

    @pytest.mark.parametrize(
        CASE_ARG,
        [
            pytest.param(strength_field(StepId(uuid4()), on(ValueScope.PAGES, PAGES[0])), id='step-no-recipe-holds'),
            pytest.param(evolve(FIRST, stage=Stage.CLEANUP), id='step-named-under-another-stage'),
            pytest.param(strength_field(STEP_ID, on(ValueScope.PAGES, make_page())), id='page-of-another-book'),
            pytest.param(strength_field(STEP_ID, on(ValueScope.PAGES, PLACEHOLDER)), id='placeholder'),
            pytest.param(
                strength_field(STEP_ID, on(ValueScope.PAGES, PLATE)), id='page-of-a-kind-the-recipe-is-not-for'
            ),
            pytest.param(strength_field(STEP_ID, on(ValueScope.PAGES, LEAF)), id='page-the-program-draws'),
        ],
    )
    async def test_what_the_value_cannot_reach_is_not_found_and_nothing_is_written(self, case: ValueField) -> None:
        """Verify a step, a stage or a page the value cannot reach is a NotFoundError that writes nothing.

        :param case: The field and the pages named.
        :type case: ValueField
        """
        settings = Settings()

        with pytest.raises(NotFoundError):
            await settings.change(case, STRONGER)

        assert settings.mocked.writes() == []


class TestTakingAPageValueBack:
    """Tests for PageSettingsService.reset() of the pages the user named."""

    async def test_taking_back_the_last_field_deletes_the_state(self) -> None:
        """Verify a state left with nothing is deleted, the change empties the settings and the stage goes stale."""
        settings = Settings(states=[own(0, {STRENGTH_PARAMETER: STRONGER})])

        changes = await settings.reset(FIRST)

        expect(settings.mocked.writes() == [DELETE_STATE, ADD_CHANGES])
        expect([layers(change) for change in changes.changes] == [({STRENGTH_PARAMETER: STRONGER}, None)])
        expect(settings.caused() == [StaleReason.EDIT])
        assert_expectations()

    async def test_the_other_fields_of_the_page_stay(self) -> None:
        """Verify taking one field back saves the state with the other field the page changes."""
        settings = Settings(states=[own(0, {STRENGTH_PARAMETER: STRONGER, FAILING_PARAMETER: True})])

        await settings.reset(FIRST)

        assert [state.params for state in settings.saved_states()] == [{FAILING_PARAMETER: True}]

    async def test_the_manual_edit_stays_when_the_last_field_is_taken_back(self) -> None:
        """Verify a state that keeps a manual edit is saved without the settings instead of deleted."""
        edit = make_page_edit(page_id=PAGES[0].id)
        settings = Settings(states=[own(0, {STRENGTH_PARAMETER: STRONGER}, edit=edit)])

        await settings.reset(FIRST)
        [saved] = settings.saved_states()

        expect(settings.mocked.writes() == [SAVE_STATE, ADD_CHANGES])
        expect((saved.params, saved.edit) == ({}, edit))
        assert_expectations()

    async def test_a_field_no_named_page_changes_is_not_found(self) -> None:
        """Verify taking back a field none of the named pages changes is a NotFoundError that writes nothing."""
        settings = Settings(states=[own(1, {STRENGTH_PARAMETER: STRONGER})])

        with pytest.raises(NotFoundError):
            await settings.reset(FIRST)

        assert settings.mocked.writes() == []


class TestValuesForParts:
    """Tests for PageSettingsService.change() and reset() of the odd pages, the even pages and a group."""

    @pytest.mark.parametrize(
        ('scope', 'indices'),
        [
            pytest.param(ValueScope.ODD, (0, 2), id='odd-pages-past-the-placeholders'),
            pytest.param(ValueScope.EVEN, (1, 3), id='even-pages-past-the-plate-and-the-leaf'),
        ],
    )
    @patch(CLOCK, autospec=True)
    async def test_a_value_of_a_side_is_stored_once_and_reaches_the_pages_the_step_processes(
        self, clock: Mock, scope: ValueScope, indices: Sequence[int]
    ) -> None:
        """Verify the values are stored once for the side, and the change is kept for each page of it the step reaches.

        :param clock: The clock of the service, which answers ``MOMENT``.
        :type clock: Mock
        :param scope: The odd or the even pages.
        :type scope: ValueScope
        :param indices: Indices of the pages of that side the step processes.
        :type indices: Sequence[int]
        """
        clock.now.return_value = MOMENT
        settings = Settings()

        changes = await settings.change(strength_field(STEP_ID, on(scope)), STRONGER)

        [saved] = settings.saved_values()

        expect(settings.mocked.writes() == [SAVE_VALUES, ADD_CHANGES])
        expect((saved.scope, saved.params) == (scope, {STRENGTH_PARAMETER: STRONGER}))
        expect(reached(changes) == [PAGES[index].id for index in indices])
        expect({saved.updated_at, *(change.created_at for change in changes.changes)} == {MOMENT})
        expect(settings.caused() == [StaleReason.EDIT])

        assert_expectations()

    async def test_a_value_of_a_group_reaches_the_page_in_the_group(self) -> None:
        """Verify the values of a group are stored and the change is kept for the one page in it."""
        settings = Settings()

        changes = await settings.change(IN_GROUP, STRONGER)

        expect(
            [(values.scope, values.group_label) for values in settings.saved_values()] == [(ValueScope.GROUP, GROUP)]
        )
        expect(reached(changes) == [PAGES[2].id])
        assert_expectations()

    async def test_a_value_joins_the_other_fields_of_the_part(self) -> None:
        """Verify the values of the part keep the field they had beside the one set."""
        settings = Settings(parts=[make_step_values(scope=ValueScope.EVEN, params={FAILING_PARAMETER: True})])

        await settings.change(EVEN, STRONGER)

        both = {FAILING_PARAMETER: True, STRENGTH_PARAMETER: STRONGER}
        assert [values.params for values in settings.saved_values()] == [both]

    async def test_the_value_the_part_already_has_writes_no_change(self) -> None:
        """Verify a value the part holds saves no values, keeps no change and makes nothing stale."""
        even = make_step_values(scope=ValueScope.EVEN, params={STRENGTH_PARAMETER: STRONGER})
        settings = Settings(parts=[even])

        changes = await settings.change(EVEN, STRONGER)

        expect(changes.changes == ())
        expect(settings.saved_values() == [])
        expect(settings.caused() == [])
        assert_expectations()

    async def test_the_value_the_processor_checked_is_the_one_stored_for_a_part(self) -> None:
        """Verify the part keeps the strength as the processor returns it, a whole number for a value sent as text."""
        settings = Settings(processor=RangedProcessor())

        await settings.change(EVEN, str(STRONGER))

        assert [values.params for values in settings.saved_values()] == [{STRENGTH_PARAMETER: STRONGER}]

    async def test_a_page_with_a_value_of_its_own_is_not_reached(self) -> None:
        """Verify an even page whose own value is stronger than the part keeps no change of the part."""
        settings = Settings(states=[own(1, {STRENGTH_PARAMETER: OWN})])

        changes = await settings.change(EVEN, STRONGER)

        assert reached(changes) == [PAGES[3].id]

    async def test_a_page_whose_recipe_already_gives_the_value_is_not_reached(self) -> None:
        """Verify each page is compared with the recipe of its own kind when two recipes hold the step."""
        [step] = RECIPE.steps
        pictures = evolve(RECIPE, kind=PLATE.recipe_kind, steps=(evolve(step, params={STRENGTH_PARAMETER: STRONGER}),))
        settings = Settings(recipes=(RECIPE, pictures))

        changes = await settings.change(EVEN, STRONGER)

        assert reached(changes) == [PAGES[1].id, PAGES[3].id]

    @pytest.mark.parametrize(
        CASE_ARG,
        [
            pytest.param((evolve(EVEN, name=UNKNOWN_FIELD), STRONGER), id='field-the-processor-does-not-have'),
            pytest.param((EVEN, MAX_STRENGTH + 1), id='value-out-of-its-range-on-no-page-it-reaches'),
        ],
    )
    async def test_a_value_the_processor_refuses_is_refused_for_a_part(self, case: tuple[ValueField, int]) -> None:
        """Verify the field of a part is checked on its own, so a value no page takes is refused before it is stored.

        Both even pages hold a strength of their own, so the value reaches no page and only the check of the part on
        its own can refuse it.

        :param case: The field and the value set.
        :type case: tuple[ValueField, int]
        """
        field, value = case
        own_values = [own(index, {STRENGTH_PARAMETER: OWN}) for index in (1, 3)]
        settings = Settings(states=own_values, processor=RangedProcessor())

        with pytest.raises(InvalidParametersError):
            await settings.change(field, value)

        assert settings.mocked.writes() == []

    async def test_a_group_no_page_is_in_is_not_found(self) -> None:
        """Verify a value for a group no page is in is refused instead of stored for nobody."""
        settings = Settings()

        with pytest.raises(NotFoundError):
            await settings.change(strength_field(STEP_ID, on(ValueScope.GROUP, label=OTHER_GROUP)), STRONGER)

        assert settings.mocked.writes() == []

    async def test_taking_back_a_field_the_part_has_no_value_for_is_not_found(self) -> None:
        """Verify taking a field back from a part of the pages that has no value for it writes nothing."""
        settings = Settings(parts=[make_step_values(scope=ValueScope.ODD, params={STRENGTH_PARAMETER: STRONGER})])

        with pytest.raises(NotFoundError):
            await settings.reset(EVEN)

        assert settings.mocked.writes() == []

    async def test_taking_one_field_back_from_a_part_keeps_the_other(self) -> None:
        """Verify the values of the part are saved with the field that stays."""
        params = {FAILING_PARAMETER: True, STRENGTH_PARAMETER: STRONGER}
        settings = Settings(parts=[make_step_values(scope=ValueScope.EVEN, params=params)])

        await settings.reset(EVEN)

        assert [values.params for values in settings.saved_values()] == [{FAILING_PARAMETER: True}]

    async def test_taking_back_the_last_field_of_a_part_deletes_its_values(self) -> None:
        """Verify values with no field left are deleted, and the change is kept for each page the part covered."""
        settings = Settings(parts=[make_step_values(scope=ValueScope.EVEN, params={STRENGTH_PARAMETER: STRONGER})])

        changes = await settings.reset(EVEN)

        expect(settings.mocked.writes() == [DELETE_VALUES, ADD_CHANGES])
        expect(reached(changes) == [PAGES[1].id, PAGES[3].id])
        assert_expectations()


class TestListing:
    """Tests for PageSettingsService.list() of the steps of a page that have values."""

    @pytest.mark.parametrize(
        ('page', 'parts'),
        [
            pytest.param(PAGES[0], [], id='step-with-no-value'),
            pytest.param(
                PLATE,
                [make_step_values(params={STRENGTH_PARAMETER: STRONGER})],
                id='no-recipe-for-the-kind-of-the-page',
            ),
            pytest.param(
                PAGES[1],
                [make_step_values(step_id=StepId(uuid4()), params={STRENGTH_PARAMETER: STRONGER})],
                id='value-of-another-step',
            ),
        ],
    )
    async def test_a_page_with_nothing_to_list_lists_nothing(self, page: Page, parts: Sequence[StepValues]) -> None:
        """Verify a step with no value of its own is left out, and a page no recipe is for lists nothing.

        :param page: The page listed.
        :type page: Page
        :param parts: The values of the parts of the pages.
        :type parts: Sequence[StepValues]
        """
        settings = Settings(parts=parts)

        assert await settings.service.list(settings.mocked.book, page.id, Stage.GEOMETRY) == []

    async def test_a_page_with_a_manual_edit_alone_has_no_moment_of_its_settings(self) -> None:
        """Verify a step listed for a part gives no moment for a page that keeps an edit and changes no field."""
        edit = make_page_edit(page_id=PAGES[0].id)
        even = make_step_values(scope=ValueScope.EVEN, params={STRENGTH_PARAMETER: STRONGER})
        settings = Settings(states=[own(0, {}, edit=edit)], parts=[even])

        [listed] = await settings.service.list(settings.mocked.book, PAGES[0].id, Stage.GEOMETRY)

        assert (listed.params, listed.updated_at) == ({}, None)

    async def test_the_fields_of_the_page_are_listed_with_when_it_changed_them(self) -> None:
        """Verify the listing gives the fields the page changes and the moment of its state."""
        state = own(0, {STRENGTH_PARAMETER: OWN})
        settings = Settings(states=[state])

        [listed] = await settings.service.list(settings.mocked.book, PAGES[0].id, Stage.GEOMETRY)

        expect((listed.params, listed.parts) == ({STRENGTH_PARAMETER: OWN}, []))
        expect((listed.effective[STRENGTH_PARAMETER], listed.updated_at) == (OWN, state.updated_at))
        assert_expectations()

    @pytest.mark.parametrize(
        ('index', 'states', 'expected'),
        [
            pytest.param(0, [], RECIPE_STRENGTH, id='odd-page-keeps-the-recipe'),
            pytest.param(1, [], STRONGER, id='even-page-takes-the-part'),
            pytest.param(1, [own(1, {STRENGTH_PARAMETER: OWN})], OWN, id='own-value-over-the-part'),
        ],
    )
    async def test_the_step_lists_what_the_page_runs_with(
        self, index: int, states: Sequence[PageStepState], expected: int
    ) -> None:
        """Verify a step a part changes is listed on every page, with the page over the part over the recipe.

        :param index: Index of the page listed.
        :type index: int
        :param states: The states of the step on the pages.
        :type states: Sequence[PageStepState]
        :param expected: The strength the page runs with.
        :type expected: int
        """
        even = make_step_values(scope=ValueScope.EVEN, params={STRENGTH_PARAMETER: STRONGER})
        settings = Settings(states=states, parts=[even])

        [listed] = await settings.service.list(settings.mocked.book, PAGES[index].id, Stage.GEOMETRY)

        expect((listed.step_id, listed.parts) == (STEP_ID, [even]))
        expect(listed.effective[STRENGTH_PARAMETER] == expected)
        assert_expectations()

    async def test_a_page_in_a_group_lists_the_value_of_the_group(self) -> None:
        """Verify the page in the group runs with the strength of the group over the recipe."""
        group = make_step_values(scope=ValueScope.GROUP, group_label=GROUP, params={STRENGTH_PARAMETER: STRONGER})
        settings = Settings(parts=[group])

        [listed] = await settings.service.list(settings.mocked.book, PAGES[2].id, Stage.GEOMETRY)

        assert listed.effective[STRENGTH_PARAMETER] == STRONGER


class TestValueBesideOtherFields:
    """Tests for the check of a value together with the other fields the step runs with."""

    @pytest.mark.parametrize(
        ('field', 'states', 'parts'),
        [
            pytest.param(FIRST, [own(0, FAILS)], [], id='own-field-of-the-page'),
            pytest.param(
                FIRST, [], [make_step_values(scope=ValueScope.ODD, params=FAILS)], id='field-of-the-side-of-the-page'
            ),
            pytest.param(EVEN, [own(3, FAILS)], [], id='own-field-of-a-page-the-part-reaches'),
            pytest.param(
                EVEN,
                [own(1, RUNS), own(3, RUNS)],
                [make_step_values(scope=ValueScope.EVEN, params=FAILS)],
                id='other-field-of-the-part-on-no-page',
            ),
        ],
    )
    async def test_a_value_refused_beside_another_field_is_not_written(
        self, field: ValueField, states: Sequence[PageStepState], parts: Sequence[StepValues]
    ) -> None:
        """Verify a value is refused with the field of the page or of a part it does not go with.

        :param field: The field and the pages the value is for.
        :type field: ValueField
        :param states: The states of the step on the pages.
        :type states: Sequence[PageStepState]
        :param parts: The values of the parts of the pages.
        :type parts: Sequence[StepValues]
        """
        settings = Settings(states=states, parts=parts, processor=PairedProcessor())

        with pytest.raises(InvalidParametersError):
            await settings.change(field, STRONGER)

        assert settings.mocked.writes() == []
