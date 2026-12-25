"""Tests for the order of the image stages of a book: what each stage reads in it, and what setting it does."""

from typing import TYPE_CHECKING

import pytest
from attrs import evolve
from delayed_assert import assert_expectations, expect

from bookreviver.core.content import BookContent
from bookreviver.domain.errors import InvalidParametersError
from bookreviver.domain.jobs import StageRun
from bookreviver.domain.pages import RecipeKind
from bookreviver.domain.processors import OrderRuleKind, StageRule
from bookreviver.domain.recipes import RecipeDraft, Step
from bookreviver.domain.slices import SliceRequest
from bookreviver.domain.stages import Stage, StageOrder, StageState, StaleReason
from bookreviver.plugins.split.split_none import SplitNone
from bookreviver.services.recipes import DefaultRecipes, RecipeTemplate
from tests.harness.builders.domain import SPLIT_NONE, open_for
from tests.harness.builders.processing import ProcessingKit
from tests.harness.builders.spreads import run_stage
from tests.harness.fakes.processors import STRENGTH_PARAMETER, CleanupProcessor, FakeProcessor

if TYPE_CHECKING:
    from bookreviver.adapters.persistence.sqlalchemy.database import SqlDatabase
    from bookreviver.domain.accounts import Actor
    from bookreviver.domain.ids import BookId
    from bookreviver.domain.pages import Page
    from bookreviver.domain.stages import PageStage
    from tests.harness.builders.domain import BookOpener

pytestmark = pytest.mark.anyio

LAYOUT_KEY: str = 'layout.fake'
BACKGROUND_KEY: str = 'background.fake'
PICTURES_KEY: str = 'cleanup.pictures'
BACKGROUND_REASON: str = 'The fake background keeps the blocks of Layout.'
PICTURES_REASON: str = 'The fake cleanup keeps the pictures of Layout.'
# The strength under which the fake cleanup cannot work without Layout, and one under which it reads nothing of it
READS_LAYOUT: int = 2
READS_NOTHING: int = 1
BACKGROUND_FIRST: StageOrder = StageOrder((Stage.BACKGROUND, Stage.LAYOUT, Stage.CLEANUP))
CLEANUP_FIRST: StageOrder = StageOrder((Stage.CLEANUP, Stage.LAYOUT, Stage.BACKGROUND))
CLEANUP_SECOND: StageOrder = StageOrder((Stage.LAYOUT, Stage.CLEANUP, Stage.BACKGROUND))
IMAGE_STAGES: tuple[Stage, ...] = (Stage.GEOMETRY, *Stage.movable())


class LayoutProcessor(FakeProcessor):
    """A processor of the layout stage that copies the page."""

    spec = evolve(FakeProcessor.spec, key=LAYOUT_KEY, title='Fake layout', stage=Stage.LAYOUT)


class BackgroundProcessor(FakeProcessor):
    """A processor of the background stage that copies the page and usually reads the blocks of Layout."""

    spec = evolve(
        FakeProcessor.spec,
        key=BACKGROUND_KEY,
        title='Fake background',
        stage=Stage.BACKGROUND,
        after_stages=(StageRule(stage=Stage.LAYOUT, reason=BACKGROUND_REASON),),
    )


class PicturesProcessor(CleanupProcessor):
    """A processor of the cleanup stage that cannot work without Layout at one strength."""

    spec = evolve(
        CleanupProcessor.spec,
        key=PICTURES_KEY,
        title='Fake pictures',
        requires_after_stages=(
            StageRule(stage=Stage.LAYOUT, reason=PICTURES_REASON, when={STRENGTH_PARAMETER: READS_LAYOUT}),
        ),
    )


@pytest.fixture
def fx_stages_kit(fx_database: SqlDatabase, fx_open_book: BookOpener) -> ProcessingKit:
    """Build a kit whose catalogue has a processor of each image stage.

    :param fx_database: Database of the test.
    :type fx_database: SqlDatabase
    :param fx_open_book: Opens the books of the test with their databases.
    :type fx_open_book: BookOpener
    :returns: The kit.
    :rtype: ProcessingKit
    """
    processors = [SplitNone(), FakeProcessor(), LayoutProcessor(), BackgroundProcessor(), PicturesProcessor()]
    keys = {
        Stage.PAGE_SPLIT: SPLIT_NONE.key,
        Stage.GEOMETRY: FakeProcessor.spec.key,
        Stage.LAYOUT: LAYOUT_KEY,
        Stage.BACKGROUND: BACKGROUND_KEY,
        Stage.CLEANUP: PICTURES_KEY,
    }
    defaults = DefaultRecipes(
        {stage: dict.fromkeys(RecipeKind, RecipeTemplate(processor_keys=(key,))) for stage, key in keys.items()}
    )
    return ProcessingKit(fx_database, fx_open_book, processors=processors, defaults=defaults)


