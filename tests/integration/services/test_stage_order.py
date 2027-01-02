"""Tests for the order of the image stages of a book: what each stage reads in it, and what setting it does."""

import itertools
from typing import TYPE_CHECKING

import numpy as np
import pytest
from attrs import evolve
from delayed_assert import assert_expectations, expect
from PIL import Image

from bookreviver.core.content import BookContent
from bookreviver.domain.errors import InvalidParametersError
from bookreviver.domain.geometry import LayoutRegion, Rect, Regions
from bookreviver.domain.jobs import StageRun
from bookreviver.domain.layout import BlockKind
from bookreviver.domain.page_steps import NewPageEdit
from bookreviver.domain.pages import RecipeKind
from bookreviver.domain.processors import OrderRuleKind, StageRule
from bookreviver.domain.recipes import OrderMode, RecipeDraft, Step
from bookreviver.domain.slices import SliceRequest
from bookreviver.domain.stages import Stage, StageOrder, StageState, StaleReason
from bookreviver.domain.step_values import ValueScope
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.background.paper import Paper
from bookreviver.plugins.cleanup.binarize import MIXED_WITH_LAYOUT_PICTURES, Binarize
from bookreviver.plugins.layout.blocks import Layout
from bookreviver.plugins.split.split_none import SplitNone
from bookreviver.services.recipes import DefaultRecipes, RecipeTemplate
from tests.harness.builders.domain import SPLIT_NONE, open_for
from tests.harness.builders.geometry_books import on, strength_field
from tests.harness.builders.page_steps import address_of
from tests.harness.builders.processing import ProcessingKit
from tests.harness.builders.spreads import book_of, head_of, run_stage, use_recipe
from tests.harness.fakes.processors import STRENGTH_PARAMETER, CleanupProcessor, FakeProcessor
from tests.harness.images.samples import png_bytes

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
GROUP: str = 'Plates'
# A strength of the fake background other than the one it ran with, which a change of its recipe sets
OTHER_STRENGTH: int = 3
IMAGE_STAGES: tuple[Stage, ...] = (Stage.GEOMETRY, *Stage.movable())
# A blank sheet with one line of print, and a picture that Layout marks where the paper is blank, so that only Layout
# can have put it there
SHEET_SIZE: tuple[int, int] = (480, 320)
PAPER_TONE: int = 250
INK_TONE: int = 20
PRINT_LINE = np.s_[300:310, 40:280]
DRAWN_PICTURE: LayoutRegion = LayoutRegion(kind=BlockKind.PICTURE, rect=Rect(left=60, top=100, width=200, height=100))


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


async def cleanup_step_of(kit: ProcessingKit, book_id: BookId, page: Page) -> Step:
    """Read the step of the cleanup recipe of the kind of a page.

    :param kit: The kit of the test.
    :type kit: ProcessingKit
    :param book_id: The book.
    :type book_id: BookId
    :param page: The page.
    :type page: Page
    :returns: The one step of the recipe.
    :rtype: Step
    """
    recipes = await kit.databases.open(book_id).read(lambda repos: repos.recipes.list_for_stage(Stage.CLEANUP))
    (step,) = next(recipe for recipe in recipes if recipe.kind is page.recipe_kind).steps
    return step


class TestStageOrderOfPageSettings:
    """Tests for the order of the stages judged by the parameters the steps run with on the pages."""

    @pytest.mark.parametrize('scope', [ValueScope.PAGES, ValueScope.GROUP], ids=['page', 'group'])
    async def test_a_value_that_makes_the_step_need_layout_refuses_the_order(
        self, fx_stages_kit: ProcessingKit, scope: ValueScope
    ) -> None:
        """Verify a page or a group that runs the cleanup step so that it needs Layout refuses Cleanup before Layout.

        The recipe runs the step under parameters that read nothing of Layout, so only the value of the page or of its
        group breaks the rule.

        :param fx_stages_kit: The kit of the test.
        :type fx_stages_kit: ProcessingKit
        :param scope: The part of the pages the value is for.
        :type scope: ValueScope
        """
        actor, book_id, page = await ran_image_stages(fx_stages_kit, READS_NOTHING)
        step = await cleanup_step_of(fx_stages_kit, book_id, page)
        if scope is ValueScope.GROUP:
            await fx_stages_kit.databases.open(book_id).change(
                lambda repos, _book_record: repos.pages.update(evolve(repos.pages.get(page.id), group_label=GROUP))
            )

        target = on(scope, page) if scope is ValueScope.PAGES else on(scope, label=GROUP)
        field = strength_field(step.step_id, target)
        await fx_stages_kit.page_settings().change(open_for(actor, book_id), field, READS_LAYOUT)

        ordering = fx_stages_kit.stage_ordering()
        with pytest.raises(InvalidParametersError, match=f'{RecipeKind.TEXT.label}: {PICTURES_REASON}'):
            await ordering.change(open_for(actor, book_id), CLEANUP_FIRST)

        kept = await ordering.read(open_for(actor, book_id))
        assert kept.order == StageOrder()

    async def test_a_run_brings_a_stage_the_book_puts_earlier_up_to_date_first(
        self, fx_stages_kit: ProcessingKit
    ) -> None:
        """Verify a run of Layout in a book that puts Background first runs the changed Background before it.

        The record of Layout stays fresh when the recipe of Background changes, so only a run that reads the order of
        the book takes the page and refreshes Background, which the default order puts after Layout.

        :param fx_stages_kit: The kit of the test.
        :type fx_stages_kit: ProcessingKit
        """
        actor, book_id, page = await ran_image_stages(fx_stages_kit)
        await fx_stages_kit.stage_ordering().change(open_for(actor, book_id), BACKGROUND_FIRST)
        for stage in BACKGROUND_FIRST.image:
            await run_stage(fx_stages_kit, actor, book_id, StageRun(stage=stage))
        ran = await head_of(fx_stages_kit, book_id, page, Stage.BACKGROUND)

        changed = Step(processor_key=BACKGROUND_KEY, params={STRENGTH_PARAMETER: OTHER_STRENGTH})
        await fx_stages_kit.edit_recipe(actor, book_id, Stage.BACKGROUND, RecipeDraft(steps=[changed]))
        await run_stage(fx_stages_kit, actor, book_id, StageRun(stage=Stage.LAYOUT))

        records = await records_of(fx_stages_kit, book_id, page)
        background = await head_of(fx_stages_kit, book_id, page, Stage.BACKGROUND)
        layout = await head_of(fx_stages_kit, book_id, page, Stage.LAYOUT)

        expect(records[Stage.BACKGROUND].state is StageState.FRESH)
        expect(background.id != ran.id)
        expect(layout.input_id == background.id)
        assert_expectations()


