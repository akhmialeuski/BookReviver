"""Tests for the work of a ``run-stage`` job, which gives the recipes of a run one sheet of the book."""

from typing import TYPE_CHECKING
from unittest.mock import Mock

from attrs import evolve
from delayed_assert import assert_expectations, expect

from bookreviver.core.book import Book
from bookreviver.core.plugins import ProcessorCatalog
from bookreviver.domain.margins import NormalizeParam
from bookreviver.domain.provider_keys import ProviderKeys
from bookreviver.domain.recipes import Step
from bookreviver.ports.runtime import JobControl
from bookreviver.services.book_steps import BookSteps
from bookreviver.services.stage_runs import RecipeRun, StageRuns
from bookreviver.services.stage_work import StageEngine
from tests.harness.builders.domain import make_recipe, make_record
from tests.harness.fakes.processors import BOOK_SIZED_KEY, BookSizedProcessor, FakeProcessor

if TYPE_CHECKING:
    from bookreviver.domain.ids import RecipeId, StepId
    from bookreviver.domain.metadata import MetadataMap

PAGE_WIDTH_PX: int = 500
PAGE_HEIGHT_PX: int = 700
# Parameters of the step that reads the book with every field the book could give set by hand
ALL_GIVEN: dict[str, object] = {NormalizeParam.PAGE_WIDTH: PAGE_WIDTH_PX, NormalizeParam.PAGE_HEIGHT: PAGE_HEIGHT_PX}


def recipe_run(books: dict[RecipeId, dict[StepId, MetadataMap]]) -> RecipeRun:
    """Build the work of a run whose recipes the book already gave some fields, over a catalogue with the test processors.

    :param books: What the book gave each step of each recipe.
    :type books: dict[RecipeId, dict[StepId, MetadataMap]]
    :returns: The work, which reads nothing of the book or the job to share the sheet.
    :rtype: RecipeRun
    """
    engine = Mock(spec=StageEngine)
    engine.book_steps = BookSteps(ProcessorCatalog([FakeProcessor(), BookSizedProcessor()]))
    runs = Mock(spec=StageRuns)
    runs.engine = engine

    run = RecipeRun(
        runs, book=Mock(spec=Book), book_record=make_record(), control=Mock(spec=JobControl), keys=ProviderKeys()
    )
    run.books.update(books)

    return run


class TestShareExtents:
    """Tests for RecipeRun.share_extents."""

    def test_each_extent_left_to_the_book_takes_the_largest_value_it_gave(self) -> None:
        """Verify each dimension is settled on its own, the width settling inherited stays, and an off step sets nothing."""
        width, height = NormalizeParam.PAGE_WIDTH, NormalizeParam.PAGE_HEIGHT
        step = Step(processor_key=BOOK_SIZED_KEY)
        auto = evolve(make_recipe(), steps=(step,))
        fixed = evolve(make_recipe(), steps=(evolve(step, params={width: PAGE_WIDTH_PX}),))
        off = evolve(make_recipe(), steps=(evolve(step, params=ALL_GIVEN, enabled=False),))
        run = recipe_run(
            {
                auto.id: {step.step_id: {width: PAGE_WIDTH_PX, height: PAGE_WIDTH_PX}},
                fixed.id: {step.step_id: {height: PAGE_HEIGHT_PX}},
            }
        )

        run.share_extents([auto, fixed, off], None)

        expect(run.books[auto.id] == {step.step_id: {width: PAGE_WIDTH_PX, height: PAGE_HEIGHT_PX}})
        expect(run.books[fixed.id] == {step.step_id: {height: PAGE_HEIGHT_PX}})
        assert_expectations()
