"""Tests for the rules of PageSettingsService, over a book whose repositories are autospec mocks of their ports.

The book holds four pages cut from scans and a placeholder after them, and the geometry recipe holds one step of the
fake processor, whose strength the recipe sets. The stubs answer what the service reads, so these tests check what it
refuses, which states, values and changes it writes, and what it lists. A change that a later one reads back, a run
with the values, the undo and the freshness of the stages stay in ``tests/integration/services/test_page_settings.py``.
"""

from typing import TYPE_CHECKING
from uuid import uuid4

import pytest
from attrs import evolve
from delayed_assert import assert_expectations, expect

from bookreviver.core.plugins import ProcessorCatalog
from bookreviver.domain.errors import InvalidParametersError, NotFoundError
from bookreviver.domain.ids import PageId, StepId
from bookreviver.domain.page_steps import StepLayer
from bookreviver.domain.pages import PageKind, PageOrigin
from bookreviver.domain.recipes import Step
from bookreviver.domain.stages import Stage, StaleReason
from bookreviver.domain.step_values import ValueField, ValueScope, ValueTarget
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
    step_of_stage,
)
from tests.harness.fakes.processors import FAILING_PARAMETER, STRENGTH_PARAMETER, FakeProcessor

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence

    from bookreviver.domain.history import PageHistoryEntry, ValueChanges
    from bookreviver.domain.metadata import MetadataMap
    from bookreviver.domain.page_steps import PageEdit, PageStepState
    from bookreviver.domain.pages import Page
    from bookreviver.domain.recipes import Recipe
    from bookreviver.domain.sources import Source
    from bookreviver.domain.step_values import StepValues

pytestmark = pytest.mark.anyio

