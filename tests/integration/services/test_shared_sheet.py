"""Tests for the settling of the book in a run, which gives mixed recipes with a partly set sheet one format."""

from typing import TYPE_CHECKING

import pytest
from delayed_assert import assert_expectations, expect
from PIL import Image

from bookreviver.domain.changes import PageChanges
from bookreviver.domain.geometry import Rect
from bookreviver.domain.jobs import JobKind, JobState, StageRun
from bookreviver.domain.margins import NormalizeParam
from bookreviver.domain.pages import BlankFill, ContentType, NewPage, NewPageOrigin, PageKind, RecipeKind
from bookreviver.domain.recipes import RecipeDraft, Step
from bookreviver.domain.stages import PageStageKey, Stage, StageState
from bookreviver.domain.step_settings import BlankParam
from bookreviver.domain.text_scale import TypeParam
from bookreviver.domain.versions import PageSize, VersionData
from bookreviver.plugins.pages.blank import BlankPage
from bookreviver.services.run_follow_ups import RunFollowUps
from tests.harness.builders.domain import PAGES_BLANK, open_for
from tests.harness.builders.geometry_books import (
    NORMALIZE,
    SHEET_SIZE_PX,
    TEXT_SIZE,
    seed_kinds_book,
    sheet,
)
from tests.harness.builders.page_services import make_page_service
from tests.harness.builders.processing import open_book, stored_job
from tests.harness.builders.spreads import head_of, run_stage
from tests.harness.images.samples import PAPER

if TYPE_CHECKING:
    from bookreviver.core.book import Book
    from bookreviver.domain.accounts import Actor
    from bookreviver.domain.ids import BookId
    from bookreviver.domain.jobs import Job
    from bookreviver.domain.metadata import MetadataMap
    from bookreviver.domain.pages import Page
    from bookreviver.domain.stages import PageStage
    from bookreviver.domain.versions import PageVersion
    from bookreviver.ports.processing import StepInput, StepResult
    from tests.harness.builders.processing import ProcessingKit

pytestmark = pytest.mark.anyio

# Both axes are smaller than the selected paragraph and still leave printable space.
NARROW_WIDTH = 360
SHORT_HEIGHT = 480
FIRST = 0
LAST = 1
PRINT_DPI = 254
MARGIN_MM = 5
# Inner and outer margins of a text recipe that take more than the narrow width at the print resolution
WIDE_MARGIN_MM = 20
TOLERANCE_PX = 1
# A plate may have an unrelated setting retained from an earlier recipe.
PLATE_PITCH = 37.0
PLATE_GLYPH = 17.0
COMMON_SHEET = (1000, 1400)
# The parameters of Margins that place every page on the common sheet
ON_THE_COMMON_SHEET: MetadataMap = dict(
    zip((NormalizeParam.PAGE_WIDTH, NormalizeParam.PAGE_HEIGHT), COMMON_SHEET, strict=True)
)
# A leaf added to the book of a size of its own, smaller than every sheet of the tests
ADDED_LEAF = PageSize(width_px=500, height_px=500, dpi=None)
# The targets of the type Text size brings the text page to, which the plate must not change
TYPE_TARGETS: tuple[TypeParam, ...] = (TypeParam.LINE_HEIGHT, TypeParam.LETTER_HEIGHT, TypeParam.BOOK_DPI)
MIXED_ROLES = (PageKind.TEXT, PageKind.PLATE, PageKind.PLATE, PageKind.BLANK)
MARGINS = (
    NormalizeParam.MARGIN_TOP,
    NormalizeParam.MARGIN_BOTTOM,
    NormalizeParam.MARGIN_INNER,
    NormalizeParam.MARGIN_OUTER,
)


