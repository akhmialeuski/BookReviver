"""Tests for Margins on a whole book, with the real OpenCV plugins: one page size and the work of the user on a page.

The sheets are scans with a block of text of another size on each, as the pages of a book without Select content are.
The recipe is the one step, Margins, with the parameters a book starts with, so the page size is 0 and no press of
"Measure the book" gives it a value.
"""

from typing import TYPE_CHECKING

import pytest
from delayed_assert import assert_expectations, expect
from PIL import Image

from bookreviver.domain.geometry import ContentBox, Rect, TransformKind
from bookreviver.domain.jobs import Progress, StageRun
from bookreviver.domain.margins import MIN_PAGE_PX, NOMINAL_BLOCK_MM, NormalizeParam
from bookreviver.domain.page_steps import NewPageEdit
from bookreviver.domain.pages import PageKind, RecipeKind
from bookreviver.domain.recipes import RecipeDraft, Step
from bookreviver.domain.spans import SpanName
from bookreviver.domain.stages import Stage
from bookreviver.domain.text_scale import TypeParam
from bookreviver.domain.versions import VersionData
from tests.harness.builders.geometry_books import (
    BLOCKS,
    BY_THE_LINES,
    NORMALIZE,
    SHEET_SIZE_PX,
    SPLIT_NONE,
    TEXT_SIZE,
    seed_kinds_book,
    seed_sheet_book,
    sheet,
)
from tests.harness.builders.page_batches import PageValues
from tests.harness.builders.page_steps import address_of
from tests.harness.builders.processing import stored_job
from tests.harness.builders.spreads import book_of, head_of, run_stage, use_recipe
from tests.harness.images.samples import PAPER, png_bytes

if TYPE_CHECKING:
    from bookreviver.domain.accounts import Actor
    from bookreviver.domain.ids import BookId
    from bookreviver.domain.metadata import MetadataMap
    from bookreviver.domain.pages import Page
    from bookreviver.domain.versions import PageVersion
    from tests.harness.adapters.tracers import SpanFile
    from tests.harness.builders.domain import BookOpener
    from tests.harness.builders.processing import ProcessingKit

pytestmark = pytest.mark.anyio

CROP: str = 'geometry.crop'
# The page whose block is the largest, and the one a test changes
LARGEST: int = 1
CHANGED: int = 0
# How far a measure by the box may be from the pixels a block takes, which keep a little paper round the ink
BOX_TOLERANCE_PX: float = 12.0
MARGIN_TOP_BY_HAND: float = 30.0
# The versions a page makes in a run of the book by one step that leaves its size to the book: the measuring pass, and
# the run by the size
TASKS_PER_PAGE: int = 2
MANUAL_BOX: ContentBox = ContentBox(left=150, top=170, width=200, height=300)
# A box wider and taller than the block of every page, which makes the page of the book larger
LARGE_BOX: ContentBox = ContentBox(left=40, top=60, width=820, height=1_080)
# The frame of Select content that the user gave, which is smaller than the block of the page that is changed
HAND_FRAME: Rect = Rect(left=130, top=160, width=140, height=420)
# Two scans smaller than the smallest page, one taller and one wider, in pixels
SMALL_SCANS: tuple[tuple[int, int], ...] = ((40, 41), (41, 40))
# The resolution and the line pitch a plate is set to in full, which fix the scale of the sheet without a measure
PLATE_PRINT_DPI: int = 300
PLATE_LINE_PITCH: float = 30.0
# The share of the pages a minimal frame must cover, in per cent
HALF_THE_PAGES: float = 50.0


def typed_margins(types: MetadataMap | None = None, margins: MetadataMap | None = None) -> RecipeDraft:
    """Make a Geometry recipe of Text size, measuring by the lines, and Margins, as a book of text has them.

    :param types: Parameters of Text size beside its measure, none unless given.
    :type types: MetadataMap | None
    :param margins: Parameters of Margins, none unless given.
    :type margins: MetadataMap | None
    :returns: The recipe.
    :rtype: RecipeDraft
    """
    return RecipeDraft(
        steps=[
            Step(processor_key=TEXT_SIZE, params={**BY_THE_LINES, **(types or {})}),
            Step(processor_key=NORMALIZE, params=dict(margins or {})),
        ]
    )


