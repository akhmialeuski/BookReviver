"""Tests for the spans a run of a stage makes: one for each page it runs, and one for each step it finds or makes."""

from typing import TYPE_CHECKING

import pytest
from attrs import evolve
from delayed_assert import assert_expectations, expect

from bookreviver.domain.jobs import StageRun
from bookreviver.domain.pages import RecipeKind
from bookreviver.domain.runs import RunOutcome
from bookreviver.domain.spans import SpanAttribute, SpanName, StepOutcome
from bookreviver.domain.stages import Stage
from bookreviver.domain.versions import VersionScale
from tests.harness.builders.processing import ProcessingKit
from tests.harness.builders.spreads import run_stage
from tests.harness.fakes.processors import FakeProcessor

if TYPE_CHECKING:
    from bookreviver.adapters.persistence.sqlalchemy.database import SqlDatabase
    from bookreviver.domain.accounts import Actor
    from bookreviver.domain.ids import BookId
    from bookreviver.domain.pages import Page
    from tests.harness.adapters.tracers import SpanFile
    from tests.harness.builders.domain import BookOpener

pytestmark = pytest.mark.anyio

FAKE_KEY: str = FakeProcessor.spec.key
ORDER_KEYS: tuple[str, ...] = ('a0', 'a1')
UNKNOWN_PARAMETER: str = 'unknown'


@pytest.fixture
def fx_kit(fx_database: SqlDatabase, fx_open_book: BookOpener, fx_span_file: SpanFile) -> ProcessingKit:
    """Build the processing kit whose runs are timed by the OpenTelemetry tracer of the test.

    :param fx_database: Database of the test.
    :type fx_database: SqlDatabase
    :param fx_open_book: Opens the books of the test with their databases.
    :type fx_open_book: BookOpener
    :param fx_span_file: The tracer of the test with the file of its spans.
    :type fx_span_file: SpanFile
    :returns: The kit, whose runs write their spans into the file of the test.
    :rtype: ProcessingKit
    """
    return ProcessingKit(fx_database, fx_open_book, tracer=fx_span_file.tracer)


async def seeded_pages(kit: ProcessingKit) -> tuple[Actor, BookId, list[Page]]:
    """Seed a book with two scan pages whose base versions are stored, the input of the geometry stage.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :returns: The actor, the book and its pages in order.
    :rtype: tuple[Actor, BookRecord, list[Page]]
    """
    actor, book_id = await kit.seed_book()
    pages: list[Page] = []
    for order_key in ORDER_KEYS:
        page, _ = await kit.seed_scan_page(book_id, order_key=order_key)
        await kit.seed_base_version(book_id, page)
        pages.append(page)
    return actor, book_id, pages


class TestRunSpans:
    """Tests for the spans of a run of a stage over two pages, read from the file of the tracer of the kit."""

    async def test_run_makes_a_page_span_for_each_page_and_a_step_span_inside_each(
        self, fx_kit: ProcessingKit, fx_span_file: SpanFile
    ) -> None:
        """Verify each page is one ``run.page`` span with its stage and outcome, and its step is a ``step`` span in it.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_span_file: The tracer of the kit with the file of its spans.
        :type fx_span_file: SpanFile
        """
        actor, book_id, pages = await seeded_pages(fx_kit)
        await run_stage(fx_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))
        page_spans = fx_span_file.spans(SpanName.RUN_PAGE)
        step_spans = fx_span_file.spans(SpanName.STEP)

        expect(sorted(span.attributes[SpanAttribute.PAGE] for span in page_spans) == sorted(str(p.id) for p in pages))
        expect(all(span.attributes[SpanAttribute.STAGE] == Stage.GEOMETRY for span in page_spans))
        expect(all(span.attributes[SpanAttribute.RUN_OUTCOME] == RunOutcome.DONE for span in page_spans))

        expect(len(step_spans) == len(pages))
        expect(all(span.attributes[SpanAttribute.STEP_TYPE] == FAKE_KEY for span in step_spans))
        expect(all(span.attributes[SpanAttribute.STEP_SCALE] == VersionScale.FULL for span in step_spans))
        expect(all(span.parent_id in {page.span_id for page in page_spans} for span in step_spans))
        assert_expectations()

    async def test_every_step_of_the_first_run_ran_and_none_of_the_second_did(
        self, fx_kit: ProcessingKit, fx_span_file: SpanFile
    ) -> None:
        """Verify the outcome of a step is ``ran`` when the processor made the version, and ``cached`` when found.

        The second run names the pages, which a run of the whole book would leave out as fresh.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_span_file: The tracer of the kit with the file of its spans.
        :type fx_span_file: SpanFile
        """
        actor, book_id, pages = await seeded_pages(fx_kit)
        await run_stage(fx_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))

        named = StageRun(stage=Stage.GEOMETRY, page_ids=tuple(page.id for page in pages))
        await run_stage(fx_kit, actor, book_id, named)

        # The spans of the first run end before the second run starts, so the file holds them first
        outcomes = [span.attributes[SpanAttribute.STEP_OUTCOME] for span in fx_span_file.spans(SpanName.STEP)]
        first, second = outcomes[: len(ORDER_KEYS)], outcomes[len(ORDER_KEYS) :]

        expect(first == [StepOutcome.RAN] * len(ORDER_KEYS))
        expect(second == [StepOutcome.CACHED] * len(ORDER_KEYS))
        expect(fx_kit.fake.runs == len(ORDER_KEYS))
        assert_expectations()

    async def test_a_step_the_processor_refuses_the_parameters_of_ends_failed(
        self, fx_kit: ProcessingKit, fx_span_file: SpanFile
    ) -> None:
        """Verify a step that leaves through an exception still has the outcome ``failed``, not none.

        The recipe is stored with a parameter the fake processor does not know, which the service of the recipes would
        have refused, so ``validate_params`` raises inside the ``step`` span before the version is looked for.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_span_file: The tracer of the kit with the file of its spans.
        :type fx_span_file: SpanFile
        """
        actor, book_id, _ = await seeded_pages(fx_kit)
        recipe = await fx_kit.recipe_of(actor, book_id, Stage.GEOMETRY, RecipeKind.TEXT)
        refused = evolve(recipe.steps[0], params=fx_kit.params(**{UNKNOWN_PARAMETER: 1}))
        await fx_kit.databases.open(book_id).change(
            lambda repos, _book_record: repos.recipes.update(evolve(recipe, steps=(refused,)))
        )

        await run_stage(fx_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))
        outcomes = [span.attributes.get(SpanAttribute.STEP_OUTCOME) for span in fx_span_file.spans(SpanName.STEP)]

        expect(outcomes == [StepOutcome.FAILED] * len(ORDER_KEYS))
        expect(fx_kit.fake.runs == 0)
        assert_expectations()