CASE_ARG: str = 'case'
STEP_ID: StepId = step_of_stage(Stage.GEOMETRY)
RECIPE_STRENGTH: int = 1
STRONGER: int = 2
OWN: int = 4
UNKNOWN_FIELD: str = 'no_such_field'
GROUP: str = 'Index'
SOURCE: Source = make_source()
# The four pages cut from scans, in book order, so the second and the fourth are the even pages
PAGES: tuple[Page, ...] = tuple(
    make_page(order_key=f'a{number}', scan=make_scan(source=SOURCE, number=number)) for number in range(1, 5)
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


def strength(target: ValueTarget, *, step_id: StepId = STEP_ID, stage: Stage = Stage.GEOMETRY) -> ValueField:
    """Name the strength of the step of the recipe for some pages.

    :param target: The pages, the odd pages, the even pages or the group.
    :type target: ValueTarget
    :param step_id: The step, the one of the recipe unless given.
    :type step_id: StepId
    :param stage: The stage the step is named under, the geometry unless given.
    :type stage: Stage
    :returns: The field.
    :rtype: ValueField
    """
    return ValueField(stage=stage, step_id=step_id, name=STRENGTH_PARAMETER, target=target)


def pages(*indices: int) -> ValueTarget:
    """Name some of the four pages by their index in book order.

    :param indices: Indices of the pages.
    :type indices: int
    :returns: The target of those pages.
    :rtype: ValueTarget
    """
    return ValueTarget(scope=ValueScope.PAGES, page_ids=tuple(PAGES[index].id for index in indices))


def part(scope: ValueScope, label: str = '') -> ValueTarget:
    """Name a part of the pages.

    :param scope: The odd pages, the even pages or a group.
    :type scope: ValueScope
    :param label: Label of the group, for the scope of a group.
    :type label: str
    :returns: The target of the part.
    :rtype: ValueTarget
    """
    return ValueTarget(scope=scope, group_label=label)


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
    :ivar service: The service, whose catalogue holds the fake processor.
    """

    def __init__(self, *, states: Sequence[PageStepState] = (), parts: Sequence[StepValues] = ()) -> None:
        """Hold the pages, the recipe, the states of the step on the pages and the values of the parts.

        :param states: The states of the step on the pages that have one.
        :type states: Sequence[PageStepState]
        :param parts: The values of the odd pages, the even pages and the groups.
        :type parts: Sequence[StepValues]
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

        mocks.recipes.list_for_stage.side_effect = lambda stage: [RECIPE] if stage is RECIPE.stage else []
        mocks.step_values.list_for_step.side_effect = lambda step_id: [p for p in parts if p.step_id == step_id]
        mocks.step_values.list_all.return_value = list(parts)
        mocks.step_values.find.side_effect = lambda key: next((p for p in parts if p.key == key), None)
        mocks.pages.count_before.side_effect = held.index
        mocks.page_step_states.list_for_step.side_effect = for_step
        mocks.page_step_states.list_for_page.side_effect = lambda page_id, stage: [
            state for state in states if state.page_id == page_id and state.stage is stage
        ]
        mocks.page_history.add_many.side_effect = list
        self.service = PageSettingsService(processors=ProcessorCatalog([FakeProcessor()]))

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

    async def test_the_value_is_stored_for_the_page_alone_with_one_change(self) -> None:
        """Verify the page gets a state holding the value, one change of its settings is kept and the stage goes stale."""
        settings = Settings()
        changes = await settings.change(strength(pages(0)), STRONGER)
        [saved] = settings.saved_states()
        [change] = changes.changes
        expect(settings.mocked.writes() == [SAVE_STATE, ADD_CHANGES])
        expect((saved.page_id, saved.params) == (PAGES[0].id, {STRENGTH_PARAMETER: STRONGER}))
        expect(layers(change) == (None, {STRENGTH_PARAMETER: STRONGER}))
        expect(
            (change.layer, change.scope, change.batch_id) == (StepLayer.SETTINGS, ValueScope.PAGES, changes.batch_id)
        )
        expect(settings.caused() == [StaleReason.EDIT])
        assert_expectations()

    async def test_a_field_joins_the_fields_the_page_already_changes(self) -> None:
        """Verify the state keeps the other field of the page, and the change holds the whole layer before and after."""
        settings = Settings(states=[own(0, {FAILING_PARAMETER: True})])
        changes = await settings.change(strength(pages(0)), STRONGER)
        both = {FAILING_PARAMETER: True, STRENGTH_PARAMETER: STRONGER}
        expect([state.params for state in settings.saved_states()] == [both])
        expect([layers(change) for change in changes.changes] == [({FAILING_PARAMETER: True}, both)])
        assert_expectations()

    async def test_the_value_the_page_already_has_writes_no_change(self) -> None:
        """Verify a value the page holds writes no state and no change, and makes nothing stale."""
        settings = Settings(states=[own(0, {STRENGTH_PARAMETER: STRONGER})])
        changes = await settings.change(strength(pages(0)), STRONGER)
        expect(changes.changes == ())
        expect(settings.mocked.writes() == [ADD_CHANGES])
        expect(settings.caused() == [])
        assert_expectations()

    async def test_the_selected_pages_each_take_the_value_in_one_batch(self) -> None:
        """Verify every page named gets the value and a change of the one batch, and the pages not named get nothing."""
        settings = Settings()
        changes = await settings.change(strength(pages(0, 2)), STRONGER)
        expect([state.page_id for state in settings.saved_states()] == [PAGES[0].id, PAGES[2].id])
        expect(reached(changes) == [PAGES[0].id, PAGES[2].id])
        expect({change.batch_id for change in changes.changes} == {changes.batch_id})
        assert_expectations()

    async def test_a_field_the_processor_does_not_have_is_refused_and_nothing_is_written(self) -> None:
        """Verify the processor checks the name of the field before anything is stored."""
        settings = Settings()
        field = evolve(strength(pages(0)), name=UNKNOWN_FIELD)
        with pytest.raises(InvalidParametersError):
            await settings.change(field, STRONGER)
        assert settings.mocked.writes() == []

    @pytest.mark.parametrize(
        CASE_ARG,
        [
            pytest.param(strength(pages(0), step_id=StepId(uuid4())), id='step-no-recipe-holds'),
            pytest.param(strength(pages(0), stage=Stage.CLEANUP), id='step-named-under-another-stage'),
            pytest.param(
                strength(ValueTarget(scope=ValueScope.PAGES, page_ids=(PageId(uuid4()),))), id='page-of-another-book'
            ),
            pytest.param(strength(ValueTarget(scope=ValueScope.PAGES, page_ids=(PLACEHOLDER.id,))), id='placeholder'),
            pytest.param(
                strength(ValueTarget(scope=ValueScope.PAGES, page_ids=(PLATE.id,))),
                id='page-of-a-kind-the-recipe-is-not-for',
            ),
            pytest.param(
                strength(ValueTarget(scope=ValueScope.PAGES, page_ids=(LEAF.id,))), id='page-the-program-draws'
            ),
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
        changes = await settings.reset(strength(pages(0)))
        expect(settings.mocked.writes() == [DELETE_STATE, ADD_CHANGES])
        expect([layers(change) for change in changes.changes] == [({STRENGTH_PARAMETER: STRONGER}, None)])
        expect(settings.caused() == [StaleReason.EDIT])
        assert_expectations()

    async def test_the_other_fields_of_the_page_stay(self) -> None:
        """Verify taking one field back saves the state with the other field the page changes."""
        settings = Settings(states=[own(0, {STRENGTH_PARAMETER: STRONGER, FAILING_PARAMETER: True})])
        await settings.reset(strength(pages(0)))
        assert [state.params for state in settings.saved_states()] == [{FAILING_PARAMETER: True}]

    async def test_the_manual_edit_stays_when_the_last_field_is_taken_back(self) -> None:
        """Verify a state that keeps a manual edit is saved without the settings instead of deleted."""
        edit = make_page_edit(page_id=PAGES[0].id)
        settings = Settings(states=[own(0, {STRENGTH_PARAMETER: STRONGER}, edit=edit)])
        await settings.reset(strength(pages(0)))
        [saved] = settings.saved_states()
        expect(settings.mocked.writes() == [SAVE_STATE, ADD_CHANGES])
        expect((saved.params, saved.edit) == ({}, edit))
        assert_expectations()

    async def test_a_field_no_named_page_changes_is_not_found(self) -> None:
        """Verify taking back a field none of the named pages changes is a NotFoundError that writes nothing."""
        settings = Settings(states=[own(1, {STRENGTH_PARAMETER: STRONGER})])
        with pytest.raises(NotFoundError):
            await settings.reset(strength(pages(0)))
        assert settings.mocked.writes() == []


class TestValuesForParts:
    """Tests for PageSettingsService.change() and reset() of the odd pages, the even pages and a group."""

    async def test_a_value_of_the_even_pages_is_stored_once_and_reaches_the_even_pages(self) -> None:
        """Verify the values are stored once for the part, and the change is kept for each even page it reaches."""
        settings = Settings()
        changes = await settings.change(strength(part(ValueScope.EVEN)), STRONGER)
        [saved] = settings.saved_values()
        expect(settings.mocked.writes() == [SAVE_VALUES, ADD_CHANGES])
        expect((saved.scope, saved.params) == (ValueScope.EVEN, {STRENGTH_PARAMETER: STRONGER}))
        expect(reached(changes) == [PAGES[1].id, PAGES[3].id])
        expect(settings.caused() == [StaleReason.EDIT])
        assert_expectations()

    async def test_a_value_joins_the_other_fields_of_the_part(self) -> None:
        """Verify the values of the part keep the field they had beside the one set."""
        settings = Settings(parts=[make_step_values(scope=ValueScope.EVEN, params={FAILING_PARAMETER: True})])
        await settings.change(strength(part(ValueScope.EVEN)), STRONGER)
        both = {FAILING_PARAMETER: True, STRENGTH_PARAMETER: STRONGER}
        assert [values.params for values in settings.saved_values()] == [both]

    async def test_taking_one_field_back_from_a_part_keeps_the_other(self) -> None:
        """Verify the values of the part are saved with the field that stays."""
        params = {FAILING_PARAMETER: True, STRENGTH_PARAMETER: STRONGER}
        settings = Settings(parts=[make_step_values(scope=ValueScope.EVEN, params=params)])
        await settings.reset(strength(part(ValueScope.EVEN)))
        assert [values.params for values in settings.saved_values()] == [{FAILING_PARAMETER: True}]

    async def test_a_page_with_a_value_of_its_own_is_not_reached(self) -> None:
        """Verify an even page whose own value is stronger than the part keeps no change of the part."""
        settings = Settings(states=[own(1, {STRENGTH_PARAMETER: OWN})])
        changes = await settings.change(strength(part(ValueScope.EVEN)), STRONGER)
        assert reached(changes) == [PAGES[3].id]

    async def test_a_field_the_processor_does_not_have_is_refused_for_a_part(self) -> None:
        """Verify the processor checks the name of the field for a part of the pages too, before anything is stored."""
        settings = Settings()
        field = evolve(strength(part(ValueScope.EVEN)), name=UNKNOWN_FIELD)
        with pytest.raises(InvalidParametersError):
            await settings.change(field, STRONGER)
        assert settings.mocked.writes() == []

    async def test_a_group_no_page_is_in_is_not_found(self) -> None:
        """Verify a value for a group no page is in is refused instead of stored for nobody."""
        settings = Settings()
        with pytest.raises(NotFoundError):
            await settings.change(strength(part(ValueScope.GROUP, GROUP)), STRONGER)
        assert settings.mocked.writes() == []

    async def test_taking_back_a_field_the_part_has_no_value_for_is_not_found(self) -> None:
        """Verify taking a field back from a part of the pages that has no value for it writes nothing."""
        settings = Settings(parts=[make_step_values(scope=ValueScope.ODD, params={STRENGTH_PARAMETER: STRONGER})])
        with pytest.raises(NotFoundError):
            await settings.reset(strength(part(ValueScope.EVEN)))
        assert settings.mocked.writes() == []

    async def test_taking_back_the_last_field_of_a_part_deletes_its_values(self) -> None:
        """Verify values with no field left are deleted, and the change is kept for each page the part covered."""
        settings = Settings(parts=[make_step_values(scope=ValueScope.EVEN, params={STRENGTH_PARAMETER: STRONGER})])
        changes = await settings.reset(strength(part(ValueScope.EVEN)))
        expect(settings.mocked.writes() == [DELETE_VALUES, ADD_CHANGES])
        expect(reached(changes) == [PAGES[1].id, PAGES[3].id])
        assert_expectations()


class TestListing:
    """Tests for PageSettingsService.list() of the steps of a page that have values."""

    @pytest.mark.parametrize(
        'page',
        [pytest.param(PAGES[0], id='step-with-no-value'), pytest.param(PLATE, id='no-recipe-for-the-kind-of-the-page')],
    )
    async def test_a_page_with_nothing_to_list_lists_nothing(self, page: Page) -> None:
        """Verify a step neither the page nor a part changes is left out, and a page no recipe is for lists nothing.

        :param page: The page listed.
        :type page: Page
        """
        even = make_step_values(scope=ValueScope.EVEN, params={STRENGTH_PARAMETER: STRONGER})
        settings = Settings(parts=[even] if page is PLATE else [])
        assert await settings.service.list(settings.mocked.book, page.id, Stage.GEOMETRY) == []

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