async def margins_of(kit: ProcessingKit, book_id: BookId, page: Page) -> PageVersion:
    """Read the version Margins made on a page, which is the current one of the Geometry stage.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :param book_id: Identifier of the book.
    :type book_id: BookId
    :param page: The page.
    :type page: Page
    :returns: The version.
    :rtype: PageVersion
    """
    return await head_of(kit, book_id, page, Stage.GEOMETRY)


def size_of(version: PageVersion) -> tuple[int, int]:
    """Read the size of the page a version holds.

    :param version: A version of Margins.
    :type version: PageVersion
    :returns: Width and height in pixels.
    :rtype: tuple[int, int]
    """
    return int(version.data[VersionData.WIDTH_PX]), int(version.data[VersionData.HEIGHT_PX])


class TestOnePageSizeForTheBook:
    """Tests for the page size that is by the book, which needs no measure of the book to be one for every page."""

    async def test_blank_sheets_share_a_frame_without_type_or_resolution(
        self, fx_cv_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify unprinted sheets use one format even when one page gains a manual box.

        :param fx_cv_kit: The processing kit with the real OpenCV plugins.
        :type fx_cv_kit: ProcessingKit
        :param fx_open_book: Opens the test book.
        :type fx_open_book: BookOpener
        """
        actor, book_id = await fx_cv_kit.seed_book()
        for index, size in enumerate((SHEET_SIZE_PX, (600, 800), (720, 960))):
            image = png_bytes(Image.new('L', size, PAPER))
            await fx_cv_kit.seed_scan_page(book_id, order_key=f'a{index}', image=image)

        for stage, key in ((Stage.PAGE_SPLIT, SPLIT_NONE), (Stage.GEOMETRY, NORMALIZE)):
            await use_recipe(fx_cv_kit, actor, book_id, stage, key)
            await run_stage(fx_cv_kit, actor, book_id, StageRun(stage=stage))

        pages = await book_of(book_id, databases=fx_cv_kit.databases)
        versions = [await margins_of(fx_cv_kit, book_id, page) for page in pages]
        reference = Rect.from_data(versions[0].data[VersionData.CONTENT_FRAME])

        for version in versions:
            frame = Rect.from_data(version.data[VersionData.CONTENT_FRAME])
            expect(size_of(version) == size_of(versions[0]))
            expect((frame.width, frame.height, frame.top) == (reference.width, reference.height, reference.top))
            # The left page swaps the inner and outer margins.
            expect(
                frame.left == reference.left
                or frame.left + frame.width == pytest.approx(size_of(version)[0] - reference.left)
            )
            expect(VersionData.CONTENT_BOX not in version.data)
            expect(VersionData.DPI not in version.data)

        page = pages[-1]
        edit_key = await fx_cv_kit.edit_key(book_id, page, Stage.GEOMETRY, NORMALIZE)
        await fx_cv_kit.edits().save(
            fx_open_book(actor, book_id),
            address_of(edit_key),
            NewPageEdit(kind=ContentBox.editor, geometry=MANUAL_BOX),
            None,
        )

        await run_stage(fx_cv_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY, page_ids=(page.id,)))
        changed = await margins_of(fx_cv_kit, book_id, page)

        expect(VersionData.CONTENT_BOX in changed.data)
        expect(size_of(changed) == size_of(versions[0]))
        expect(changed.data[VersionData.CONTENT_FRAME] == versions[0].data[VersionData.CONTENT_FRAME])
        assert_expectations()

    async def test_a_run_on_all_pages_gives_every_page_one_size_without_a_measure(
        self, fx_cv_kit: ProcessingKit
    ) -> None:
        """Verify pages of three block sizes come out of one size, which holds the largest block and its margins.

        :param fx_cv_kit: The processing kit with the real OpenCV plugins.
        :type fx_cv_kit: ProcessingKit
        """
        actor, book_id, pages = await seed_sheet_book(fx_cv_kit)
        await run_stage(fx_cv_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))

        versions = [await margins_of(fx_cv_kit, book_id, page) for page in pages]
        sizes = {size_of(version) for version in versions}
        largest = Rect.from_data(versions[LARGEST].data[VersionData.CONTENT_BOX])
        params = (await fx_cv_kit.recipe_of(actor, book_id, Stage.GEOMETRY)).steps[0].params
        width, height = next(iter(sizes))

        expect(len(sizes) == 1)
        # The margins of a book that is not measured are the ones the step starts with, in millimetres of a block that is
        # taken for NOMINAL_BLOCK_MM wide, since the sheets carry no resolution
        pixels_per_mm = largest.width / NOMINAL_BLOCK_MM
        sides = params[NormalizeParam.MARGIN_INNER] + params[NormalizeParam.MARGIN_OUTER]
        vertical = params[NormalizeParam.MARGIN_TOP] + params[NormalizeParam.MARGIN_BOTTOM]
        expect(abs(width - (largest.width + sides * pixels_per_mm)) <= BOX_TOLERANCE_PX)
        expect(abs(height - (largest.height + vertical * pixels_per_mm)) <= BOX_TOLERANCE_PX)

        # The size is not written into the recipe, so it follows the pages when they change
        expect(params[NormalizeParam.PAGE_WIDTH] == 0 and params[NormalizeParam.PAGE_HEIGHT] == 0)
        assert_expectations()

    @pytest.mark.parametrize('fixed_plate', [False, True])
    async def test_plate_and_text_share_the_first_automatic_measurement(
        self, fx_cv_kit: ProcessingKit, *, fixed_plate: bool
    ) -> None:
        """Verify a plate can determine the sheet by measurement or explicit format on the first run.

        :param fx_cv_kit: The processing kit with the real OpenCV plugins.
        :type fx_cv_kit: ProcessingKit
        :param fixed_plate: Whether the plate has a complete format and skips the measuring pass.
        :type fixed_plate: bool
        """
        actor, book_id = await fx_cv_kit.seed_book()

        for index, kind in enumerate((PageKind.TEXT, PageKind.PLATE)):
            await fx_cv_kit.seed_scan_page(book_id, order_key=f'a{index}', kind=kind, image=png_bytes(sheet(index)))

        for stage, key in ((Stage.PAGE_SPLIT, SPLIT_NONE), (Stage.GEOMETRY, NORMALIZE)):
            for recipe_kind in (RecipeKind.TEXT, RecipeKind.COLOR_PICTURE):
                params = {}
                if key == NORMALIZE and recipe_kind == RecipeKind.COLOR_PICTURE:
                    params[NormalizeParam.MARGIN_TOP.value] = MARGIN_TOP_BY_HAND
                    if fixed_plate:
                        params.update(page_width=SHEET_SIZE_PX[0], page_height=SHEET_SIZE_PX[1])
                draft = RecipeDraft(steps=[Step(processor_key=key, params=params)])
                await fx_cv_kit.edit_recipe(actor, book_id, stage, draft, kind=recipe_kind)
            await run_stage(fx_cv_kit, actor, book_id, StageRun(stage=stage))

        pages = await book_of(book_id, databases=fx_cv_kit.databases)
        text, plate = [await margins_of(fx_cv_kit, book_id, page) for page in pages]

        expect(size_of(text) == size_of(plate))
        if fixed_plate:
            expect(size_of(text) == SHEET_SIZE_PX)
        expect(size_of(text)[0] >= Rect.from_data(plate.data[VersionData.CONTENT_BOX]).width)

        assert_expectations()

    async def test_progress_counts_the_pass_that_measures_the_book_as_tasks(
        self, fx_traced_cv_kit: ProcessingKit, fx_open_book: BookOpener, fx_span_file: SpanFile
    ) -> None:
        """Verify a run of three pages plans a task for each step it makes, the first pass that measures them included.

        A page whose step leaves the page size to the book is taken as far as that step once to find its box, and then
        run by the size of the book, so every page makes two versions and the run has twice as many tasks as pages.

        :param fx_traced_cv_kit: The processing kit with the real OpenCV plugins, whose runs are timed.
        :type fx_traced_cv_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        :param fx_span_file: The tracer of the kit with the file of its spans.
        :type fx_span_file: SpanFile
        """
        actor, book_id, pages = await seed_sheet_book(fx_traced_cv_kit)
        fx_span_file.forget()

        job = await fx_traced_cv_kit.service().start_run(
            fx_open_book(actor, book_id), Stage.GEOMETRY, StageRun(stage=Stage.GEOMETRY), asker=actor
        )
        await fx_traced_cv_kit.work_queue()

        tasks = len(pages) * TASKS_PER_PAGE
        expect(stored_job(fx_traced_cv_kit, job.id).progress == Progress(done=tasks, total=tasks))
        expect(len(fx_span_file.spans(SpanName.STEP)) == tasks)
        assert_expectations()

    async def test_the_block_is_placed_and_not_the_sheet_it_lies_on(self, fx_cv_kit: ProcessingKit) -> None:
        """Verify a recipe with no Select content records the box of the block, which is far smaller than the sheet.

        :param fx_cv_kit: The processing kit with the real OpenCV plugins.
        :type fx_cv_kit: ProcessingKit
        """
        actor, book_id, pages = await seed_sheet_book(fx_cv_kit)
        await run_stage(fx_cv_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))
        for index, page in enumerate(pages):
            box = Rect.from_data((await margins_of(fx_cv_kit, book_id, page)).data[VersionData.CONTENT_BOX])
            (size_x, _), (place_x, place_y) = BLOCKS[index]
            expect(abs(box.left - place_x) <= BOX_TOLERANCE_PX and abs(box.top - place_y) <= BOX_TOLERANCE_PX)
            # The text page the block was cut from is narrower than the sheet, and the block narrower than that page
            expect(box.width <= size_x)
        assert_expectations()

    async def test_a_page_run_alone_takes_the_size_of_the_book(
        self, fx_cv_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify a page whose box was made smaller and that is run alone stays as large as the pages round it.

        :param fx_cv_kit: The processing kit with the real OpenCV plugins.
        :type fx_cv_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, pages = await seed_sheet_book(fx_cv_kit)
        await run_stage(fx_cv_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))

        before = size_of(await margins_of(fx_cv_kit, book_id, pages[CHANGED]))
        key = await fx_cv_kit.edit_key(book_id, pages[CHANGED], Stage.GEOMETRY, NORMALIZE)
        await fx_cv_kit.edits().save(
            fx_open_book(actor, book_id),
            address_of(key),
            NewPageEdit(kind=ContentBox.editor, geometry=MANUAL_BOX),
            None,
        )

        await run_stage(fx_cv_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY, page_ids=(pages[CHANGED].id,)))
        changed = await margins_of(fx_cv_kit, book_id, pages[CHANGED])

        expect(size_of(changed) == before)
        expect(size_of(changed) == size_of(await margins_of(fx_cv_kit, book_id, pages[LARGEST])))
        assert_expectations()

    async def test_small_inputs_produce_a_valid_shared_sheet(self, fx_cv_kit: ProcessingKit) -> None:
        """Leave tiny scans at native scale and pad to the smallest sheet the second pass accepts.

        :param fx_cv_kit: Isolated image processing service.
        :type fx_cv_kit: ProcessingKit
        """
        actor, book_id = await fx_cv_kit.seed_book()
        for index, size in enumerate(SMALL_SCANS):
            image = png_bytes(Image.new('L', size, PAPER))
            await fx_cv_kit.seed_scan_page(book_id, order_key=f'a{index}', image=image)

        for stage, key in ((Stage.PAGE_SPLIT, SPLIT_NONE), (Stage.GEOMETRY, NORMALIZE)):
            await use_recipe(fx_cv_kit, actor, book_id, stage, key)
            await run_stage(fx_cv_kit, actor, book_id, StageRun(stage=stage))

        pages = await book_of(book_id, databases=fx_cv_kit.databases)
        for page, original in zip(pages, SMALL_SCANS, strict=True):
            result = await margins_of(fx_cv_kit, book_id, page)
            assert size_of(result) == (MIN_PAGE_PX, MIN_PAGE_PX)
            scan = Rect.from_data(result.data[VersionData.SCAN_FRAME])
            assert (scan.width, scan.height) == original


class TestWhatTheUserSetsOnAPage:
    """Tests for the box and the margin a user gave to one page, which a run of every page keeps."""

    async def test_a_box_and_a_margin_set_on_a_page_outlive_a_run_on_all_pages(
        self, fx_cv_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify the run uses the box of the user and the margin the page changed, and the other pages use neither.

        :param fx_cv_kit: The processing kit with the real OpenCV plugins.
        :type fx_cv_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, pages = await seed_sheet_book(fx_cv_kit)
        key = await fx_cv_kit.edit_key(book_id, pages[CHANGED], Stage.GEOMETRY, NORMALIZE)
        await fx_cv_kit.edits().save(
            fx_open_book(actor, book_id),
            address_of(key),
            NewPageEdit(kind=ContentBox.editor, geometry=MANUAL_BOX),
            None,
        )

        await PageValues(fx_cv_kit, actor, book_id).set(key, NormalizeParam.MARGIN_TOP.value, MARGIN_TOP_BY_HAND)
        await run_stage(fx_cv_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))

        changed = await margins_of(fx_cv_kit, book_id, pages[CHANGED])
        other = await margins_of(fx_cv_kit, book_id, pages[LARGEST])

        expect(Rect.from_data(changed.data[VersionData.CONTENT_BOX]) == Rect(**MANUAL_BOX.to_data()))
        expect(changed.params[NormalizeParam.MARGIN_TOP] == MARGIN_TOP_BY_HAND)
        expect(other.params[NormalizeParam.MARGIN_TOP] != MARGIN_TOP_BY_HAND)
        expect(size_of(changed) == size_of(other))
        expect(await fx_cv_kit.edits().list(fx_open_book(actor, book_id), pages[CHANGED].id, Stage.GEOMETRY))
        assert_expectations()

    async def test_a_small_box_of_the_user_leaves_the_pages_of_the_book_of_one_size(
        self, fx_cv_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify a box the user made small is placed on the page of the book, which the largest block still decides.

        :param fx_cv_kit: The processing kit with the real OpenCV plugins.
        :type fx_cv_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, pages = await seed_sheet_book(fx_cv_kit)
        key = await fx_cv_kit.edit_key(book_id, pages[CHANGED], Stage.GEOMETRY, NORMALIZE)
        await fx_cv_kit.edits().save(
            fx_open_book(actor, book_id),
            address_of(key),
            NewPageEdit(kind=ContentBox.editor, geometry=MANUAL_BOX),
            None,
        )

        await run_stage(fx_cv_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))
        versions = [await margins_of(fx_cv_kit, book_id, page) for page in pages]
        largest = Rect.from_data(versions[LARGEST].data[VersionData.CONTENT_BOX])

        expect(len({size_of(version) for version in versions}) == 1)
        expect(size_of(versions[CHANGED])[0] > largest.width)
        assert_expectations()

    async def test_a_box_set_after_a_run_resizes_the_pages_whose_result_was_fresh(
        self, fx_cv_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify a box larger than every block, set on one page after a run, gives the next run one size for the book.

        The pages the box was not set on keep a fresh result of the first run, made by the old size of the book, so a run
        that leaves them out as fresh would leave the book of two sizes.

        :param fx_cv_kit: The processing kit with the real OpenCV plugins.
        :type fx_cv_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, pages = await seed_sheet_book(fx_cv_kit)
        await run_stage(fx_cv_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))

        before = size_of(await margins_of(fx_cv_kit, book_id, pages[LARGEST]))
        key = await fx_cv_kit.edit_key(book_id, pages[CHANGED], Stage.GEOMETRY, NORMALIZE)
        await fx_cv_kit.edits().save(
            fx_open_book(actor, book_id), address_of(key), NewPageEdit(kind=ContentBox.editor, geometry=LARGE_BOX), None
        )

        await run_stage(fx_cv_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))
        sizes = [size_of(await margins_of(fx_cv_kit, book_id, page)) for page in pages]

        expect(len(set(sizes)) == 1, f'The sizes of the pages are {sizes}')
        expect(sizes[LARGEST][0] > before[0], f'The book was {before} before the box, and is {sizes[LARGEST]} after')
        assert_expectations()


class TestMarginsAfterSelectContent:
    """Tests for Margins with Select content before it, which leaves the page as it is, run as a stage runs them."""

    @staticmethod
    async def seed_two_steps(kit: ProcessingKit) -> tuple[Actor, BookId, list[Page]]:
        """Seed the book of the sheets with Select content and Margins as the two steps of the Geometry recipe.

        :param kit: What the processing services of the test share.
        :type kit: ProcessingKit
        :returns: The actor, the book and the pages in book order.
        :rtype: tuple[Actor, BookRecord, list[Page]]
        """
        actor, book_id, pages = await seed_sheet_book(kit)
        draft = RecipeDraft(steps=[Step(processor_key=CROP), Step(processor_key=NORMALIZE)])
        await kit.edit_recipe(actor, book_id, Stage.GEOMETRY, draft)
        return actor, book_id, pages

    async def test_a_step_before_margins_does_not_take_the_size_of_the_book(self, fx_cv_kit: ProcessingKit) -> None:
        """Verify the size by the book is laid over Margins alone, so the step before it runs and the pages share a size.

        The step before Margins has no field for a page size, and a run that laid the size over it would fail.

        :param fx_cv_kit: The processing kit with the real OpenCV plugins.
        :type fx_cv_kit: ProcessingKit
        """
        actor, book_id, pages = await TestMarginsAfterSelectContent.seed_two_steps(fx_cv_kit)
        await run_stage(fx_cv_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))
        versions = [await margins_of(fx_cv_kit, book_id, page) for page in pages]
        expect(all(version.processor.key == NORMALIZE for version in versions))
        expect(len({size_of(version) for version in versions}) == 1)
        assert_expectations()

    async def test_a_run_on_all_pages_places_the_block_select_content_found_on_the_whole_sheet(
        self, fx_cv_kit: ProcessingKit
    ) -> None:
        """Verify Select content hands on the sheet whole, and Margins cuts the block out of it by the recorded frame.

        The book is run as a whole, so the size by the book is laid over Margins and over no other step.

        :param fx_cv_kit: The processing kit with the real OpenCV plugins.
        :type fx_cv_kit: ProcessingKit
        """
        actor, book_id, pages = await TestMarginsAfterSelectContent.seed_two_steps(fx_cv_kit)
        await run_stage(fx_cv_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))
        for index, page in enumerate(pages):
            margins = await margins_of(fx_cv_kit, book_id, page)
            assert margins.input_id is not None
            select = await fx_cv_kit.stored_version(book_id, margins.input_id)
            frame = Rect.from_data(select.data[VersionData.FRAME])
            box = Rect.from_data(margins.data[VersionData.CONTENT_BOX])
            (size_x, _), (place_x, place_y) = BLOCKS[index]
            expect(select.transform.kind is TransformKind.IDENTITY)
            expect((select.data[VersionData.WIDTH_PX], select.data[VersionData.HEIGHT_PX]) == SHEET_SIZE_PX)
            expect(abs(box.left - frame.left) <= 1 and abs(box.width - frame.width) <= 2)
            expect(abs(box.left - place_x) <= BOX_TOLERANCE_PX and abs(box.top - place_y) <= BOX_TOLERANCE_PX)
            expect(box.width <= size_x)
            expect(size_of(margins) != SHEET_SIZE_PX)
        expect(len({size_of(await margins_of(fx_cv_kit, book_id, page)) for page in pages}) == 1)
        assert_expectations()

    async def test_the_frame_the_user_gave_to_select_content_is_the_box_margins_places(
        self, fx_cv_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify a frame set by hand on Select content is cut out of the whole sheet and placed by Margins.

        :param fx_cv_kit: The processing kit with the real OpenCV plugins.
        :type fx_cv_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, pages = await TestMarginsAfterSelectContent.seed_two_steps(fx_cv_kit)
        key = await fx_cv_kit.edit_key(book_id, pages[CHANGED], Stage.GEOMETRY, CROP)
        await fx_cv_kit.edits().save(
            fx_open_book(actor, book_id), address_of(key), NewPageEdit(kind=Rect.editor, geometry=HAND_FRAME), None
        )
        await run_stage(fx_cv_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))
        margins = await margins_of(fx_cv_kit, book_id, pages[CHANGED])
        assert margins.input_id is not None
        select = await fx_cv_kit.stored_version(book_id, margins.input_id)
        box = Rect.from_data(margins.data[VersionData.CONTENT_BOX])
        expect(Rect.from_data(select.data[VersionData.FRAME]) == HAND_FRAME)
        expect(abs(box.left - HAND_FRAME.left) <= 1 and abs(box.top - HAND_FRAME.top) <= 1)
        expect(abs(box.width - HAND_FRAME.width) <= 2 and abs(box.height - HAND_FRAME.height) <= 2)
        assert_expectations()


class TestPlatesBesideText:
    """Tests for a plate whose recipe sets its format in part or in full, beside the text pages of the book."""

    async def test_fixed_plate_sets_the_physical_scale_before_rendering(self, fx_cv_kit: ProcessingKit) -> None:
        """A fully specified plate participates even though it needs no automatic pass.

        :param fx_cv_kit: Processing kit with OpenCV plugins.
        :type fx_cv_kit: ProcessingKit
        """
        actor, book_id = await fx_cv_kit.seed_book()
        for index, kind in enumerate((PageKind.TEXT, PageKind.PLATE)):
            await fx_cv_kit.seed_scan_page(book_id, order_key=f'a{index}', kind=kind, image=png_bytes(sheet(index)))

        for recipe_kind in (RecipeKind.TEXT, RecipeKind.COLOR_PICTURE):
            split = RecipeDraft(steps=[Step(processor_key=SPLIT_NONE)])
            await fx_cv_kit.edit_recipe(actor, book_id, Stage.PAGE_SPLIT, split, kind=recipe_kind)
        await run_stage(fx_cv_kit, actor, book_id, StageRun(stage=Stage.PAGE_SPLIT))

        plate_type: MetadataMap = {TypeParam.LINE_HEIGHT: PLATE_LINE_PITCH, TypeParam.BOOK_DPI: PLATE_PRINT_DPI}
        plate_sheet: MetadataMap = {
            NormalizeParam.PAGE_WIDTH: SHEET_SIZE_PX[0],
            NormalizeParam.PAGE_HEIGHT: SHEET_SIZE_PX[1],
        }
        await fx_cv_kit.edit_recipe(actor, book_id, Stage.GEOMETRY, typed_margins(), kind=RecipeKind.TEXT)
        plate = typed_margins(plate_type, plate_sheet)
        await fx_cv_kit.edit_recipe(actor, book_id, Stage.GEOMETRY, plate, kind=RecipeKind.COLOR_PICTURE)
        await run_stage(fx_cv_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))

        pages = await book_of(book_id, databases=fx_cv_kit.databases)
        for page in pages:
            version = await margins_of(fx_cv_kit, book_id, page)
            assert size_of(version) == SHEET_SIZE_PX
            assert version.data[VersionData.DPI] == PLATE_PRINT_DPI

        await run_stage(fx_cv_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY, page_ids=(pages[CHANGED].id,)))
        rerun = await margins_of(fx_cv_kit, book_id, pages[CHANGED])
        assert size_of(rerun) == SHEET_SIZE_PX
        assert rerun.data[VersionData.DPI] == PLATE_PRINT_DPI

    async def test_kept_plate_pitch_cannot_resize_text(self, fx_cv_kit: ProcessingKit) -> None:
        """An explicit line pitch on a plate that keeps its scale must never enlarge the text sheet.

        :param fx_cv_kit: Real OpenCV processing kit.
        :type fx_cv_kit: ProcessingKit
        """
        actor, book_id = await fx_cv_kit.seed_book()
        for index, kind in enumerate((PageKind.TEXT, PageKind.PLATE)):
            await fx_cv_kit.seed_scan_page(book_id, order_key=f'a{index}', kind=kind, image=png_bytes(sheet(CHANGED)))

        for recipe_kind in (RecipeKind.TEXT, RecipeKind.COLOR_PICTURE):
            draft = RecipeDraft(steps=[Step(processor_key=SPLIT_NONE)])
            await fx_cv_kit.edit_recipe(actor, book_id, Stage.PAGE_SPLIT, draft, kind=recipe_kind)

        await run_stage(fx_cv_kit, actor, book_id, StageRun(stage=Stage.PAGE_SPLIT))
        await fx_cv_kit.edit_recipe(actor, book_id, Stage.GEOMETRY, typed_margins(), kind=RecipeKind.TEXT)

        pages = await book_of(book_id, databases=fx_cv_kit.databases)
        sizes = []
        for pitch in (PLATE_LINE_PITCH, 0.0):
            draft = typed_margins({TypeParam.KEEP_TYPE: True, TypeParam.LINE_HEIGHT: pitch})
            await fx_cv_kit.edit_recipe(actor, book_id, Stage.GEOMETRY, draft, kind=RecipeKind.COLOR_PICTURE)
            await run_stage(fx_cv_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))
            text, plate = [await margins_of(fx_cv_kit, book_id, page) for page in pages]
            assert size_of(text) == size_of(plate)
            sizes.append(size_of(text))

        explicit, automatic = sizes
        assert explicit == automatic

    @pytest.mark.parametrize('joint', [False, True])
    async def test_choice_on_one_recipe_sizes_all_kinds_without_measure_job(
        self, fx_cv_kit: ProcessingKit, fx_open_book: BookOpener, *, joint: bool
    ) -> None:
        """The plate recipe selects the first page as a template or requests an automatic fit for one of two pages.

        :param fx_cv_kit: Isolated book with real OpenCV processing.
        :type fx_cv_kit: ProcessingKit
        :param fx_open_book: Open the isolated book.
        :type fx_open_book: BookOpener
        :param joint: Select by minimum area instead of position.
        :type joint: bool
        """
        actor, book_id = await fx_cv_kit.seed_book()
        for index, kind in enumerate((PageKind.TEXT, PageKind.PLATE)):
            await fx_cv_kit.seed_scan_page(book_id, order_key=f'a{index}', kind=kind, image=png_bytes(sheet(index)))

        choice: dict[str, object] = (
            {NormalizeParam.MINIMUM_AREA: True, NormalizeParam.HEIGHT_COVERAGE: HALF_THE_PAGES}
            if joint
            else {NormalizeParam.REFERENCE_PAGE: CHANGED + 1}
        )
        for stage in (Stage.PAGE_SPLIT, Stage.GEOMETRY):
            for recipe_kind in (RecipeKind.TEXT, RecipeKind.COLOR_PICTURE):
                draft = RecipeDraft(steps=[Step(processor_key=SPLIT_NONE)])
                if stage is Stage.GEOMETRY:
                    draft = typed_margins(margins=choice if recipe_kind is RecipeKind.COLOR_PICTURE else None)
                await fx_cv_kit.edit_recipe(actor, book_id, stage, draft, kind=recipe_kind)

            job = await fx_cv_kit.service().start_run(
                fx_open_book(actor, book_id), stage, StageRun(stage=stage), asker=actor
            )
            await fx_cv_kit.work_queue()
            assert not stored_job(fx_cv_kit, job.id).error

        pages = await book_of(book_id, databases=fx_cv_kit.databases)
        text, plate = [await margins_of(fx_cv_kit, book_id, page) for page in pages]
        assert size_of(text) == size_of(plate)

        template = Rect.from_data(text.data[VersionData.FRAME])
        frame = Rect.from_data(plate.data[VersionData.CONTENT_FRAME])
        assert frame.width == pytest.approx(template.width, abs=1)
        assert frame.height == pytest.approx(template.height, abs=1)
        assert plate.data[VersionData.BLOCK_SCALE] < text.data[VersionData.BLOCK_SCALE]

        await run_stage(fx_cv_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY, page_ids=(pages[LARGEST].id,)))
        rerun = await margins_of(fx_cv_kit, book_id, pages[LARGEST])
        assert size_of(rerun) == size_of(text)

    async def test_representative_frame_shared_across_recipes(self, fx_cv_kit: ProcessingKit) -> None:
        """Size text and a plate by the repeated page, then rerun the large plate alone.

        :param fx_cv_kit: Real OpenCV processors and isolated book storage.
        :type fx_cv_kit: ProcessingKit
        """
        # Two large pages of five move the quartiles of the heights, so the default sheet would grow to hold them
        _, large, regular = range(len(BLOCKS))
        scans = (regular, regular, large, regular, large)
        kinds = (PageKind.TEXT, PageKind.TEXT, PageKind.TEXT, PageKind.TEXT, PageKind.PLATE)
        actor, book_id, pages = await seed_kinds_book(
            fx_cv_kit,
            pages=[(kind, sheet(scan)) for kind, scan in zip(kinds, scans, strict=True)],
            params={RecipeKind.COLOR_PICTURE: {NormalizeParam.REPRESENTATIVE_BLOCK: True}},
        )
        await run_stage(fx_cv_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))

        versions = [await margins_of(fx_cv_kit, book_id, page) for page in pages]
        template = Rect.from_data(versions[0].data[VersionData.FRAME])

        for version in versions:
            assert size_of(version) == size_of(versions[0])
            frame = Rect.from_data(version.data[VersionData.CONTENT_FRAME])
            assert frame.width == pytest.approx(template.width, abs=1)
            assert frame.height == pytest.approx(template.height, abs=1)

        assert versions[-1].data[VersionData.BLOCK_SCALE] < versions[0].data[VersionData.BLOCK_SCALE]

        await run_stage(fx_cv_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY, page_ids=(pages[-1].id,)))
        rerun = await margins_of(fx_cv_kit, book_id, pages[-1])
        assert rerun.data[VersionData.CONTENT_FRAME] == versions[-1].data[VersionData.CONTENT_FRAME]
