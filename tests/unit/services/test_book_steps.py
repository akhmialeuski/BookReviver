"""Tests for the finder of the steps of recipes whose plugin reads the whole book."""

from typing import TYPE_CHECKING

import pytest
from attrs import evolve
from delayed_assert import assert_expectations, expect

from bookreviver.domain.errors import ConflictError
from bookreviver.domain.margins import NormalizeParam
from bookreviver.domain.recipes import Step
from bookreviver.services.book_steps import BookSteps
from tests.harness.builders.domain import make_recipe
from tests.harness.fakes.processing import FakeCatalogue
from tests.harness.fakes.processors import BOOK_SIZED_KEY, BookSizedProcessor, FakeProcessor

if TYPE_CHECKING:
    from bookreviver.domain.ids import RecipeId
    from bookreviver.domain.metadata import MetadataMap

PLAIN_KEY: str = FakeProcessor.spec.key
MISSING_KEY: str = 'geometry.not-installed'
PAGE_WIDTH_PX: int = 500
PAGE_HEIGHT_PX: int = 700
LINE_HEIGHT_PX: float = 30.0
BOOK_DPI: float = 300.0
# Parameters of the step that reads the book with every field the book could give set by hand
ALL_GIVEN: dict[str, object] = {
    NormalizeParam.PAGE_WIDTH: PAGE_WIDTH_PX,
    NormalizeParam.PAGE_HEIGHT: PAGE_HEIGHT_PX,
    NormalizeParam.LINE_HEIGHT: LINE_HEIGHT_PX,
    NormalizeParam.BOOK_DPI: BOOK_DPI,
}


def finder() -> BookSteps:
    """Build the finder over a catalogue with a step that needs one page only and one that reads the book.

    :returns: The finder.
    :rtype: BookSteps
    """
    return BookSteps(FakeCatalogue([FakeProcessor(), BookSizedProcessor()]))


class TestOf:
    """Tests for BookSteps.of."""

    def test_only_a_step_whose_plugin_reads_the_book_has_the_half(self) -> None:
        """Verify a step of a plain plugin and one of a plugin that is not installed have no half that reads the book."""
        steps = finder()
        expect(steps.of(Step(processor_key=BOOK_SIZED_KEY)) is BookSizedProcessor.book_step)
        expect(steps.of(Step(processor_key=PLAIN_KEY)) is None)
        expect(steps.of(Step(processor_key=MISSING_KEY)) is None)
        assert_expectations()


class TestPosition:
    """Tests for BookSteps.position."""

    def test_the_first_step_that_reads_the_book_is_found(self) -> None:
        """Verify the place of the step among the steps, and none among steps of plain plugins."""
        steps = finder()
        plain, reading = Step(processor_key=PLAIN_KEY), Step(processor_key=BOOK_SIZED_KEY)
        expect(steps.position([plain, reading, reading]) == 1)
        expect(steps.position([plain]) is None)
        expect(steps.position([]) is None)
        assert_expectations()


class TestStages:
    """Tests for BookSteps.stages."""

    def test_the_stages_are_those_of_the_plugins_that_read_the_book(self) -> None:
        """Verify only a stage with an installed plugin that reads the book is listed, and none without one."""
        expect(finder().stages() == [BookSizedProcessor.spec.stage])
        expect(BookSteps(FakeCatalogue([FakeProcessor()])).stages() == [])
        assert_expectations()


class TestLeavesToBook:
    """Tests for BookSteps.leaves_to_book."""

    def test_a_field_left_to_the_book_makes_the_recipe_depend_on_the_book(self) -> None:
        """Verify a recipe leaves something to the book only while its step that reads it lacks a field the book settles."""
        steps = finder()
        recipe = make_recipe()
        left = evolve(recipe, steps=(Step(processor_key=PLAIN_KEY), Step(processor_key=BOOK_SIZED_KEY)))
        given = evolve(recipe, steps=(Step(processor_key=BOOK_SIZED_KEY, params=ALL_GIVEN),))
        automatic_dpi = {key: value for key, value in ALL_GIVEN.items() if key != NormalizeParam.BOOK_DPI}

        expect(
            not steps.leaves_to_book(evolve(recipe, steps=(Step(processor_key=BOOK_SIZED_KEY, params=automatic_dpi),)))
        )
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


