"""Tests for the work of a ``run-stage`` job, which gives the recipes of a run one sheet of the book."""

from typing import TYPE_CHECKING
from unittest.mock import Mock

import pytest
from attrs import evolve
from delayed_assert import assert_expectations, expect

from bookreviver.core.book import Book
from bookreviver.domain.errors import ConflictError
from bookreviver.domain.margins import NormalizeParam
from bookreviver.domain.recipes import Step
from bookreviver.ports.runtime import JobControl
from bookreviver.services.book_steps import BookSteps
from bookreviver.services.stage_runs import RecipeRun, StageRuns
from bookreviver.services.stage_work import StageEngine
from tests.harness.builders.domain import make_recipe, make_record
from tests.harness.fakes.processing import FakeCatalogue
from tests.harness.fakes.processors import BOOK_SIZED_KEY, BookSizedProcessor, FakeProcessor

if TYPE_CHECKING:
    from bookreviver.domain.ids import RecipeId
    from bookreviver.domain.metadata import MetadataMap

PAGE_WIDTH_PX: int = 500
PAGE_HEIGHT_PX: int = 700
LINE_HEIGHT_PX: float = 30.0
# Parameters of the step that reads the book with every field the book could give set by hand
ALL_GIVEN: dict[str, object] = {
    NormalizeParam.PAGE_WIDTH: PAGE_WIDTH_PX,
    NormalizeParam.PAGE_HEIGHT: PAGE_HEIGHT_PX,
    NormalizeParam.LINE_HEIGHT: LINE_HEIGHT_PX,
}


def recipe_run(books: dict[RecipeId, MetadataMap]) -> RecipeRun:
    """Build the work of a run whose recipes the book already gave some fields, over a catalogue with the fakes.

    :param books: What the book gave each recipe.
    :type books: dict[RecipeId, MetadataMap]
    :returns: The work, which reads nothing of the book or the job to share the sheet.
    :rtype: RecipeRun
    """
    engine = Mock(spec=StageEngine)
    engine.book_steps = BookSteps(FakeCatalogue([FakeProcessor(), BookSizedProcessor()]))
    runs = Mock(spec=StageRuns)
    runs.engine = engine

    run = RecipeRun(runs, book=Mock(spec=Book), book_record=make_record(), control=Mock(spec=JobControl))
    run.books.update(books)

    return run


class TestShareExtents:
    """Tests for RecipeRun.share_extents."""

    def test_a_width_set_by_hand_is_given_and_the_height_stays_the_book_s(self) -> None:
        """Verify each dimension is settled on its own, and a step that is off sets nothing."""
        width, height = NormalizeParam.PAGE_WIDTH, NormalizeParam.PAGE_HEIGHT
        step = Step(processor_key=BOOK_SIZED_KEY)
        auto = evolve(make_recipe(), steps=(step,))
        fixed = evolve(make_recipe(), steps=(evolve(step, params={width: PAGE_WIDTH_PX}),))
        off = evolve(make_recipe(), steps=(evolve(step, params=ALL_GIVEN, enabled=False),))
        run = recipe_run({auto.id: {width: PAGE_HEIGHT_PX, height: PAGE_WIDTH_PX}, fixed.id: {height: PAGE_HEIGHT_PX}})

        run.share_extents([auto, fixed, off], None)

        expect(run.books[auto.id] == {width: PAGE_WIDTH_PX, height: PAGE_HEIGHT_PX})
        expect(run.books[fixed.id] == {height: PAGE_HEIGHT_PX})
        assert_expectations()

    def test_two_widths_set_by_hand_to_different_values_are_refused(self) -> None:
        """Verify the order of the recipes cannot choose between two widths set by hand."""
        width = NormalizeParam.PAGE_WIDTH
        step = Step(processor_key=BOOK_SIZED_KEY)
        auto = evolve(make_recipe(), steps=(step,))
        fixed = [
            evolve(make_recipe(), steps=(evolve(step, params={width: value}),))
            for value in (PAGE_WIDTH_PX, PAGE_HEIGHT_PX)
        ]
        run = recipe_run({auto.id: {width: PAGE_WIDTH_PX}})

        with pytest.raises(ConflictError, match=width):
            run.share_extents([*fixed, auto], None)