async def ran_image_stages(kit: ProcessingKit, strength: int = READS_NOTHING) -> tuple[Actor, BookId, Page]:
    """Seed a page and run each image stage on it once, in the default order.

    :param kit: The kit of the test.
    :type kit: ProcessingKit
    :param strength: Strength of the fake cleanup, which says whether it cannot work without Layout.
    :type strength: int
    :returns: The actor, the book and the page.
    :rtype: tuple[Actor, BookId, Page]
    """
    actor, book_id = await kit.seed_book()
    page, _ = await kit.seed_scan_page(book_id)
    await kit.seed_base_version(book_id, page)

    pictures = Step(processor_key=PICTURES_KEY, params={STRENGTH_PARAMETER: strength})
    await kit.edit_recipe(actor, book_id, Stage.CLEANUP, RecipeDraft(steps=[pictures]))

    for stage in IMAGE_STAGES:
        await run_stage(kit, actor, book_id, StageRun(stage=stage))

    return actor, book_id, page


async def records_of(kit: ProcessingKit, book_id: BookId, page: Page) -> dict[Stage, PageStage]:
    """Read the records of the image stages of a page, as committed.

    :param kit: The kit of the test.
    :type kit: ProcessingKit
    :param book_id: The book.
    :type book_id: BookId
    :param page: The page.
    :type page: Page
    :returns: The record of each image stage.
    :rtype: dict[Stage, PageStage]
    """
    records = await kit.databases.open(book_id).read(lambda repos: repos.page_stages.list_for_page(page.id))
    return {record.stage: record for record in records if record.stage in IMAGE_STAGES}