class TestSharedExtents:
    """Tests for shared dimensions across active recipes."""

    def test_an_explicit_width_preserves_the_automatic_height(self) -> None:
        """Verify each dimension is resolved independently, ignoring disabled steps."""
        width, height = NormalizeParam.PAGE_WIDTH, NormalizeParam.PAGE_HEIGHT
        step = Step(processor_key=BOOK_SIZED_KEY)
        auto = evolve(make_recipe(), steps=(step,))
        fixed = evolve(make_recipe(), steps=(evolve(step, params={width: PAGE_WIDTH_PX}),))
        off = evolve(make_recipe(), steps=(evolve(step, params=ALL_GIVEN, enabled=False),))
        fields: dict[RecipeId, MetadataMap] = {
            auto.id: {width: PAGE_HEIGHT_PX, height: PAGE_WIDTH_PX},
            fixed.id: {height: PAGE_HEIGHT_PX},
        }
        finder().share_extents([auto, fixed, off], fields, None)
        expect(fields[auto.id] == {width: PAGE_WIDTH_PX, height: PAGE_HEIGHT_PX})
        expect(fields[fixed.id] == {height: PAGE_HEIGHT_PX})
        assert_expectations()

    def test_two_incompatible_explicit_widths_have_no_automatic_solution(self) -> None:
        """Verify recipe order cannot decide between conflicting widths."""
        width = NormalizeParam.PAGE_WIDTH
        step = Step(processor_key=BOOK_SIZED_KEY)
        auto = evolve(make_recipe(), steps=(step,))
        fixed = [
            evolve(make_recipe(), steps=(evolve(step, params={width: value}),))
            for value in (PAGE_WIDTH_PX, PAGE_HEIGHT_PX)
        ]
        with pytest.raises(ConflictError, match='page_width'):
            finder().share_extents([*fixed, auto], {auto.id: {width: PAGE_WIDTH_PX}}, None)


CONFLICTING_DPI = 600.0


def test_explicit_dpi_is_an_equality_constraint() -> None:
    """Reject contradictory book resolutions and ignore missing settings."""
    plugin = BookSizedProcessor.book_step
    explicit = {NormalizeParam.BOOK_DPI.value: BOOK_DPI}
    other = {NormalizeParam.BOOK_DPI.value: CONFLICTING_DPI}
    assert plugin.common_inputs([{}, {}]) == {}
    assert plugin.common_inputs([{}, explicit, explicit]) == explicit
    assert plugin.common_inputs([explicit, {}]) == explicit
    with pytest.raises(ConflictError, match=NormalizeParam.BOOK_DPI.value):
        plugin.common_inputs([explicit, other, {}])


@pytest.mark.parametrize('name', [NormalizeParam.PAGE_WIDTH, NormalizeParam.PAGE_HEIGHT])
def test_inherited_axis_is_known_before_sizing(name: NormalizeParam) -> None:
    """A unique physical constraint participates before estimating the opposite dimension.

    :param name: Axis to inherit.
    :type name: NormalizeParam
    """
    plugin = BookSizedProcessor.book_step
    fixed = {name.value: PAGE_WIDTH_PX}
    second = {name.value: PAGE_HEIGHT_PX}
    automatic = {name.value: 0}
    for settings in ([fixed, automatic], [automatic, fixed, fixed]):
        assert finder().shared_inputs(BOOK_SIZED_KEY, plugin, settings) == fixed
    # Two explicitly different formats are allowed if neither delegates this axis.
    assert finder().shared_inputs(BOOK_SIZED_KEY, plugin, [fixed, second]) == {}
    with pytest.raises(ConflictError, match=name.value):
        finder().shared_inputs(BOOK_SIZED_KEY, plugin, [fixed, second, automatic])
    assert automatic[name.value] == 0