async def made_by(kit: ProcessingKit, book_id: BookId, version: PageVersion, key: str) -> PageVersion:
    """Follow the current version of a page back to the version an earlier step of its recipe made.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :param book_id: The book.
    :type book_id: BookId
    :param version: The current version of the stage.
    :type version: PageVersion
    :param key: Key of the processor of the earlier step.
    :type key: str
    :returns: The version the step made.
    :rtype: PageVersion
    """
    while version.processor.key != key:
        assert version.input_id is not None
        version = await kit.stored_version(book_id, version.input_id)
    return version


async def geometry_record(kit: ProcessingKit, book_id: BookId, page: Page) -> PageStage:
    """Read the committed record of the Geometry stage of a page.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :param book_id: The book.
    :type book_id: BookId
    :param page: The page.
    :type page: Page
    :returns: The record.
    :rtype: PageStage
    """
    key = PageStageKey(page.id, Stage.GEOMETRY)
    return await kit.databases.open(book_id).read(lambda repos: repos.page_stages.get(key))


async def fix_the_sheet(kit: ProcessingKit, actor: Actor, book_id: BookId) -> None:
    """Make Margins on the common sheet the one step of every recipe of Geometry, in place of the sheet the book chose.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :param actor: The owner of the book.
    :type actor: Actor
    :param book_id: The book.
    :type book_id: BookId
    """
    steps = [Step(processor_key=NORMALIZE, params=ON_THE_COMMON_SHEET)]
    for recipe in RecipeKind:
        await kit.edit_recipe(actor, book_id, Stage.GEOMETRY, RecipeDraft(steps=steps), kind=recipe)


async def run_losing_the_drawing(kit: ProcessingKit, actor: Actor, book_id: BookId) -> None:
    """Run Geometry over the book and cancel the drawing of the leaves the run queues, while it waits.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :param actor: The owner of the book.
    :type actor: Actor
    :param book_id: The book.
    :type book_id: BookId
    """
    redraw = RunFollowUps._redraw_leaves

    async def redraw_then_cancel(follow_ups: RunFollowUps, book: Book, run: Job) -> None:
        """Queue the drawing of the leaves as the run does, then cancel it while it waits.

        :param follow_ups: The jobs that follow from a run.
        :type follow_ups: RunFollowUps
        :param book: The open book.
        :type book: Book
        :param run: The run that ended.
        :type run: Job
        """
        await redraw(follow_ups, book, run)
        for job in kit.board.jobs(book_id, active=True):
            if job.kind is JobKind.PREPARE_PAGES and job.state is JobState.QUEUED:
                await kit.board.cancel(job.id)

    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(RunFollowUps, '_redraw_leaves', redraw_then_cancel)
        await run_stage(kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))


def size_of(version: PageVersion) -> tuple[int, int]:
    """Read the width and the height a version records.

    :param version: The version.
    :type version: PageVersion
    :returns: The width and the height in pixels.
    :rtype: tuple[int, int]
    """
    size = PageSize.from_data(version.data)
    assert size is not None
    return size.width_px, size.height_px


def text_and_plate(image: int = FIRST) -> list[tuple[PageKind, Image.Image]]:
    """Give a text page and a plate, each a scan of one sheet.

    :param image: The sheet of the plate, the text page always showing the first one.
    :type image: int
    :returns: The kinds and scans of the two pages, in book order.
    :rtype: list[tuple[PageKind, Image.Image]]
    """
    return [(PageKind.TEXT, sheet(FIRST)), (PageKind.PLATE, sheet(image))]


