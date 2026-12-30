"""Tests for the finder of the steps of recipes whose plugin reads the whole book."""

import pytest
from attrs import evolve
from delayed_assert import assert_expectations, expect

from bookreviver.core.plugins import ProcessorCatalog
from bookreviver.domain.errors import ConflictError
from bookreviver.domain.margins import NormalizeParam
from bookreviver.domain.recipes import Step
from bookreviver.services.book_steps import BookSteps
from tests.harness.builders.domain import make_recipe
from tests.harness.fakes.processors import BOOK_SIZED_KEY, BookSizedProcessor, FakeProcessor

PLAIN_KEY: str = FakeProcessor.spec.key
MISSING_KEY: str = 'geometry.not-installed'
PAGE_WIDTH_PX: int = 500
PAGE_HEIGHT_PX: int = 700
# Parameters of the step that reads the book with every field the book could give set by hand
ALL_GIVEN: dict[str, object] = {NormalizeParam.PAGE_WIDTH: PAGE_WIDTH_PX, NormalizeParam.PAGE_HEIGHT: PAGE_HEIGHT_PX}
TYPE_KEY: str = 'geometry.text_size'
SHEET_KEY: str = 'geometry.normalize'
LAYOUT_KEY: str = 'layout.blocks'


def finder() -> BookSteps:
    """Build the finder over a catalogue with a step that needs one page only and one that reads the book.

    :returns: The finder.
    :rtype: BookSteps
    """
    return BookSteps(ProcessorCatalog([FakeProcessor(), BookSizedProcessor()]))


class TestOf:
    """Tests for BookSteps.of."""

    def test_only_a_step_whose_plugin_reads_the_book_has_the_half(self) -> None:
        """Verify a step of a plain plugin and one of a plugin that is not installed have no half that reads the book."""
        steps = finder()
        expect(steps.of(Step(processor_key=BOOK_SIZED_KEY)) is BookSizedProcessor.book_step)
        expect(steps.of(Step(processor_key=PLAIN_KEY)) is None)
        expect(steps.of(Step(processor_key=MISSING_KEY)) is None)
        assert_expectations()


class TestFirstOfEach:
    """Tests for BookSteps.first_of_each."""

    def test_the_first_step_of_each_processor_that_reads_the_book_is_found(self) -> None:
        """Verify the place of the first such step among the steps, and none among steps of plain plugins."""
        steps = finder()
        plain, reading, again = (
            Step(processor_key=PLAIN_KEY),
            Step(processor_key=BOOK_SIZED_KEY),
            Step(processor_key=BOOK_SIZED_KEY),
        )
        expect(steps.first_of_each(enumerate([plain, reading, again])) == [(1, reading, BookSizedProcessor.book_step)])
        expect(steps.first_of_each(enumerate([plain])) == [])
        expect(steps.first_of_each([]) == [])
        assert_expectations()


class TestStages:
    """Tests for BookSteps.stages."""

    def test_the_stages_are_those_of_the_plugins_that_read_the_book(self) -> None:
        """Verify only a stage with an installed plugin that reads the book is listed, and none without one."""
        expect(finder().stages() == [BookSizedProcessor.spec.stage])
        expect(BookSteps(ProcessorCatalog([FakeProcessor()])).stages() == [])
        assert_expectations()


class TestLeavesToBook:
    """Tests for BookSteps.leaves_to_book."""

    def test_a_field_left_to_the_book_makes_the_recipe_depend_on_the_book(self) -> None:
        """Verify a recipe leaves something to the book only while its step that reads it lacks a field the book settles."""
        steps = finder()
        recipe = make_recipe()
        left = evolve(recipe, steps=(Step(processor_key=PLAIN_KEY), Step(processor_key=BOOK_SIZED_KEY)))
        given = evolve(recipe, steps=(Step(processor_key=BOOK_SIZED_KEY, params=ALL_GIVEN),))

        expect(steps.leaves_to_book(left))
        expect(not steps.leaves_to_book(given))
        expect(not steps.leaves_to_book(evolve(recipe, steps=(Step(processor_key=PLAIN_KEY),))))
        assert_expectations()

    def test_a_step_the_run_stops_before_is_not_asked(self) -> None:
        """Verify a run through an earlier step leaves nothing to the book, and a step that is off does not either."""
        steps = finder()
        recipe = evolve(make_recipe(), steps=(Step(processor_key=PLAIN_KEY), Step(processor_key=BOOK_SIZED_KEY)))
        off = evolve(recipe, steps=(recipe.steps[0], evolve(recipe.steps[1], enabled=False)))
        expect(not steps.leaves_to_book(recipe, through_step_id=recipe.steps[0].step_id))
        expect(steps.leaves_to_book(recipe, through_step_id=recipe.steps[1].step_id))
        expect(not steps.leaves_to_book(off))
        assert_expectations()