class TestStageOrder:
    """Tests for StageOrdering and the order a book reads its stages in."""

    async def test_a_book_keeps_the_default_order_until_it_is_given_another(self, fx_stages_kit: ProcessingKit) -> None:
        """Verify a new book reads Layout, Background and Cleanup after Geometry, and the order it is given after.

        :param fx_stages_kit: The kit of the test.
        :type fx_stages_kit: ProcessingKit
        """
        actor, book_id = await fx_stages_kit.seed_book()
        ordering = fx_stages_kit.stage_ordering()
        book = open_for(actor, book_id)

        before = await ordering.read(book)
        changed = await ordering.change(book, BACKGROUND_FIRST)
        after = await ordering.read(open_for(actor, book_id))

        expect((before.order, before.issues) == (StageOrder(), ()))
        expect(changed.order == after.order == BACKGROUND_FIRST)
        assert_expectations()

    async def test_a_book_whose_stages_were_never_opened_is_judged_by_the_recipes_they_start_with(
        self, fx_stages_kit: ProcessingKit
    ) -> None:
        """Verify an order of a new book is judged by the default steps of its stages, which are stored for it.

        :param fx_stages_kit: The kit of the test.
        :type fx_stages_kit: ProcessingKit
        """
        actor, book_id = await fx_stages_kit.seed_book()
        changed = await fx_stages_kit.stage_ordering().change(open_for(actor, book_id), BACKGROUND_FIRST)
        stored = await fx_stages_kit.databases.open(book_id).read(
            lambda repos: {recipe.stage for recipe in repos.recipes.list_all()}
        )
        expect(
            [(issue.processor_key, issue.kind, issue.other_stage) for issue in changed.issues]
            == [(BACKGROUND_KEY, OrderRuleKind.USUAL, Stage.LAYOUT)]
        )
        expect(stored == set(Stage.movable()))
        assert_expectations()

    async def test_a_moved_stage_reads_the_stage_before_it_and_the_moved_stages_go_out_of_date(
        self, fx_stages_kit: ProcessingKit
    ) -> None:
        """Verify Background first reads Geometry, Layout reads Background, and the three keep their versions, stale.

        :param fx_stages_kit: The kit of the test.
        :type fx_stages_kit: ProcessingKit
        """
        actor, book_id, page = await ran_image_stages(fx_stages_kit)

        before = await records_of(fx_stages_kit, book_id, page)
        changed = await fx_stages_kit.stage_ordering().change(open_for(actor, book_id), BACKGROUND_FIRST)
        after = await records_of(fx_stages_kit, book_id, page)

        reads = await fx_stages_kit.databases.open(book_id).read(
            lambda repos: {
                stage: BookContent(repos).pages.inputs(stage, [page.id])[page.id].stage for stage in Stage.movable()
            }
        )

        moved = Stage.movable()
        expect(reads == {Stage.BACKGROUND: Stage.GEOMETRY, Stage.LAYOUT: Stage.BACKGROUND, Stage.CLEANUP: Stage.LAYOUT})
        expect(all(before[stage].state is StageState.FRESH for stage in IMAGE_STAGES))

        expect(after[Stage.GEOMETRY] == before[Stage.GEOMETRY])
        expect(all(after[stage].state is StageState.STALE for stage in moved))
        expect(all(after[stage].stale_reason is StaleReason.STAGES for stage in moved))
        expect(all(after[stage].head_version_id == before[stage].head_version_id for stage in moved))
        expect(
            [(issue.processor_key, issue.kind, issue.other_stage) for issue in changed.issues]
            == [(BACKGROUND_KEY, OrderRuleKind.USUAL, Stage.LAYOUT)]
        )
        assert_expectations()

    async def test_only_the_stages_whose_stage_before_changed_go_out_of_date(
        self, fx_stages_kit: ProcessingKit
    ) -> None:
        """Verify Cleanup moved between Layout and Background leaves Layout as it was, takes the other two, and lists them so.

        :param fx_stages_kit: The kit of the test.
        :type fx_stages_kit: ProcessingKit
        """
        actor, book_id, page = await ran_image_stages(fx_stages_kit)
        before = await records_of(fx_stages_kit, book_id, page)

        await fx_stages_kit.stage_ordering().change(open_for(actor, book_id), CLEANUP_SECOND)
        after = await records_of(fx_stages_kit, book_id, page)
        listed = await fx_stages_kit.service().page_stages(open_for(actor, book_id), page.id, SliceRequest())

        expect(
            [record.stage for record in listed.items if record.stage in IMAGE_STAGES]
            == [Stage.GEOMETRY, *CLEANUP_SECOND.image]
        )
        expect(after[Stage.LAYOUT] == before[Stage.LAYOUT])
        expect(all(after[stage].stale_reason is StaleReason.STAGES for stage in (Stage.CLEANUP, Stage.BACKGROUND)))
        assert_expectations()

    async def test_the_same_order_again_takes_nothing_out_of_date(self, fx_stages_kit: ProcessingKit) -> None:
        """Verify an order the book has already writes nothing, so every stage stays up to date.

        :param fx_stages_kit: The kit of the test.
        :type fx_stages_kit: ProcessingKit
        """
        actor, book_id, page = await ran_image_stages(fx_stages_kit)
        database = fx_stages_kit.databases.open(book_id)
        before = await database.read(lambda repos: repos.book_record.get())

        await fx_stages_kit.stage_ordering().change(open_for(actor, book_id), StageOrder())
        after = await records_of(fx_stages_kit, book_id, page)
        kept = await database.read(lambda repos: repos.book_record.get())

        expect(kept == before)
        expect(all(record.state is StageState.FRESH for record in after.values()))
        assert_expectations()

    async def test_an_order_a_step_cannot_work_in_is_refused_and_the_book_keeps_its_own(
        self, fx_stages_kit: ProcessingKit
    ) -> None:
        """Verify Cleanup before Layout is refused while a cleanup step needs Layout, and nothing goes out of date.

        :param fx_stages_kit: The kit of the test.
        :type fx_stages_kit: ProcessingKit
        """
        actor, book_id, page = await ran_image_stages(fx_stages_kit, READS_LAYOUT)

        ordering = fx_stages_kit.stage_ordering()
        with pytest.raises(InvalidParametersError, match=PICTURES_REASON):
            await ordering.change(open_for(actor, book_id), CLEANUP_FIRST)

        kept = await ordering.read(open_for(actor, book_id))
        after = await records_of(fx_stages_kit, book_id, page)

        expect(kept.order == StageOrder())
        expect(all(record.state is StageState.FRESH for record in after.values()))
        assert_expectations()

    async def test_the_same_order_is_kept_when_the_step_reads_nothing_of_layout(
        self, fx_stages_kit: ProcessingKit
    ) -> None:
        """Verify Cleanup before Layout is kept while the parameters of the cleanup step read nothing of Layout.

        :param fx_stages_kit: The kit of the test.
        :type fx_stages_kit: ProcessingKit
        """
        actor, book_id, _ = await ran_image_stages(fx_stages_kit, READS_NOTHING)
        changed = await fx_stages_kit.stage_ordering().change(open_for(actor, book_id), CLEANUP_FIRST)
        assert changed.order == CLEANUP_FIRST