class TestSettleBook:
    """Tests for RecipeRun.settle_book, driven through runs of the Geometry stage."""

    @pytest.mark.parametrize('fixed', [NormalizeParam.PAGE_WIDTH, NormalizeParam.PAGE_HEIGHT])
    @pytest.mark.parametrize('owner', [RecipeKind.TEXT, RecipeKind.COLOR_PICTURE])
    @pytest.mark.parametrize('dpi', [0, PRINT_DPI])
    async def test_one_fixed_axis_controls_the_other_for_every_recipe(
        self, fx_cv_kit: ProcessingKit, fixed: NormalizeParam, owner: RecipeKind, dpi: int
    ) -> None:
        """Verify the actual painted sheet on the first run, a repeated run and one page alone.

        :param fx_cv_kit: Real processing services with isolated files.
        :type fx_cv_kit: ProcessingKit
        :param fixed: Sheet axis specified on one recipe only.
        :type fixed: NormalizeParam
        :param owner: Recipe supplying the fixed dimension.
        :type owner: RecipeKind
        :param dpi: Physical scale or zero for a book without metadata.
        :type dpi: int
        """
        kit = fx_cv_kit
        requested = NARROW_WIDTH if fixed is NormalizeParam.PAGE_WIDTH else SHORT_HEIGHT
        margins: MetadataMap = dict.fromkeys(MARGINS, MARGIN_MM)
        params = {RecipeKind.TEXT: margins, RecipeKind.COLOR_PICTURE: margins, owner: {**margins, fixed: requested}}
        types: dict[RecipeKind, MetadataMap] = {owner: {TypeParam.BOOK_DPI: dpi}}
        actor, book_id, pages = await seed_kinds_book(kit, pages=text_and_plate(), params=params, types=types)

        frames = []
        sizes = []
        for selection in (None, None, (pages[FIRST].id,), (pages[LAST].id,)):
            await run_stage(kit, actor, book_id, StageRun(stage=Stage.GEOMETRY, page_ids=selection))

            for page in pages:
                version = await head_of(kit, book_id, page, Stage.GEOMETRY)
                assert version.params[fixed] == requested
                sizes.append((version.data[VersionData.WIDTH_PX], version.data[VersionData.HEIGHT_PX]))

                frame = Rect.from_data(version.data[VersionData.CONTENT_FRAME])
                placed = Rect.from_data(version.data[VersionData.SCAN_FRAME])
                frames.append(frame)

                assert placed.width == pytest.approx(frame.width, abs=TOLERANCE_PX)
                assert placed.height == pytest.approx(frame.height, abs=TOLERANCE_PX)

        assert len(set(sizes)) == 1
        assert all(frame == frames[FIRST] for frame in frames)

    async def test_a_fixed_width_the_margins_of_another_recipe_fill_fails_the_run(
        self, fx_cv_kit: ProcessingKit
    ) -> None:
        """Verify the run fails with the side and the margins named when the inherited width cannot hold the margins.

        :param fx_cv_kit: Real processing services with isolated files.
        :type fx_cv_kit: ProcessingKit
        """
        kit = fx_cv_kit
        params: dict[RecipeKind, MetadataMap] = {
            RecipeKind.COLOR_PICTURE: {**dict.fromkeys(MARGINS, MARGIN_MM), NormalizeParam.PAGE_WIDTH: NARROW_WIDTH},
            RecipeKind.TEXT: dict.fromkeys((NormalizeParam.MARGIN_INNER, NormalizeParam.MARGIN_OUTER), WIDE_MARGIN_MM),
        }
        types: dict[RecipeKind, MetadataMap] = {RecipeKind.COLOR_PICTURE: {TypeParam.BOOK_DPI: PRINT_DPI}}
        actor, book_id, _ = await seed_kinds_book(kit, pages=text_and_plate(), params=params, types=types)

        job = await kit.service().start_run(
            open_for(actor, book_id), Stage.GEOMETRY, StageRun(stage=Stage.GEOMETRY), asker=actor
        )
        await kit.work_queue()

        ended = stored_job(kit, job.id)
        assert (ended.state, ended.error) == (
            JobState.FAILED,
            'The fixed page_width of 360 px leaves no room for content after 40 mm of margins (400 px).',
        )

    @pytest.mark.parametrize('fixed_plate', [False, True])
    async def test_unrelated_plate_type_cannot_change_repeated_text_placement(
        self, fx_cv_kit: ProcessingKit, *, fixed_plate: bool
    ) -> None:
        """Use the plate as a size reference only, even when it is the only untouched page.

        :param fx_cv_kit: Real OpenCV services.
        :type fx_cv_kit: ProcessingKit
        :param fixed_plate: Whether the plate skips the first pass entirely.
        :type fixed_plate: bool
        """
        kit = fx_cv_kit
        plate: MetadataMap = {
            TypeParam.KEEP_TYPE: True,
            TypeParam.LINE_HEIGHT: PLATE_PITCH,
            TypeParam.LETTER_HEIGHT: PLATE_GLYPH,
        }
        sheet_of_plate: MetadataMap = {}

        if fixed_plate:
            plate = {**plate, TypeParam.BOOK_DPI: PRINT_DPI}
            sheet_of_plate = dict(
                zip((NormalizeParam.PAGE_WIDTH, NormalizeParam.PAGE_HEIGHT), COMMON_SHEET, strict=True)
            )

        actor, book_id, (text, picture) = await seed_kinds_book(
            kit,
            pages=text_and_plate(LAST),
            params={RecipeKind.COLOR_PICTURE: sheet_of_plate},
            types={RecipeKind.COLOR_PICTURE: plate},
        )

        targets = []
        for selection in (None, None, (text.id, picture.id), (text.id,), (picture.id,), None):
            await run_stage(kit, actor, book_id, StageRun(stage=Stage.GEOMETRY, page_ids=selection))

            version = await head_of(kit, book_id, text, Stage.GEOMETRY)
            other = await head_of(kit, book_id, picture, Stage.GEOMETRY)
            text_type = await made_by(kit, book_id, version, TEXT_SIZE)
            plate_type = await made_by(kit, book_id, other, TEXT_SIZE)
            assert plate_type.params[TypeParam.LINE_HEIGHT] == PLATE_PITCH

            frame = Rect.from_data(version.data[VersionData.CONTENT_FRAME])
            opposite = Rect.from_data(other.data[VersionData.CONTENT_FRAME])
            assert (frame.width, frame.height) == (opposite.width, opposite.height)
            assert frame.left + frame.width + opposite.left == pytest.approx(version.data[VersionData.WIDTH_PX])

            targets.append(tuple(text_type.params[field] for field in TYPE_TARGETS))

        assert len(set(targets)) == 1, targets

    async def test_independent_axes_cover_blank_and_picture_pages(self, fx_cv_kit: ProcessingKit) -> None:
        """Combine dimensions from different plates even when a blank page supplies no box.

        :param fx_cv_kit: Real OpenCV services.
        :type fx_cv_kit: ProcessingKit
        """
        kit = fx_cv_kit
        scans = [
            (kind, Image.new('L', SHEET_SIZE_PX, PAPER) if kind is PageKind.BLANK else sheet(FIRST))
            for kind in MIXED_ROLES
        ]

        width, height = COMMON_SHEET
        params: dict[RecipeKind, MetadataMap] = {
            RecipeKind.COLOR_PICTURE: {NormalizeParam.PAGE_WIDTH: width},
            RecipeKind.BW_PICTURE: {NormalizeParam.PAGE_HEIGHT: height},
        }
        types: dict[RecipeKind, MetadataMap] = {
            RecipeKind.COLOR_PICTURE: {TypeParam.BOOK_DPI: PRINT_DPI, TypeParam.KEEP_TYPE: True},
            RecipeKind.BW_PICTURE: {TypeParam.KEEP_TYPE: True},
        }

        actor, book_id, pages = await seed_kinds_book(kit, pages=scans, params=params, types=types)
        text, _, mono, blank = pages

        await make_page_service((kit.events, kit.board)).update(
            open_for(actor, book_id), mono.id, PageChanges(content_type=ContentType.BW_PICTURE)
        )

        for selection in (None, (text.id, blank.id), (blank.id,), (mono.id,), None):
            await run_stage(kit, actor, book_id, StageRun(stage=Stage.GEOMETRY, page_ids=selection))

            for page in pages:
                version = await head_of(kit, book_id, page, Stage.GEOMETRY)
                assert (version.data[VersionData.WIDTH_PX], version.data[VersionData.HEIGHT_PX]) == COMMON_SHEET