class TestReading:
    """Tests for BookSteps.reading."""

    def test_the_steps_that_read_the_book_are_given_with_their_half(self) -> None:
        """Verify the step after a plain one is found once, and none once the run stops before it or the step is off."""
        steps = finder()
        recipe = evolve(
            make_recipe(),
            steps=(
                Step(processor_key=PLAIN_KEY),
                Step(processor_key=BOOK_SIZED_KEY),
                Step(processor_key=BOOK_SIZED_KEY),
            ),
        )
        off = evolve(recipe, steps=(recipe.steps[0], evolve(recipe.steps[1], enabled=False)))

        expect(steps.reading(recipe) == [(recipe.steps[1], BookSizedProcessor.book_step)])
        expect(steps.reading(recipe, through_step_id=recipe.steps[0].step_id) == [])
        expect(steps.reading(off) == [])
        assert_expectations()


class TestSettlingOrder:
    """Tests for BookSteps.settling_order."""

    @pytest.mark.parametrize(
        ('sequences', 'order'),
        [
            pytest.param([[TYPE_KEY, SHEET_KEY]], [TYPE_KEY, SHEET_KEY], id='one-recipe'),
            pytest.param([[SHEET_KEY], [TYPE_KEY, SHEET_KEY]], [TYPE_KEY, SHEET_KEY], id='a-recipe-without-the-first'),
            pytest.param(
                [[TYPE_KEY], [SHEET_KEY, LAYOUT_KEY], [TYPE_KEY, SHEET_KEY]],
                [TYPE_KEY, SHEET_KEY, LAYOUT_KEY],
                id='three-processors',
            ),
            pytest.param([[], []], [], id='none'),
        ],
    )
    def test_a_processor_is_settled_after_those_before_it_in_every_recipe(
        self, sequences: list[list[str]], order: list[str]
    ) -> None:
        """Verify a processor waits for the ones before it in any recipe, even when another recipe starts with it.

        :param sequences: The keys of the processors that read the book in each recipe.
        :type sequences: list[list[str]]
        :param order: The order they are settled in.
        :type order: list[str]
        """
        assert BookSteps.settling_order(sequences) == order

    def test_opposite_orders_are_refused(self) -> None:
        """Verify two recipes that put two processors in opposite orders leave no order to settle them in."""
        with pytest.raises(ConflictError, match='opposite orders'):
            BookSteps.settling_order([[TYPE_KEY, SHEET_KEY], [SHEET_KEY, TYPE_KEY]])


class TestSharedInputs:
    """Tests for BookSteps.shared_inputs."""

    @pytest.mark.parametrize('name', [NormalizeParam.PAGE_WIDTH, NormalizeParam.PAGE_HEIGHT])
    def test_inherited_axis_is_known_before_sizing(self, name: NormalizeParam) -> None:
        """Verify a unique fixed axis is shared before the other side is estimated, and two fixed ones conflict.

        :param name: Axis to inherit.
        :type name: NormalizeParam
        """
        plugin = BookSizedProcessor.book_step
        fixed = {name.value: PAGE_WIDTH_PX}
        second = {name.value: PAGE_HEIGHT_PX}
        automatic = {name.value: 0}

        for settings in ([fixed, automatic], [automatic, fixed, fixed]):
            expect(finder().shared_inputs(BOOK_SIZED_KEY, plugin, settings) == fixed)

        # Two fixed formats stand side by side while no recipe leaves this axis to the book
        expect(finder().shared_inputs(BOOK_SIZED_KEY, plugin, [fixed, second]) == {})
        assert_expectations()

        with pytest.raises(ConflictError, match=name.value):
            finder().shared_inputs(BOOK_SIZED_KEY, plugin, [fixed, second, automatic])

        assert automatic[name.value] == 0