class TestLayoutPicturesReachCleanup:
    """A mixed cleanup after Layout keeps in tones the pictures of Layout, whichever stage stands between them."""

    @pytest.mark.parametrize('order', [StageOrder(), CLEANUP_SECOND], ids=['background-between', 'cleanup-next'])
    async def test_mixed_cleanup_reads_the_pictures_of_layout(
        self, fx_cv_kit: ProcessingKit, fx_open_book: BookOpener, order: StageOrder
    ) -> None:
        """Verify the picture Layout was given by hand reaches a mixed binarization in both orders.

        Every stage runs first in the default order, so that a run in another order finds a version of each stage and
        reads the stage before it in the order of the book only if the engine follows that order.

        :param fx_cv_kit: The services over the real processors.
        :type fx_cv_kit: ProcessingKit
        :param fx_open_book: Open a book for edits.
        :type fx_open_book: BookOpener
        :param order: The order of the image stages of the book.
        :type order: StageOrder
        """
        actor, book_id = await fx_cv_kit.seed_book()
        scan = np.full(SHEET_SIZE, PAPER_TONE, dtype=np.uint8)
        scan[PRINT_LINE] = INK_TONE
        await fx_cv_kit.seed_scan_page(book_id, image=png_bytes(Image.fromarray(scan)))

        await use_recipe(fx_cv_kit, actor, book_id, Stage.PAGE_SPLIT, SPLIT_NONE.key)
        await run_stage(fx_cv_kit, actor, book_id, StageRun(stage=Stage.PAGE_SPLIT))
        (page,) = await book_of(book_id, databases=fx_cv_kit.databases)

        await use_recipe(fx_cv_kit, actor, book_id, Stage.LAYOUT, Layout.spec.key)
        key = await fx_cv_kit.edit_key(book_id, page, Stage.LAYOUT, Layout.spec.key)
        drawn = NewPageEdit(kind=Regions.editor, geometry=Regions(zones=(), blocks=(DRAWN_PICTURE,)))
        await fx_cv_kit.edits().save(fx_open_book(actor, book_id), address_of(key), drawn, None)

        await use_recipe(fx_cv_kit, actor, book_id, Stage.BACKGROUND, Paper.spec.key)
        mixed = Step(processor_key=Binarize.spec.key, params=dict(MIXED_WITH_LAYOUT_PICTURES))
        await fx_cv_kit.edit_recipe(actor, book_id, Stage.CLEANUP, RecipeDraft(steps=[mixed], order=OrderMode.FREE))

        for stage in StageOrder().image:
            await run_stage(fx_cv_kit, actor, book_id, StageRun(stage=stage))

        await fx_cv_kit.stage_ordering().change(open_for(actor, book_id), order)
        for stage in order.image:
            await run_stage(fx_cv_kit, actor, book_id, StageRun(stage=stage))

        heads = {stage: await head_of(fx_cv_kit, book_id, page, stage) for stage in order.image}
        pictures = Regions.from_data(heads[Stage.LAYOUT].data[VersionData.PICTURE_REGIONS]).zones
        cleanup = heads[Stage.CLEANUP].data

        expect(bool(pictures))
        expect(VersionData.PICTURE_REGIONS in cleanup)
        expect(Regions.from_data(cleanup.get(VersionData.PICTURE_REGIONS, {})).zones == pictures)
        for earlier, later in itertools.pairwise(order.image):
            expect(heads[later].input_id == heads[earlier].id, f'{later} reads {earlier}')
        assert_expectations()