class TestLeavesFollowTheSheet:
    """Tests for the leaves of a book after a run of Geometry places its pages on a sheet the book chose."""

    async def test_a_leaf_is_drawn_again_on_the_sheet_the_run_placed_the_pages_on(
        self, fx_cv_kit: ProcessingKit
    ) -> None:
        """Verify a leaf drawn of the median size of the scans takes the sheet, and its Geometry passes it, fresh.

        The run that passes the leaf has the owner of the run before it, so its steps send the keys of that account.

        :param fx_cv_kit: Real OpenCV services.
        :type fx_cv_kit: ProcessingKit
        """
        kit = fx_cv_kit
        scans = [(PageKind.TEXT, sheet(FIRST)), (PageKind.BLANK, Image.new('L', SHEET_SIZE_PX, PAPER))]
        actor, book_id, (text, blank) = await seed_kinds_book(kit, pages=scans, params={})

        await make_page_service((kit.events, kit.board)).set_blank_fill(
            open_for(actor, book_id), [blank.id], BlankFill.WHITE
        )
        await kit.work_queue()
        drawn = await head_of(kit, book_id, blank, Stage.PAGE_ORDER)

        await run_stage(kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))

        placed = await head_of(kit, book_id, text, Stage.GEOMETRY)
        leaf = await head_of(kit, book_id, blank, Stage.PAGE_ORDER)
        passed = await head_of(kit, book_id, blank, Stage.GEOMETRY)
        record = await geometry_record(kit, book_id, blank)
        sheet_of_book = (placed.data[VersionData.WIDTH_PX], placed.data[VersionData.HEIGHT_PX])
        runs = [job for job in kit.board.put_jobs if job.kind is JobKind.RUN_STAGE and job.stage is Stage.GEOMETRY]

        expect((drawn.data[VersionData.WIDTH_PX], drawn.data[VersionData.HEIGHT_PX]) != sheet_of_book)
        expect((leaf.data[VersionData.WIDTH_PX], leaf.data[VersionData.HEIGHT_PX]) == sheet_of_book)
        expect(leaf.processor == PAGES_BLANK)

        expect((passed.data[VersionData.WIDTH_PX], passed.data[VersionData.HEIGHT_PX]) == sheet_of_book)
        expect(record.state is StageState.FRESH)
        expect([job.owner for job in runs] == [actor.account_id] * 2)
        assert_expectations()

    async def test_a_leaf_whose_drawing_was_cancelled_reaches_the_sheet_with_the_next_run(
        self, fx_cv_kit: ProcessingKit
    ) -> None:
        """Verify a leaf of the sheet left waiting by a cancelled drawing is drawn and passed by the next run.

        :param fx_cv_kit: Real OpenCV services.
        :type fx_cv_kit: ProcessingKit
        """
        kit = fx_cv_kit
        scans = [(PageKind.TEXT, sheet(FIRST)), (PageKind.BLANK, Image.new('L', SHEET_SIZE_PX, PAPER))]
        actor, book_id, (text, blank) = await seed_kinds_book(kit, pages=scans, params={})

        await make_page_service((kit.events, kit.board)).set_blank_fill(
            open_for(actor, book_id), [blank.id], BlankFill.WHITE
        )
        await kit.work_queue()

        await run_losing_the_drawing(kit, actor, book_id)
        stuck = await head_of(kit, book_id, blank, Stage.PAGE_ORDER)

        await run_stage(kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))

        placed = await head_of(kit, book_id, text, Stage.GEOMETRY)
        leaf = await head_of(kit, book_id, blank, Stage.PAGE_ORDER)
        passed = await head_of(kit, book_id, blank, Stage.GEOMETRY)
        sheet_of_book = (placed.data[VersionData.WIDTH_PX], placed.data[VersionData.HEIGHT_PX])

        expect((stuck.data[VersionData.WIDTH_PX], stuck.data[VersionData.HEIGHT_PX]) != sheet_of_book)
        expect((leaf.data[VersionData.WIDTH_PX], leaf.data[VersionData.HEIGHT_PX]) == sheet_of_book)
        expect((passed.data[VersionData.WIDTH_PX], passed.data[VersionData.HEIGHT_PX]) == sheet_of_book)
        expect((await geometry_record(kit, book_id, blank)).state is StageState.FRESH)
        assert_expectations()

    async def test_a_leaf_that_cannot_be_drawn_ends_the_queue_after_one_attempt_for_each_run(
        self, fx_cv_kit: ProcessingKit, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify a run tries to draw a leaf of the sheet once and puts no run behind the run of the leaves.

        :param fx_cv_kit: Real OpenCV services.
        :type fx_cv_kit: ProcessingKit
        :param monkeypatch: Makes every leaf of the sheet fail to be drawn.
        :type monkeypatch: pytest.MonkeyPatch
        """
        kit = fx_cv_kit
        scans = [(PageKind.TEXT, sheet(FIRST)), (PageKind.BLANK, Image.new('L', SHEET_SIZE_PX, PAPER))]
        actor, book_id, (_, blank) = await seed_kinds_book(kit, pages=scans, params={})

        await make_page_service((kit.events, kit.board)).set_blank_fill(
            open_for(actor, book_id), [blank.id], BlankFill.WHITE
        )
        await kit.work_queue()
        drawn = await head_of(kit, book_id, blank, Stage.PAGE_ORDER)

        draw = BlankPage.run

        def refuse_another_size(processor: BlankPage, step_input: StepInput) -> StepResult:
            """Draw the leaf of the size the book had before the run, and fail on any other.

            :param processor: The processor of blank leaves.
            :type processor: BlankPage
            :param step_input: The step, whose parameters give the size of the leaf.
            :type step_input: StepInput
            :returns: The leaf.
            :rtype: StepResult
            :raises OSError: If the leaf is of another size.
            """
            if step_input.params.get(VersionData.WIDTH_PX) != drawn.data[VersionData.WIDTH_PX]:
                raise OSError(step_input.workdir)
            return draw(processor, step_input)

        monkeypatch.setattr(BlankPage, 'run', refuse_another_size)
        before = len(kit.board.put_jobs)
        for _ in range(2):
            await run_stage(kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))

        # Each run draws the leaf once and passes the leaves once, and the run of the leaves draws none again
        put = kit.board.put_jobs[before:]
        runs = [job.asked(StageRun) for job in put if job.kind is JobKind.RUN_STAGE]
        expect(sum(job.kind is JobKind.PREPARE_PAGES for job in put) == 2)
        expect([run.follows_sheet for run in runs] == [False, True, False, True])
        expect(await head_of(kit, book_id, blank, Stage.PAGE_ORDER) == drawn)
        assert_expectations()

    async def test_a_leaf_chosen_while_the_run_waits_comes_out_of_it_on_the_sheet(
        self, fx_cv_kit: ProcessingKit
    ) -> None:
        """Verify the leaves are drawn before the stage passes them, though the choice queued the drawing behind the run.

        :param fx_cv_kit: Real OpenCV services.
        :type fx_cv_kit: ProcessingKit
        """
        kit = fx_cv_kit
        paper = Image.new('L', SHEET_SIZE_PX, PAPER)
        scans = [(PageKind.TEXT, sheet(FIRST)), (PageKind.BLANK, paper), (PageKind.BLANK, paper)]
        actor, book_id, (text, *blanks) = await seed_kinds_book(kit, pages=scans, params={})

        pages = make_page_service((kit.events, kit.board))
        await pages.set_blank_fill(open_for(actor, book_id), [blanks[0].id], BlankFill.WHITE)
        await kit.work_queue()

        await kit.service().start_run(
            open_for(actor, book_id), Stage.GEOMETRY, StageRun(stage=Stage.GEOMETRY), asker=actor
        )
        await pages.set_blank_fill(open_for(actor, book_id), [blanks[1].id], BlankFill.WHITE)
        await kit.work_queue()

        placed = await head_of(kit, book_id, text, Stage.GEOMETRY)
        sheet_of_book = (placed.data[VersionData.WIDTH_PX], placed.data[VersionData.HEIGHT_PX])
        for blank in blanks:
            passed = await head_of(kit, book_id, blank, Stage.GEOMETRY)
            record = await geometry_record(kit, book_id, blank)
            expect((passed.data[VersionData.WIDTH_PX], passed.data[VersionData.HEIGHT_PX]) == sheet_of_book)
            expect(record.state is StageState.FRESH)

        assert_expectations()

    async def test_a_leaf_of_the_paper_whose_drawing_was_lost_keeps_the_pages_of_its_paper(
        self, fx_cv_kit: ProcessingKit, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify the next run draws a leaf left waiting with the paper of the pages it named, which the collection kept.

        The run that placed the pages on the new sheet replaced the versions the leaf takes the paper of, and the
        collection it queued would delete them while the leaf still has to read them.

        :param fx_cv_kit: Real OpenCV services.
        :type fx_cv_kit: ProcessingKit
        :param monkeypatch: Records the pages of the paper each drawing of a leaf reads.
        :type monkeypatch: pytest.MonkeyPatch
        """
        kit = fx_cv_kit
        paper = Image.new('L', SHEET_SIZE_PX, PAPER)
        scans = [(PageKind.TEXT, sheet(FIRST)), (PageKind.BLANK, paper), (PageKind.TEXT, sheet(LAST))]
        actor, book_id, (_, blank, _) = await seed_kinds_book(kit, pages=scans, params={})
        await run_stage(kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))

        await make_page_service((kit.events, kit.board)).set_blank_fill(
            open_for(actor, book_id), [blank.id], BlankFill.PAPER
        )
        await kit.work_queue()
        chosen = await head_of(kit, book_id, blank, Stage.PAGE_ORDER)

        await fix_the_sheet(kit, actor, book_id)
        await run_losing_the_drawing(kit, actor, book_id)

        draw = BlankPage.run
        drawn: list[tuple[int, int]] = []

        def count_the_paper(processor: BlankPage, step_input: StepInput) -> StepResult:
            """Draw the leaf, recording its width and how many pages of the paper it read.

            :param processor: The processor of blank leaves.
            :type processor: BlankPage
            :param step_input: The step, whose references are the images of the pages of the paper.
            :type step_input: StepInput
            :returns: The leaf.
            :rtype: StepResult
            """
            drawn.append((step_input.params[VersionData.WIDTH_PX], len(step_input.references)))
            return draw(processor, step_input)

        monkeypatch.setattr(BlankPage, 'run', count_the_paper)
        await run_stage(kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))

        leaf = await head_of(kit, book_id, blank, Stage.PAGE_ORDER)
        passed = await head_of(kit, book_id, blank, Stage.GEOMETRY)
        expect(size_of(chosen) != COMMON_SHEET)
        expect((size_of(leaf), size_of(passed)) == (COMMON_SHEET, COMMON_SHEET))

        # The one drawing of the leaf of the sheet read every page of the paper the chosen leaf named
        paper_from = chosen.params[BlankParam.PAPER_FROM]
        expect(leaf.params[BlankParam.PAPER_FROM] == paper_from)
        expect(drawn == [(COMMON_SHEET[0], len(paper_from))])
        assert_expectations()

    async def test_an_added_leaf_left_waiting_is_drawn_by_a_run_that_finds_every_page_fresh(
        self, fx_cv_kit: ProcessingKit
    ) -> None:
        """Verify a run that processes no page still draws the leaf an earlier run left waiting, and only once.

        Margins on a fixed sheet is the one step, so the second run finds the text page fresh, and the added leaf too,
        since the run of the leaves passed the leaf it had.

        :param fx_cv_kit: Real OpenCV services.
        :type fx_cv_kit: ProcessingKit
        """
        kit = fx_cv_kit
        actor, book_id, (text,) = await seed_kinds_book(kit, pages=[(PageKind.TEXT, sheet(FIRST))], params={})
        await fix_the_sheet(kit, actor, book_id)
        added = await make_page_service((kit.events, kit.board)).add(
            open_for(actor, book_id), NewPage(origin=NewPageOrigin.BLANK, kind=PageKind.BLANK, size=ADDED_LEAF)
        )
        await kit.work_queue()

        await run_losing_the_drawing(kit, actor, book_id)
        stuck = await head_of(kit, book_id, added.page, Stage.PAGE_ORDER)
        fresh = (await geometry_record(kit, book_id, text)).state is StageState.FRESH

        await run_stage(kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))
        before = len(kit.board.put_jobs)
        await run_stage(kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))

        put = [job.kind for job in kit.board.put_jobs[before:]]
        expect(fresh)
        expect(size_of(stuck) == (ADDED_LEAF.width_px, ADDED_LEAF.height_px))
        expect(JobKind.PREPARE_PAGES not in put)

        leaf = await head_of(kit, book_id, added.page, Stage.PAGE_ORDER)
        passed = await head_of(kit, book_id, added.page, Stage.GEOMETRY)
        expect((size_of(leaf), size_of(passed)) == (COMMON_SHEET, COMMON_SHEET))
        expect((await geometry_record(kit, book_id, added.page)).state is StageState.FRESH)
        assert_expectations()

    async def test_a_run_that_stops_before_the_sheet_leaves_the_leaves_as_they_were(
        self, fx_cv_kit: ProcessingKit
    ) -> None:
        """Verify a run of another page through Text size draws no leaf and leaves the stage of a waiting leaf whole.

        :param fx_cv_kit: Real OpenCV services.
        :type fx_cv_kit: ProcessingKit
        """
        kit = fx_cv_kit
        paper = Image.new('L', SHEET_SIZE_PX, PAPER)
        scans = [(PageKind.TEXT, sheet(FIRST)), (PageKind.BLANK, paper), (PageKind.BLANK, paper)]
        actor, book_id, (_, blank, other) = await seed_kinds_book(kit, pages=scans, params={})

        await make_page_service((kit.events, kit.board)).set_blank_fill(
            open_for(actor, book_id), [blank.id], BlankFill.WHITE
        )
        await kit.work_queue()
        await run_losing_the_drawing(kit, actor, book_id)
        before = await geometry_record(kit, book_id, blank)
        stuck = await head_of(kit, book_id, blank, Stage.PAGE_ORDER)

        recipe = await kit.recipes.of_kind(await open_book(kit, book_id), Stage.GEOMETRY, RecipeKind.BLANK)
        through = StageRun(stage=Stage.GEOMETRY, page_ids=(other.id,), through_step_id=recipe.steps[0].step_id)
        jobs = len(kit.board.put_jobs)
        await run_stage(kit, actor, book_id, through)

        after = await geometry_record(kit, book_id, blank)
        expect((before.state, before.through_step_id) == (StageState.FRESH, None))
        expect((after.state, after.through_step_id) == (StageState.FRESH, None))

        put = [job.kind for job in kit.board.put_jobs[jobs:]]
        expect(await head_of(kit, book_id, blank, Stage.PAGE_ORDER) == stuck)
        expect(JobKind.PREPARE_PAGES not in put)
        assert_expectations()
