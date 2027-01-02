"""Tests for the job that measures the book: the type Text size measured and the boxes Margins placed, written back.

Every page of the tests went through Text size and Margins once, at the type of the book the tests name, so Text size
recorded the line height of the page and Margins the factor it was placed at.
"""

import math
from typing import TYPE_CHECKING, NamedTuple
from uuid import uuid4

import pytest
from attrs import evolve
from delayed_assert import assert_expectations, expect

from bookreviver.adapters.persistence.sqlalchemy.book_database import SqlAlchemyBookDatabase
from bookreviver.core.content import BookContent
from bookreviver.domain.geometry import Rect
from bookreviver.domain.ids import PageVersionId
from bookreviver.domain.jobs import JobKind, JobState
from bookreviver.domain.margins import MM_PER_INCH, MarginsSource, NormalizeParam
from bookreviver.domain.pages import RecipeKind
from bookreviver.domain.recipes import OrderMode, RecipeDraft, Step
from bookreviver.domain.stages import PageStageKey, Stage, StageState
from bookreviver.domain.text_scale import DEFAULT_MAX_SCALE_CHANGE, TypeParam
from bookreviver.domain.versions import ProcessorRef, VersionData, VersionState
from bookreviver.plugins.background.paper_book import NO_PAPER_SEEN
from bookreviver.plugins.geometry.text_size_book import TextSizeBook
from bookreviver.services.book_measure import MEASURE_OUTDATED, NO_MEASURING_STEP
from tests.harness.builders.domain import make_page_stage, make_page_version, open_for
from tests.harness.builders.processing import stored_job

if TYPE_CHECKING:
    from collections.abc import Callable

    from bookreviver.domain.accounts import Actor
    from bookreviver.domain.books import BookRecord
    from bookreviver.domain.ids import BookId
    from bookreviver.domain.jobs import Job
    from bookreviver.domain.pages import Page
    from bookreviver.domain.recipes import Recipe
    from bookreviver.domain.stages import PageStage
    from bookreviver.ports.persistence import BookRepositories
    from tests.harness.adapters.database import LocatedBookDatabases
    from tests.harness.builders.processing import ProcessingKit

pytestmark = pytest.mark.anyio

CROP_KEY: str = 'geometry.crop'
NORMALIZE_KEY: str = 'geometry.normalize'
TEXT_SIZE_KEY: str = 'geometry.text_size'
VERSION_ID_DIGITS: int = 16
REFERENCE_POSITION = 2
MISSING_POSITION = 4
LARGE_TEXT_BLOCK = (450, 750, 30)
FIRST_KEY: str = 'a0'
BUSY_MESSAGE: str = 'book is busy'
# The line height a user types into the form while the book is measured
HAND_LINE_HEIGHT: float = 40.0
# The pages of the first test: a block and a line height each, the block being the same size when the lines are brought
# to the median one, which is 30 pixels, so the block is 300 by 600 on all three. Each line height is within the quarter
# the step scales a page by, since a page farther from the target keeps its size and would not be brought to it
BLOCKS: tuple[tuple[float, float, float], ...] = ((250, 500, 25), (300, 600, 30), (360, 720, 36))
MEDIAN_LINE_HEIGHT_PX: float = 30.0
# The block 300 by 600 plus the margins, which are 8, 10, 10 and 8 percent of the block. The pages carry no resolution,
# so the block is taken for 100 mm wide, a millimetre is 3 pixels, and the margins are 16, 20, 10 and 8 mm
PIXELS_PER_MM: int = 3
EXPECTED_PAGE: dict[str, float] = {
    NormalizeParam.PAGE_WIDTH: 354,
    NormalizeParam.PAGE_HEIGHT: 708,
    NormalizeParam.MARGIN_TOP: 16.0,
    NormalizeParam.MARGIN_BOTTOM: 20.0,
    NormalizeParam.MARGIN_INNER: 10.0,
    NormalizeParam.MARGIN_OUTER: 8.0,
}
TOO_WIDE_PX: float = 30_000
# A page a third below the line height of the book, which Text size brings to it only when it is allowed to change the
# size by half, and the factor it is placed at then
FAR_LINE_HEIGHT_PX: float = 20.0
FAR_SCALE: float = MEDIAN_LINE_HEIGHT_PX / FAR_LINE_HEIGHT_PX
FAR_LIMIT: float = 50.0
# The line height a run set by hand placed the pages at, a fifth above the one they are on
PLACED_LINE_PX: float = 36.0
# The pages of text of the book that goes to another resolution, beside its one plate
TEXT_PAGES: int = 5
# The margins the measure writes add 18 percent to the block each way
MARGINS_SHARE: float = 1.18
SIZE_TOLERANCE_PX: float = 3.0
# The resolution of a book of scans at 300 and 360 dpi, and its line height at that resolution
BOOK_DPI: float = 330.0
BOOK_LINE_PX: float = 33.0
# The resolution of the scans of a book measured twice, and the one the user sets between the two measures
SCAN_DPI: float = 300.0
DOUBLED_DPI: float = 600.0
# A book an earlier release placed: scans at 600 dpi brought to 300 by hand, whose lines are 100 pixels apart on the
# scan and whose letter is 40 pixels high, so the type of the book is 50 and 20 pixels at its resolution
EARLIER_LINE_PX: float = 100.0
EARLIER_LETTER_PX: float = 40.0
EARLIER_FACTOR: float = SCAN_DPI / DOUBLED_DPI
EARLIER_BOX: tuple[float, float] = (1800, 3000)


class Placed(NamedTuple):
    """What the two steps recorded of one page: the type Text size measured, and the box Margins placed.

    :ivar type_data: The data of the version of Text size.
    :ivar data: The data of the version of Margins.
    :ivar type_params: The parameters of the version of Text size.
    """

    type_data: dict[str, object]
    data: dict[str, object]
    type_params: dict[str, object]


class Earlier(NamedTuple):
    """What Margins of an earlier release recorded of one page, and the targets of the type it ran with.

    :ivar data: The data of the version of Margins.
    :ivar params: The parameters of the version of Margins.
    """

    data: dict[str, object]
    params: dict[str, object]


class BookOfType(NamedTuple):
    """The type of the book a run of Text size brought a page to.

    :ivar line_height: The line height of the book in its pixels.
    :ivar dpi: The resolution of the book, or None when the page keeps the one of its scan.
    :ivar limit: How far the run may change the type of the page, in percent, which a measure brings it by again.
    """

    line_height: float
    dpi: float | None = None
    limit: float = DEFAULT_MAX_SCALE_CHANGE


class StepAt(NamedTuple):
    """A step of the Geometry recipe of a kind of page.

    :ivar kind: The kind of page.
    :ivar key: Key of the processor of the step.
    """

    kind: RecipeKind = RecipeKind.TEXT
    key: str = NORMALIZE_KEY


MEDIAN_TYPE: BookOfType = BookOfType(MEDIAN_LINE_HEIGHT_PX)
MARGINS_OF_TEXT: StepAt = StepAt()


def version_id() -> PageVersionId:
    """Make the identifier of a version.

    :returns: Sixteen hexadecimal digits that are not any other version's.
    :rtype: PageVersionId
    """
    return PageVersionId(uuid4().hex[:VERSION_ID_DIGITS])


async def placed_page(
    kit: ProcessingKit,
    book_id: BookId,
    recipe: Recipe,
    order_key: str,
    data: Placed | Earlier | dict[str, object],
) -> Page:
    """Commit a page whose Geometry stage stands on a normalize version, made from a Text size version when given.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :param book_id: Identifier of the book owning the page.
    :type book_id: BookId
    :param recipe: Recipe of text pages of the Geometry stage, which the page was processed by.
    :type recipe: Recipe
    :param order_key: Order key of the page.
    :type order_key: str
    :param data: What both steps recorded, what Margins of an earlier release recorded and ran with, or the data of a
                 normalize version alone.
    :type data: Placed | Earlier | dict[str, object]
    :returns: The page.
    :rtype: Page
    """
    page, _ = await kit.seed_scan_page(book_id, order_key=order_key)
    # The Geometry stage reads the base version of the page, without which it has nothing to be out of date against
    await kit.seed_base_version(book_id, page)

    placed = data if isinstance(data, Placed) else None
    measured = evolve(
        make_page_version(page_id=page.id),
        id=version_id(),
        stage=Stage.GEOMETRY,
        processor=ProcessorRef(key=TEXT_SIZE_KEY, version='9'),
        state=VersionState.READY,
        params={} if placed is None else placed.type_params,
        data={} if placed is None else placed.type_data,
    )

    normalize = evolve(
        measured,
        id=version_id(),
        processor=ProcessorRef(key=NORMALIZE_KEY, version='2'),
        params=data.params if isinstance(data, Earlier) else {},
        data=data.data if isinstance(data, Placed | Earlier) else data,
        input_id=None if placed is None else measured.id,
    )

    def add_normalize(repos: BookRepositories, _book_record: BookRecord) -> None:
        """Add the versions and the record of the Geometry stage that has the normalize version as its current one.

        :param repos: Repositories of the transaction.
        :type repos: BookRepositories
        :param _book_record: Record of the book, which the work does not need.
        :type _book_record: BookRecord
        """
        if placed is not None:
            repos.page_versions.add(measured)
        repos.page_versions.add(normalize)
        repos.page_stages.save(make_page_stage(page_id=page.id, recipe_id=recipe.id, head_version_id=normalize.id))

    await kit.databases.open(book_id).change(add_normalize)
    return page


def block_data(
    width: float,
    height: float,
    line_height: float | None,
    dpi: float | None = None,
    book: BookOfType = MEDIAN_TYPE,
) -> Placed:
    """Build what Text size and Margins record of a page whose line height Text size brought to the target.

    :param width: Width of the content box in pixels of the scan.
    :type width: float
    :param height: Height of the content box in pixels of the scan.
    :type height: float
    :param line_height: Distance between the lines in pixels of the scan, or None when Text size found none, which
                        leaves the page at its size and out of the pages of text.
    :type line_height: float | None
    :param dpi: Resolution of the scan, or None for a page that has none.
    :type dpi: float | None
    :param book: The type of the book the page was brought to.
    :type book: BookOfType
    :returns: The sample of the type, and the box with the factor it was placed at and the resolution of the book.
    :rtype: Placed
    """
    scale = 1.0 if line_height is None else book.line_height / line_height
    type_data: dict[str, object] = {VersionData.SKIPPED: False}
    data: dict[str, object] = {
        VersionData.CONTENT_BOX: Rect(left=10, top=20, width=width, height=height).to_data(),
        VersionData.BLOCK_SCALE: scale,
        VersionData.TYPE_SCALE: scale,
        VersionData.BODY_TYPE: line_height is not None,
        VersionData.CONFIDENCE: 1.0,
        VersionData.SKIPPED: False,
    }

    if line_height is not None:
        type_data[VersionData.LINE_HEIGHT_PX] = line_height
        data[VersionData.LINE_HEIGHT_PX] = book.line_height

    if dpi is not None:
        type_data[VersionData.SCAN_DPI] = dpi
        data[VersionData.DPI] = book.dpi or dpi

    return Placed(type_data=type_data, data=data, type_params={TypeParam.MAX_SCALE_CHANGE: book.limit})


async def measure(kit: ProcessingKit, actor: Actor, book_id: BookId, stage: Stage = Stage.GEOMETRY) -> Job:
    """Start the measure of the book for a stage and let the board run it.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :param actor: Account owning the book.
    :type actor: Actor
    :param book_id: Identifier of the book to measure.
    :type book_id: BookId
    :param stage: Stage whose steps the measure writes into.
    :type stage: Stage
    :returns: The job as it stands when the board is done.
    :rtype: Job
    """
    job = await kit.service().start_measure(open_for(actor, book_id), stage)
    await kit.work_queue()
    return stored_job(kit, job.id)


async def geometry_record(book_id: BookId, page: Page, *, databases: LocatedBookDatabases) -> PageStage:
    """Read the committed record of the Geometry stage of a page.

    :param book_id: Identifier of the book.
    :type book_id: BookId
    :param page: The page.
    :type page: Page
    :param databases: Opens the databases of the books of the test.
    :type databases: LocatedBookDatabases
    :returns: The record.
    :rtype: PageStage
    """
    return await databases.open(book_id).read(
        lambda repos: repos.page_stages.get(PageStageKey(page.id, Stage.GEOMETRY))
    )


async def normalize_params(
    kit: ProcessingKit, actor: Actor, book_id: BookId, kind: RecipeKind = RecipeKind.TEXT, key: str = NORMALIZE_KEY
) -> dict[str, object]:
    """Read the parameters of a step of the Geometry recipe of a kind of page, the normalize step unless given.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :param actor: Account owning the book.
    :type actor: Actor
    :param book_id: The identifier of the book.
    :type book_id: BookId
    :param kind: The kind of page, text unless given.
    :type kind: RecipeKind
    :param key: Key of the processor of the step.
    :type key: str
    :returns: The parameters of the step.
    :rtype: dict[str, object]
    """
    recipe = await kit.recipe_of(actor, book_id, Stage.GEOMETRY, kind)
    [step] = [step for step in recipe.steps if step.processor_key == key]
    return dict(step.params)


async def set_normalize_params(
    kit: ProcessingKit,
    actor: Actor,
    book_id: BookId,
    changes: dict[str, object],
    at: StepAt = MARGINS_OF_TEXT,
) -> None:
    """Save the Geometry recipe of a kind of page with some parameters of a step changed, as the form does.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :param actor: Account owning the book.
    :type actor: Actor
    :param book_id: The identifier of the book.
    :type book_id: BookId
    :param changes: The parameters to set.
    :type changes: dict[str, object]
    :param at: The recipe and the step, the normalize step of the recipe of text pages unless given.
    :type at: StepAt
    """
    recipe = await kit.recipe_of(actor, book_id, Stage.GEOMETRY, at.kind)
    steps = [
        evolve(step, params={**step.params, **changes}) if step.processor_key == at.key else step
        for step in recipe.steps
    ]
    await kit.edit_recipe(actor, book_id, Stage.GEOMETRY, RecipeDraft(steps=steps), at.kind)


class TestMeasureBook:
    """Tests for the ``measure-book`` job."""

    async def test_reference_block_uses_book_scale_for_every_recipe(self, fx_cv_kit: ProcessingKit) -> None:
        """The chosen page supplies both dimensions while the median pitch still comes from the book.

        :param fx_cv_kit: Isolated processing kit.
        :type fx_cv_kit: ProcessingKit
        """
        actor, book_id = await fx_cv_kit.seed_book()
        recipe = await fx_cv_kit.recipe_of(actor, book_id, Stage.GEOMETRY)

        # Insert the reference last to distinguish book order from creation order.
        for key, box in (('a0', LARGE_TEXT_BLOCK), ('a2', LARGE_TEXT_BLOCK), ('a1', BLOCKS[0])):
            await placed_page(fx_cv_kit, book_id, recipe, key, block_data(*box))

        field = NormalizeParam.REFERENCE_PAGE
        await set_normalize_params(fx_cv_kit, actor, book_id, {field: REFERENCE_POSITION})

        job = await measure(fx_cv_kit, actor, book_id)
        assert job.state is JobState.SUCCEEDED

        for kind in RecipeKind:
            settings = await normalize_params(fx_cv_kit, actor, book_id, kind)
            types = await normalize_params(fx_cv_kit, actor, book_id, kind, TEXT_SIZE_KEY)
            assert types[TypeParam.LINE_HEIGHT] == MEDIAN_LINE_HEIGHT_PX
            assert {name: settings[name] for name in EXPECTED_PAGE} == EXPECTED_PAGE

        await set_normalize_params(fx_cv_kit, actor, book_id, {field: 0})
        assert (await measure(fx_cv_kit, actor, book_id)).state is JobState.SUCCEEDED

        automatic = await normalize_params(fx_cv_kit, actor, book_id)
        width = automatic[NormalizeParam.PAGE_WIDTH]
        assert isinstance(width, int)
        assert width > EXPECTED_PAGE[NormalizeParam.PAGE_WIDTH]

    @pytest.mark.parametrize('position', [REFERENCE_POSITION, MISSING_POSITION])
    async def test_unavailable_reference_preserves_the_recipe(self, fx_cv_kit: ProcessingKit, position: int) -> None:
        """A blank or absent reference must not select the next measured page.

        :param fx_cv_kit: Isolated processing kit.
        :type fx_cv_kit: ProcessingKit
        :param position: Requested one-based book position.
        :type position: int
        """
        actor, book_id = await fx_cv_kit.seed_book()
        recipe = await fx_cv_kit.recipe_of(actor, book_id, Stage.GEOMETRY)

        for key, data in (('a0', block_data(*BLOCKS[0])), ('a1', {}), ('a2', block_data(*LARGE_TEXT_BLOCK))):
            await placed_page(fx_cv_kit, book_id, recipe, key, data)

        await set_normalize_params(fx_cv_kit, actor, book_id, {NormalizeParam.REFERENCE_PAGE: position})
        before = await normalize_params(fx_cv_kit, actor, book_id)

        job = await measure(fx_cv_kit, actor, book_id)
        assert job.state is JobState.FAILED
        assert f'Reference page {position}' in job.error
        assert await normalize_params(fx_cv_kit, actor, book_id) == before

    async def test_the_line_height_and_the_page_of_the_pages_are_written_into_their_steps(
        self, fx_cv_kit: ProcessingKit
    ) -> None:
        """Verify the median line height reaches Text size, and a page of the largest block with its margins Margins.

        :param fx_cv_kit: The processing kit with the real OpenCV plugins.
        :type fx_cv_kit: ProcessingKit
        """
        actor, book_id = await fx_cv_kit.seed_book()
        recipe = await fx_cv_kit.recipe_of(actor, book_id, Stage.GEOMETRY)
        # Opening Background creates its recipes before there are any samples to measure.
        paper = await fx_cv_kit.recipe_of(actor, book_id, Stage.BACKGROUND)

        for index, (width, height, line_height) in enumerate(BLOCKS):
            await placed_page(fx_cv_kit, book_id, recipe, f'a{index}', block_data(width, height, line_height))

        before = await normalize_params(fx_cv_kit, actor, book_id)
        job = await measure(fx_cv_kit, actor, book_id)
        after = await normalize_params(fx_cv_kit, actor, book_id)

        expect(await fx_cv_kit.recipe_of(actor, book_id, Stage.BACKGROUND) == paper)
        expect((job.kind, job.state) == (JobKind.MEASURE_BOOK, JobState.SUCCEEDED))

        # The reading of the boxes of every page is one task of the job
        expect((job.progress.done, job.progress.total) == (1, 1))
        types = await normalize_params(fx_cv_kit, actor, book_id, key=TEXT_SIZE_KEY)
        expect(types[TypeParam.LINE_HEIGHT] == pytest.approx(MEDIAN_LINE_HEIGHT_PX))
        expect({name: after[name] for name in EXPECTED_PAGE} == EXPECTED_PAGE)

        # What the measure does not know is left as the user set it
        measured = set(EXPECTED_PAGE)
        expect(
            {n: v for n, v in after.items() if n not in measured}
            == {n: v for n, v in before.items() if n not in measured}
        )
        assert_expectations()

    async def test_a_book_with_a_resolution_gets_its_margins_in_the_millimetres_of_that_resolution(
        self, fx_cv_kit: ProcessingKit
    ) -> None:
        """Verify scans at 300 and 360 dpi of one paper measure to one block in millimetres, and the page holds them.

        The blocks are the same paper at two resolutions, which Text size brought to the median line height of 33 pixels
        of 330 dpi, so both are 2200 by 3300 pixels, and the margins, which are shares of that block, are the same in
        millimetres.

        :param fx_cv_kit: The processing kit with the real OpenCV plugins.
        :type fx_cv_kit: ProcessingKit
        """
        actor, book_id = await fx_cv_kit.seed_book()
        recipe = await fx_cv_kit.recipe_of(actor, book_id, Stage.GEOMETRY)

        for index, (width, height, line_height, dpi) in enumerate(((2000, 3000, 30, 300), (2400, 3600, 36, 360))):
            data = block_data(width, height, line_height, dpi, BookOfType(BOOK_LINE_PX, BOOK_DPI))
            await placed_page(fx_cv_kit, book_id, recipe, f'a{index}', data)

        await measure(fx_cv_kit, actor, book_id)
        after = await normalize_params(fx_cv_kit, actor, book_id)
        pixels_per_mm = BOOK_DPI / MM_PER_INCH

        # 10 percent of the width, 8 percent of the width, 8 percent of the height and 10 percent of the height
        expect(after[NormalizeParam.MARGIN_INNER] == pytest.approx(220 / pixels_per_mm, abs=0.05))
        expect(after[NormalizeParam.MARGIN_OUTER] == pytest.approx(176 / pixels_per_mm, abs=0.05))
        expect(after[NormalizeParam.MARGIN_TOP] == pytest.approx(264 / pixels_per_mm, abs=0.05))
        expect(after[NormalizeParam.MARGIN_BOTTOM] == pytest.approx(330 / pixels_per_mm, abs=0.05))
        # The margins are rounded to a tenth of a millimetre, which is half a pixel at this resolution
        expect(after[NormalizeParam.PAGE_WIDTH] == pytest.approx(2200 + 220 + 176, abs=2))

        assert_expectations()

    async def test_the_page_holds_the_largest_block_of_the_book_in_each_direction(
        self, fx_cv_kit: ProcessingKit
    ) -> None:
        """Verify the page is as wide as the widest block and as high as the highest, which are of two pages.

        :param fx_cv_kit: The processing kit with the real OpenCV plugins.
        :type fx_cv_kit: ProcessingKit
        """
        actor, book_id = await fx_cv_kit.seed_book()
        recipe = await fx_cv_kit.recipe_of(actor, book_id, Stage.GEOMETRY)
        for index, (width, height) in enumerate(((300, 500), (260, 640), (280, 600))):
            await placed_page(fx_cv_kit, book_id, recipe, f'a{index}', block_data(width, height, MEDIAN_LINE_HEIGHT_PX))
        await measure(fx_cv_kit, actor, book_id)
        after = await normalize_params(fx_cv_kit, actor, book_id)
        # The margins are 8, 10, 10 and 8 percent of the largest block, which is 300 pixels wide and 3 of them a millimetre:
        # 10 and 8 mm at the sides, and 17.1 and 21.3 mm at the top and the bottom
        expect(after[NormalizeParam.PAGE_WIDTH] == 300 + (10 + 8) * PIXELS_PER_MM)
        expect(after[NormalizeParam.PAGE_HEIGHT] == math.ceil(640 + (17.1 + 21.3) * PIXELS_PER_MM))
        assert_expectations()

    async def test_every_kind_of_page_gets_the_one_page_size_and_keeps_its_own_margins(
        self, fx_cv_kit: ProcessingKit
    ) -> None:
        """Verify the sheet is the widest and the highest of what the recipes measure, and each recipe keeps its margins.

        The recipe of text pages is measured with the margins of the block, which make a page of 354 by 708 pixels. The
        recipe of colour pictures has margins of its own, wider at the sides and shorter at the top and the bottom, which
        alone make a page of 531 by 699. Neither is the sheet of the book: it is 531 by 708, in both recipes.

        :param fx_cv_kit: The processing kit with the real OpenCV plugins.
        :type fx_cv_kit: ProcessingKit
        """
        actor, book_id = await fx_cv_kit.seed_book()
        recipe = await fx_cv_kit.recipe_of(actor, book_id, Stage.GEOMETRY)

        for index, (width, height, line_height) in enumerate(BLOCKS):
            await placed_page(fx_cv_kit, book_id, recipe, f'a{index}', block_data(width, height, line_height))

        margins: dict[str, object] = {
            NormalizeParam.MARGIN_TOP: 11.0,
            NormalizeParam.MARGIN_BOTTOM: 22.0,
            NormalizeParam.MARGIN_INNER: 33.0,
            NormalizeParam.MARGIN_OUTER: 44.0,
        }
        await set_normalize_params(
            fx_cv_kit,
            actor,
            book_id,
            {NormalizeParam.MARGINS_SOURCE: MarginsSource.MANUAL, **margins},
            StepAt(RecipeKind.COLOR_PICTURE),
        )

        await measure(fx_cv_kit, actor, book_id)
        text = await normalize_params(fx_cv_kit, actor, book_id)
        picture = await normalize_params(fx_cv_kit, actor, book_id, RecipeKind.COLOR_PICTURE)
        types = [
            await normalize_params(fx_cv_kit, actor, book_id, kind, TEXT_SIZE_KEY)
            for kind in (RecipeKind.TEXT, RecipeKind.COLOR_PICTURE)
        ]
        sheet = {NormalizeParam.PAGE_WIDTH: 300 + (33 + 44) * PIXELS_PER_MM, NormalizeParam.PAGE_HEIGHT: 708}

        expect({name: text[name] for name in sheet} == sheet)
        expect({name: picture[name] for name in sheet} == sheet)
        expect({name: text[name] for name in margins} == {n: v for n, v in EXPECTED_PAGE.items() if n in margins})
        expect({name: picture[name] for name in margins} == margins)
        expect(types[0][TypeParam.LINE_HEIGHT] == types[1][TypeParam.LINE_HEIGHT])

        assert_expectations()

    @pytest.mark.parametrize(
        ('scale', 'width'),
        [(None, 300.0 * MARGINS_SHARE), (FAR_SCALE, 450.0 * MARGINS_SHARE)],
        ids=['left-at-its-size', 'brought-to-the-type-of-the-book'],
    )
    async def test_a_page_text_size_leaves_unscaled_is_measured_at_its_own_size(
        self, fx_cv_kit: ProcessingKit, scale: float | None, width: float
    ) -> None:
        """Verify the page is sized by the boxes as Margins placed them, which leaves a far page at its own size.

        Two pages are on the line height of 30 pixels and one is at 20, a third below it, which Text size leaves at 300
        by 600 and out of the pages of text with its limit of 25 percent, and brings to 450 by 900 with a limit of 50.

        :param fx_cv_kit: The processing kit with the real OpenCV plugins.
        :type fx_cv_kit: ProcessingKit
        :param scale: The factor the far page was placed at, or None for a page Text size left at its size.
        :type scale: float | None
        :param width: The width the page of the book comes out at, in pixels.
        :type width: float
        """
        actor, book_id = await fx_cv_kit.seed_book()
        recipe = await fx_cv_kit.recipe_of(actor, book_id, Stage.GEOMETRY)
        on_target = block_data(300, 600, MEDIAN_LINE_HEIGHT_PX)
        far_type = BookOfType(MEDIAN_LINE_HEIGHT_PX, limit=FAR_LIMIT)
        far = block_data(300, 600, None if scale is None else FAR_LINE_HEIGHT_PX, book=far_type)

        for index, placed in enumerate((on_target, on_target, far)):
            await placed_page(fx_cv_kit, book_id, recipe, f'a{index}', placed)

        await measure(fx_cv_kit, actor, book_id)
        after = await normalize_params(fx_cv_kit, actor, book_id)

        expect(after[NormalizeParam.PAGE_WIDTH] == pytest.approx(width, abs=SIZE_TOLERANCE_PX))
        expect(after[NormalizeParam.PAGE_HEIGHT] == pytest.approx(width * 2, abs=SIZE_TOLERANCE_PX))

        assert_expectations()

    async def test_the_sheet_is_sized_by_the_type_the_measure_writes_and_not_the_one_the_pages_were_placed_at(
        self, fx_cv_kit: ProcessingKit
    ) -> None:
        """Verify pages placed at a line height set by hand give the sheet of the line height the measure writes.

        The pages are on 30 pixels, and a run by 36 set by hand placed their boxes of 300 by 600 at 1.2. The measure
        works the line height out again as 30, so the boxes are 300 by 600 by it, as a run after the measure places them.

        :param fx_cv_kit: The processing kit with the real OpenCV plugins.
        :type fx_cv_kit: ProcessingKit
        """
        actor, book_id = await fx_cv_kit.seed_book()
        recipe = await fx_cv_kit.recipe_of(actor, book_id, Stage.GEOMETRY)
        placed = block_data(300, 600, MEDIAN_LINE_HEIGHT_PX, book=BookOfType(PLACED_LINE_PX))
        for index in range(len(BLOCKS)):
            await placed_page(fx_cv_kit, book_id, recipe, f'a{index}', placed)

        await measure(fx_cv_kit, actor, book_id)
        types = await normalize_params(fx_cv_kit, actor, book_id, key=TEXT_SIZE_KEY)
        after = await normalize_params(fx_cv_kit, actor, book_id)

        expect(types[TypeParam.LINE_HEIGHT] == pytest.approx(MEDIAN_LINE_HEIGHT_PX))
        sheet = (NormalizeParam.PAGE_WIDTH, NormalizeParam.PAGE_HEIGHT)
        expect({name: after[name] for name in sheet} == {name: EXPECTED_PAGE[name] for name in sheet})
        assert_expectations()

    @pytest.mark.parametrize('body', [False, True], ids=['placed-by-the-old-type', 'placed-by-the-new-type'])
    async def test_a_new_resolution_of_the_book_counts_the_pages_of_text_by_the_type_the_measure_writes(
        self, fx_cv_kit: ProcessingKit, *, body: bool
    ) -> None:
        """Verify the sheet holds the block of the text and not the larger plate, however the run before counted the text.

        The book goes from 300 to 600 dpi. A run by the line height of 300 dpi finds every page of text twice as far from
        it as it may be, so none counts as text, and a run by the line height of 600 counts them all. The measure writes
        the line height of 600 dpi either way, by which every page of text is text, so the sheet is the block of 300 by
        600 at twice the scan with its margins, and the plate of 400 by 700 is fitted into it.

        :param fx_cv_kit: The processing kit with the real OpenCV plugins.
        :type fx_cv_kit: ProcessingKit
        :param body: Whether the run before the measure counted the pages of text as text.
        :type body: bool
        """
        actor, book_id = await fx_cv_kit.seed_book()
        recipe = await fx_cv_kit.recipe_of(actor, book_id, Stage.GEOMETRY)
        doubled = BookOfType(MEDIAN_LINE_HEIGHT_PX * DOUBLED_DPI / SCAN_DPI, DOUBLED_DPI)

        text = block_data(300, 600, MEDIAN_LINE_HEIGHT_PX, dpi=SCAN_DPI, book=doubled)
        text.data[VersionData.BODY_TYPE] = body
        plate = block_data(400, 700, None, dpi=SCAN_DPI, book=doubled)
        plate.data[VersionData.TYPE_SCALE] = DOUBLED_DPI / SCAN_DPI
        for index, placed in enumerate((*[text] * TEXT_PAGES, plate)):
            await placed_page(fx_cv_kit, book_id, recipe, f'a{index}', placed)

        # Every kind of page shares the resolution of the book
        for kind in RecipeKind:
            at = StepAt(kind=kind, key=TEXT_SIZE_KEY)
            await set_normalize_params(fx_cv_kit, actor, book_id, {TypeParam.BOOK_DPI: DOUBLED_DPI}, at)

        await measure(fx_cv_kit, actor, book_id)
        after = await normalize_params(fx_cv_kit, actor, book_id)

        factor = DOUBLED_DPI / SCAN_DPI
        expect(after[NormalizeParam.PAGE_WIDTH] == pytest.approx(300 * factor * MARGINS_SHARE, abs=SIZE_TOLERANCE_PX))
        expect(after[NormalizeParam.PAGE_HEIGHT] == pytest.approx(600 * factor * MARGINS_SHARE, abs=SIZE_TOLERANCE_PX))
        assert_expectations()

    async def test_the_pages_the_recipe_processed_go_out_of_date(self, fx_cv_kit: ProcessingKit) -> None:
        """Verify a change of the parameters marks the Geometry stage of the pages stale, as every change of a recipe does.

        :param fx_cv_kit: The processing kit with the real OpenCV plugins.
        :type fx_cv_kit: ProcessingKit
        """
        actor, book_id = await fx_cv_kit.seed_book()
        recipe = await fx_cv_kit.recipe_of(actor, book_id, Stage.GEOMETRY)
        pages = [
            await placed_page(fx_cv_kit, book_id, recipe, f'a{index}', block_data(width, height, line_height))
            for index, (width, height, line_height) in enumerate(BLOCKS)
        ]
        await measure(fx_cv_kit, actor, book_id)
        records = [await geometry_record(book_id, page, databases=fx_cv_kit.databases) for page in pages]
        assert all(record.state is StageState.STALE for record in records)

    async def test_measuring_again_changes_nothing_and_marks_nothing(self, fx_cv_kit: ProcessingKit) -> None:
        """Verify a measure that finds the numbers the step has leaves the recipe and the pages as they are.

        :param fx_cv_kit: The processing kit with the real OpenCV plugins.
        :type fx_cv_kit: ProcessingKit
        """
        actor, book_id = await fx_cv_kit.seed_book()
        recipe = await fx_cv_kit.recipe_of(actor, book_id, Stage.GEOMETRY)
        page = await placed_page(fx_cv_kit, book_id, recipe, FIRST_KEY, block_data(300, 600, 30))
        await measure(fx_cv_kit, actor, book_id)
        written = await fx_cv_kit.databases.open(book_id).read(lambda repos: repos.recipes.get(recipe.id))

        def make_fresh(repos: BookRepositories, _book_record: BookRecord) -> None:
            """Make the record of the Geometry stage of the page fresh again, as a run with the measure leaves it.

            :param repos: Repositories of the transaction.
            :type repos: BookRepositories
            :param _book_record: Record of the book, which the work does not need.
            :type _book_record: BookRecord
            """
            record = repos.page_stages.get(PageStageKey(page.id, Stage.GEOMETRY))
            repos.page_stages.save(
                evolve(record, state=StageState.FRESH, basis_id=None, stale_reason=None, judged_id=None)
            )

        await fx_cv_kit.databases.open(book_id).change(make_fresh)
        job = await measure(fx_cv_kit, actor, book_id)
        again = await fx_cv_kit.databases.open(book_id).read(lambda repos: repos.recipes.get(recipe.id))
        record = await geometry_record(book_id, page, databases=fx_cv_kit.databases)
        expect(job.state is JobState.SUCCEEDED)
        expect(again.steps == written.steps)
        expect(again.updated_at == written.updated_at)
        expect(record.state is StageState.FRESH)
        assert_expectations()

    async def test_measuring_again_after_the_resolution_changed_works_the_heights_out_again(
        self, fx_cv_kit: ProcessingKit
    ) -> None:
        """Verify a second measure works the line height out again for the new resolution, over what the first wrote.

        :param fx_cv_kit: The processing kit with the real OpenCV plugins.
        :type fx_cv_kit: ProcessingKit
        """
        actor, book_id = await fx_cv_kit.seed_book()
        recipe = await fx_cv_kit.recipe_of(actor, book_id, Stage.GEOMETRY)
        await placed_page(fx_cv_kit, book_id, recipe, FIRST_KEY, block_data(300, 600, 30, dpi=SCAN_DPI))
        await measure(fx_cv_kit, actor, book_id)
        first = await normalize_params(fx_cv_kit, actor, book_id, key=TEXT_SIZE_KEY)

        # Every kind of page shares the resolution of the book, which the first measure wrote into each
        for kind in RecipeKind:
            doubled = StepAt(kind=kind, key=TEXT_SIZE_KEY)
            await set_normalize_params(fx_cv_kit, actor, book_id, {TypeParam.BOOK_DPI: DOUBLED_DPI}, doubled)

        job = await measure(fx_cv_kit, actor, book_id)
        second = await normalize_params(fx_cv_kit, actor, book_id, key=TEXT_SIZE_KEY)

        expect(job.state is JobState.SUCCEEDED)
        expect((first[TypeParam.BOOK_DPI], first[TypeParam.LINE_HEIGHT]) == (SCAN_DPI, MEDIAN_LINE_HEIGHT_PX))
        expect(
            (second[TypeParam.BOOK_DPI], second[TypeParam.LINE_HEIGHT])
            == (DOUBLED_DPI, pytest.approx(MEDIAN_LINE_HEIGHT_PX * DOUBLED_DPI / SCAN_DPI))
        )
        assert_expectations()

    async def test_a_page_margins_found_no_box_for_or_that_has_no_line_height_is_handled(
        self, fx_cv_kit: ProcessingKit
    ) -> None:
        """Verify a page with no content does not count, and a page with no line height counts by its block alone.

        :param fx_cv_kit: The processing kit with the real OpenCV plugins.
        :type fx_cv_kit: ProcessingKit
        """
        actor, book_id = await fx_cv_kit.seed_book()
        recipe = await fx_cv_kit.recipe_of(actor, book_id, Stage.GEOMETRY)

        await placed_page(fx_cv_kit, book_id, recipe, FIRST_KEY, block_data(300, 600, 30))
        await placed_page(fx_cv_kit, book_id, recipe, 'a1', block_data(300, 600, None))
        await placed_page(fx_cv_kit, book_id, recipe, 'a2', {VersionData.SKIPPED: True, VersionData.CONFIDENCE: 0.0})

        await measure(fx_cv_kit, actor, book_id)
        after = await normalize_params(fx_cv_kit, actor, book_id)
        types = await normalize_params(fx_cv_kit, actor, book_id, key=TEXT_SIZE_KEY)

        expect(types[TypeParam.LINE_HEIGHT] == pytest.approx(MEDIAN_LINE_HEIGHT_PX))
        expect(after[NormalizeParam.PAGE_WIDTH] == EXPECTED_PAGE[NormalizeParam.PAGE_WIDTH])

        assert_expectations()

    async def test_a_book_none_of_whose_pages_margins_placed_has_nothing_to_measure(
        self, fx_cv_kit: ProcessingKit
    ) -> None:
        """Verify the job fails with the reason, and the recipe is left as it was.

        :param fx_cv_kit: The processing kit with the real OpenCV plugins.
        :type fx_cv_kit: ProcessingKit
        """
        actor, book_id = await fx_cv_kit.seed_book()
        before = await normalize_params(fx_cv_kit, actor, book_id)
        job = await measure(fx_cv_kit, actor, book_id)
        expect(job.state is JobState.FAILED)
        expect('nothing to measure' in job.error)
        expect(await normalize_params(fx_cv_kit, actor, book_id) == before)
        assert_expectations()

    async def test_a_book_whose_text_size_is_off_is_measured_by_margins_alone(self, fx_cv_kit: ProcessingKit) -> None:
        """Verify a Text size step that measured no page writes nothing, and the page size of Margins is still written.

        :param fx_cv_kit: The processing kit with the real OpenCV plugins.
        :type fx_cv_kit: ProcessingKit
        """
        actor, book_id = await fx_cv_kit.seed_book()
        recipe = await fx_cv_kit.recipe_of(actor, book_id, Stage.GEOMETRY)
        steps = [evolve(step, enabled=step.processor_key != TEXT_SIZE_KEY) for step in recipe.steps]
        await fx_cv_kit.edit_recipe(actor, book_id, Stage.GEOMETRY, RecipeDraft(steps=steps))
        recipe = await fx_cv_kit.recipe_of(actor, book_id, Stage.GEOMETRY)
        types = await normalize_params(fx_cv_kit, actor, book_id, key=TEXT_SIZE_KEY)

        for index, (width, height, line_height) in enumerate(BLOCKS):
            await placed_page(fx_cv_kit, book_id, recipe, f'a{index}', block_data(width, height, line_height).data)

        job = await measure(fx_cv_kit, actor, book_id)

        after = await normalize_params(fx_cv_kit, actor, book_id)
        expect(job.state is JobState.SUCCEEDED)
        expect({name: after[name] for name in EXPECTED_PAGE} == EXPECTED_PAGE)
        expect(await normalize_params(fx_cv_kit, actor, book_id, key=TEXT_SIZE_KEY) == types)
        assert_expectations()

    async def test_a_measure_of_background_without_a_sample_of_the_paper_fails_and_leaves_geometry_as_it_was(
        self, fx_cv_kit: ProcessingKit
    ) -> None:
        """Verify the measure of Background asks its own steps alone, and fails while no page has a sample of the paper.

        :param fx_cv_kit: The processing kit with the real OpenCV plugins.
        :type fx_cv_kit: ProcessingKit
        """
        actor, book_id = await fx_cv_kit.seed_book()
        recipe = await fx_cv_kit.recipe_of(actor, book_id, Stage.GEOMETRY)
        paper = await fx_cv_kit.recipe_of(actor, book_id, Stage.BACKGROUND)
        for index, (width, height, line_height) in enumerate(BLOCKS):
            await placed_page(fx_cv_kit, book_id, recipe, f'a{index}', block_data(width, height, line_height))
        before = await normalize_params(fx_cv_kit, actor, book_id)

        job = await measure(fx_cv_kit, actor, book_id, Stage.BACKGROUND)

        expect((job.state, job.error) == (JobState.FAILED, NO_PAPER_SEEN))
        expect(await normalize_params(fx_cv_kit, actor, book_id) == before)
        expect(await fx_cv_kit.recipe_of(actor, book_id, Stage.BACKGROUND) == paper)
        assert_expectations()

    async def test_a_recipe_without_a_normalize_step_has_nowhere_to_write_the_measures(
        self, fx_cv_kit: ProcessingKit
    ) -> None:
        """Verify the job fails with the reason when no recipe of the stage has the step, and no page is marked stale.

        :param fx_cv_kit: The processing kit with the real OpenCV plugins.
        :type fx_cv_kit: ProcessingKit
        """
        actor, book_id = await fx_cv_kit.seed_book()
        recipes = [
            await fx_cv_kit.edit_recipe(
                actor,
                book_id,
                Stage.GEOMETRY,
                RecipeDraft(steps=[Step(processor_key=CROP_KEY)], order=OrderMode.FREE),
                kind,
            )
            for kind in RecipeKind
        ]
        page = await placed_page(fx_cv_kit, book_id, recipes[0], FIRST_KEY, block_data(300, 600, 30))

        job = await measure(fx_cv_kit, actor, book_id)
        record = await geometry_record(book_id, page, databases=fx_cv_kit.databases)

        expect(job.state is JobState.FAILED)
        expect(job.error == NO_MEASURING_STEP)
        expect(record.state is StageState.FRESH)
        assert_expectations()

    async def test_a_page_that_does_not_fit_the_bounds_of_the_step_fails_the_job_and_changes_nothing(
        self, fx_cv_kit: ProcessingKit
    ) -> None:
        """Verify a measure that comes out larger than the step allows is refused, and the recipe is left as it was.

        :param fx_cv_kit: The processing kit with the real OpenCV plugins.
        :type fx_cv_kit: ProcessingKit
        """
        actor, book_id = await fx_cv_kit.seed_book()
        recipe = await fx_cv_kit.recipe_of(actor, book_id, Stage.GEOMETRY)
        await placed_page(fx_cv_kit, book_id, recipe, FIRST_KEY, block_data(TOO_WIDE_PX, 600, 30))
        before = await normalize_params(fx_cv_kit, actor, book_id)
        job = await measure(fx_cv_kit, actor, book_id)
        expect(job.state is JobState.FAILED)
        expect(await normalize_params(fx_cv_kit, actor, book_id) == before)
        assert_expectations()


def earlier_data(width: float, height: float) -> dict[str, object]:
    """Build what Margins of an earlier release recorded of a page of the book of 600 dpi it brought to 300 dpi.

    Margins chose the factor of the type then, and recorded the line height after it scaled the box, the letter and the
    resolution of the scan as it found them, and no factor of Text size.

    :param width: Width of the content box in pixels of the scan.
    :type width: float
    :param height: Height of the content box in pixels of the scan.
    :type height: float
    :returns: The data of the version.
    :rtype: dict[str, object]
    """
    return {
        VersionData.CONTENT_BOX: Rect(left=10, top=20, width=width, height=height).to_data(),
        VersionData.BLOCK_SCALE: EARLIER_FACTOR,
        VersionData.LINE_HEIGHT_PX: EARLIER_LINE_PX * EARLIER_FACTOR,
        VersionData.GLYPH_HEIGHT: EARLIER_LETTER_PX,
        VersionData.SCAN_DPI: DOUBLED_DPI,
        VersionData.DPI: SCAN_DPI,
        VersionData.MATCH_TYPE: False,
        VersionData.DPI_CORRECTED: False,
        VersionData.CONFIDENCE: 1.0,
        VersionData.SKIPPED: False,
    }


class TestUpgradedBook:
    """Tests for a book whose pages Margins of an earlier release placed, measured or run before any page runs again."""

    async def test_the_measure_finds_the_type_and_the_sheet_the_earlier_release_placed_the_pages_at(
        self, fx_cv_kit: ProcessingKit
    ) -> None:
        """Verify the measure brings the boxes to the factor Margins chose then, and reads the type Margins measured.

        A book the current release placed at the same type gives the same sheet.

        :param fx_cv_kit: The processing kit with the real OpenCV plugins.
        :type fx_cv_kit: ProcessingKit
        """
        sheets = []
        written = []
        for earlier in (True, False):
            actor, book_id = await fx_cv_kit.seed_book()
            recipe = await fx_cv_kit.recipe_of(actor, book_id, Stage.GEOMETRY)
            for kind in RecipeKind:
                at = StepAt(kind=kind, key=TEXT_SIZE_KEY)
                await set_normalize_params(fx_cv_kit, actor, book_id, {TypeParam.BOOK_DPI: SCAN_DPI}, at)

            for index in range(3):
                book = BookOfType(EARLIER_LINE_PX * EARLIER_FACTOR, SCAN_DPI)
                placed = block_data(*EARLIER_BOX, EARLIER_LINE_PX, DOUBLED_DPI, book)
                await placed_page(
                    fx_cv_kit,
                    book_id,
                    recipe,
                    f'a{index}',
                    Earlier(earlier_data(*EARLIER_BOX), {}) if earlier else placed,
                )

            job = await measure(fx_cv_kit, actor, book_id)
            margins = await normalize_params(fx_cv_kit, actor, book_id)
            sheets.append((job.state, margins[NormalizeParam.PAGE_WIDTH], margins[NormalizeParam.PAGE_HEIGHT]))
            written.append(await normalize_params(fx_cv_kit, actor, book_id, key=TEXT_SIZE_KEY))

        upgraded, current = sheets
        expect(upgraded == current)
        expect(upgraded[0] is JobState.SUCCEEDED)
        expect(written[0][TypeParam.LINE_HEIGHT] == EARLIER_LINE_PX * EARLIER_FACTOR)
        expect(written[0][TypeParam.LETTER_HEIGHT] == EARLIER_LETTER_PX * EARLIER_FACTOR)
        assert_expectations()

    async def test_a_page_run_alone_is_brought_to_the_type_the_earlier_release_brought_the_book_to(
        self, fx_cv_kit: ProcessingKit
    ) -> None:
        """Verify a page scanned at 600 dpi run alone takes the resolution and the line height of the other pages.

        :param fx_cv_kit: The processing kit with the real OpenCV plugins.
        :type fx_cv_kit: ProcessingKit
        """
        actor, book_id = await fx_cv_kit.seed_book()
        recipe = await fx_cv_kit.recipe_of(actor, book_id, Stage.GEOMETRY)
        targets: dict[str, object] = {
            TypeParam.BOOK_DPI.value: SCAN_DPI,
            TypeParam.LINE_HEIGHT.value: EARLIER_LINE_PX * EARLIER_FACTOR,
        }
        for index in range(3):
            await placed_page(fx_cv_kit, book_id, recipe, f'a{index}', Earlier(earlier_data(*EARLIER_BOX), targets))

        page, _ = await fx_cv_kit.seed_scan_page(book_id, order_key='b0')
        fresh = evolve(
            make_page_version(page_id=page.id),
            stage=Stage.GEOMETRY,
            processor=ProcessorRef(key=TEXT_SIZE_KEY, version='9'),
            state=VersionState.READY,
            data={VersionData.LINE_HEIGHT_PX: EARLIER_LINE_PX, VersionData.SCAN_DPI: DOUBLED_DPI},
        )
        plugin = TextSizeBook(TEXT_SIZE_KEY)

        [fields] = await fx_cv_kit.databases.open(book_id).read(
            lambda repos: plugin.for_run(BookContent(repos), Stage.GEOMETRY, [{}], {page.id: fresh}, [page.id])
        )

        assert fields == targets


class TestMarginsSource:
    """Tests for the margins that the user set, which a measure leaves as they are."""

    async def test_a_book_starts_with_measured_margins(self, fx_cv_kit: ProcessingKit) -> None:
        """Verify the normalize step of a new book lets the measure set the margins.

        :param fx_cv_kit: The processing kit with the real OpenCV plugins.
        :type fx_cv_kit: ProcessingKit
        """
        actor, book_id = await fx_cv_kit.seed_book()
        params = await normalize_params(fx_cv_kit, actor, book_id)
        expect(params[NormalizeParam.MARGINS_SOURCE] == MarginsSource.MEASURED)

    async def test_manual_margins_survive_a_measure_while_the_page_follows(self, fx_cv_kit: ProcessingKit) -> None:
        """Verify a measure keeps the four margins, and makes the page the largest of the blocks plus the margins.

        :param fx_cv_kit: The processing kit with the real OpenCV plugins.
        :type fx_cv_kit: ProcessingKit
        """
        actor, book_id = await fx_cv_kit.seed_book()
        recipe = await fx_cv_kit.recipe_of(actor, book_id, Stage.GEOMETRY)
        for index, (width, height, line_height) in enumerate(BLOCKS):
            await placed_page(fx_cv_kit, book_id, recipe, f'a{index}', block_data(width, height, line_height))
        margins: dict[str, object] = {
            NormalizeParam.MARGIN_TOP: 11.0,
            NormalizeParam.MARGIN_BOTTOM: 22.0,
            NormalizeParam.MARGIN_INNER: 33.0,
            NormalizeParam.MARGIN_OUTER: 44.0,
        }
        await set_normalize_params(
            fx_cv_kit, actor, book_id, {NormalizeParam.MARGINS_SOURCE: MarginsSource.MANUAL, **margins}
        )
        job = await measure(fx_cv_kit, actor, book_id)
        after = await normalize_params(fx_cv_kit, actor, book_id)
        expect(job.state is JobState.SUCCEEDED)
        expect({name: after[name] for name in margins} == margins)
        expect(after[NormalizeParam.MARGINS_SOURCE] == MarginsSource.MANUAL)
        # The block is 300 by 600, and a millimetre of it is 3 pixels. The sheet is the largest of the recipes: the
        # manual margins make it 531 wide and 699 high, and the other kinds, which have the margins of the block, make
        # it 354 wide and 708 high
        expect(after[NormalizeParam.PAGE_WIDTH] == 300 + (33 + 44) * PIXELS_PER_MM)
        expect(after[NormalizeParam.PAGE_HEIGHT] == EXPECTED_PAGE[NormalizeParam.PAGE_HEIGHT])
        assert_expectations()

    async def test_measured_margins_are_written_again_once_the_source_is_switched_back(
        self, fx_cv_kit: ProcessingKit
    ) -> None:
        """Verify the measure sets the margins of a step that was manual and is measured again.

        :param fx_cv_kit: The processing kit with the real OpenCV plugins.
        :type fx_cv_kit: ProcessingKit
        """
        actor, book_id = await fx_cv_kit.seed_book()
        recipe = await fx_cv_kit.recipe_of(actor, book_id, Stage.GEOMETRY)
        for index, (width, height, line_height) in enumerate(BLOCKS):
            await placed_page(fx_cv_kit, book_id, recipe, f'a{index}', block_data(width, height, line_height))
        await set_normalize_params(
            fx_cv_kit,
            actor,
            book_id,
            {NormalizeParam.MARGINS_SOURCE: MarginsSource.MANUAL, NormalizeParam.MARGIN_TOP: 11},
        )
        await measure(fx_cv_kit, actor, book_id)
        await set_normalize_params(fx_cv_kit, actor, book_id, {NormalizeParam.MARGINS_SOURCE: MarginsSource.MEASURED})
        await measure(fx_cv_kit, actor, book_id)
        after = await normalize_params(fx_cv_kit, actor, book_id)
        expect({name: after[name] for name in EXPECTED_PAGE} == EXPECTED_PAGE)
        expect(after[NormalizeParam.MARGINS_SOURCE] == MarginsSource.MEASURED)
        assert_expectations()


class TestMeasureApplyStep:
    """Tests for the change that writes the measures, which reads the recipes again."""

    @pytest.mark.parametrize(
        'kind',
        [
            pytest.param(RecipeKind.TEXT, id='recipe-of-text-pages'),
            pytest.param(RecipeKind.BW_PICTURE, id='recipe-of-pictures'),
        ],
    )
    async def test_a_recipe_saved_while_the_book_was_measured_fails_the_job_and_nothing_is_written(
        self, fx_cv_kit: ProcessingKit, monkeypatch: pytest.MonkeyPatch, kind: RecipeKind
    ) -> None:
        """Verify the measure does not write over a recipe a user saved after the measure read it, in any recipe.

        The boxes of the pages are read by a transaction that only reads, and the measure writes in the first
        ``Book.change`` that follows it, which no other change of the job precedes. The recipe is saved just before that
        ``Book.change`` begins, so the measure was made from steps that are not the ones stored any more. The recipe of
        the kind that comes first is written first inside the change, and the change is rolled back as a whole when a
        later one is found changed.

        :param fx_cv_kit: The processing kit with the real OpenCV plugins.
        :type fx_cv_kit: ProcessingKit
        :param monkeypatch: Fixture that restores the catalogue database.
        :type monkeypatch: pytest.MonkeyPatch
        :param kind: The kind of page whose recipe the user saves meanwhile.
        :type kind: RecipeKind
        """
        actor, book_id = await fx_cv_kit.seed_book()
        recipe = await fx_cv_kit.recipe_of(actor, book_id, Stage.GEOMETRY)
        await placed_page(fx_cv_kit, book_id, recipe, FIRST_KEY, block_data(300, 600, 30))
        before = {each: await normalize_params(fx_cv_kit, actor, book_id, each, TEXT_SIZE_KEY) for each in RecipeKind}
        # The save goes in before the first change of a book, and passes through the patched method itself, as the
        # measure's change does
        change = SqlAlchemyBookDatabase.change
        saved = False

        async def save_then_change[T](
            database: SqlAlchemyBookDatabase, work: Callable[[BookRepositories, BookRecord], T]
        ) -> T:
            """Save the recipe of a kind through the form's use case before the first change of a book, then change.

            :param database: The book database that changes the book.
            :type database: SqlAlchemyBookDatabase
            :param work: Function over the repositories of the transaction and the record of the book.
            :type work: Callable[[BookRepositories, BookRecord], T]
            :returns: What the work returns.
            :rtype: T
            """
            nonlocal saved
            if not saved:
                saved = True
                await set_normalize_params(
                    fx_cv_kit, actor, book_id, {TypeParam.LINE_HEIGHT: HAND_LINE_HEIGHT}, StepAt(kind, TEXT_SIZE_KEY)
                )
            return await change(database, work)

        monkeypatch.setattr(SqlAlchemyBookDatabase, 'change', save_then_change)
        job = await measure(fx_cv_kit, actor, book_id)

        after = {each: await normalize_params(fx_cv_kit, actor, book_id, each, TEXT_SIZE_KEY) for each in RecipeKind}
        written_by_hand = {**before[kind], TypeParam.LINE_HEIGHT: HAND_LINE_HEIGHT}

        expect((job.state, job.error) == (JobState.FAILED, MEASURE_OUTDATED))
        expect(after[kind] == written_by_hand)
        expect(
            {each: params for each, params in after.items() if each is not kind}
            == {each: params for each, params in before.items() if each is not kind}
        )

        assert_expectations()


REFERENCE_SCAN_DPI = 300
REFERENCE_PRINT_DPI = 450
REFERENCE_ORDER = 'a0'


async def test_physical_reference_precedes_measurement(fx_cv_kit: ProcessingKit) -> None:
    """A plate's requested DPI determines pitch on the other recipes before sizing.

    :param fx_cv_kit: Real processor catalogue.
    :type fx_cv_kit: ProcessingKit
    """
    width, height, pitch = BLOCKS[0]
    actor, book_id = await fx_cv_kit.seed_book()
    recipe = await fx_cv_kit.recipe_of(actor, book_id, Stage.GEOMETRY)

    data = block_data(
        width=width,
        height=height,
        line_height=pitch,
        dpi=REFERENCE_SCAN_DPI,
        book=BookOfType(pitch * REFERENCE_PRINT_DPI / REFERENCE_SCAN_DPI, REFERENCE_PRINT_DPI),
    )
    await placed_page(kit=fx_cv_kit, book_id=book_id, recipe=recipe, order_key=REFERENCE_ORDER, data=data)

    await set_normalize_params(
        kit=fx_cv_kit,
        actor=actor,
        book_id=book_id,
        changes={TypeParam.BOOK_DPI: REFERENCE_PRINT_DPI},
        at=StepAt(RecipeKind.COLOR_PICTURE, TEXT_SIZE_KEY),
    )

    await measure(kit=fx_cv_kit, actor=actor, book_id=book_id)
    sheets = [
        await normalize_params(kit=fx_cv_kit, actor=actor, book_id=book_id, kind=kind)
        for kind in (RecipeKind.TEXT, RecipeKind.COLOR_PICTURE)
    ]
    types = [
        await normalize_params(kit=fx_cv_kit, actor=actor, book_id=book_id, kind=kind, key=TEXT_SIZE_KEY)
        for kind in (RecipeKind.TEXT, RecipeKind.COLOR_PICTURE)
    ]

    for side in (NormalizeParam.PAGE_WIDTH, NormalizeParam.PAGE_HEIGHT):
        assert sheets[0][side] == sheets[1][side]
    for target in (TypeParam.BOOK_DPI, TypeParam.LINE_HEIGHT):
        assert types[0][target] == types[1][target]

    assert types[0][TypeParam.BOOK_DPI] == REFERENCE_PRINT_DPI
    assert types[0][TypeParam.LINE_HEIGHT] == pitch * REFERENCE_PRINT_DPI / REFERENCE_SCAN_DPI


async def test_template_is_measured_in_book_pixels(fx_cv_kit: ProcessingKit) -> None:
    """The sheet derived from the reference has the same physical size at a different scan DPI.

    :param fx_cv_kit: Isolated processing kit.
    :type fx_cv_kit: ProcessingKit
    """
    actor, book_id = await fx_cv_kit.seed_book()
    recipe = await fx_cv_kit.recipe_of(actor, book_id, Stage.GEOMETRY)

    ratio = REFERENCE_PRINT_DPI / REFERENCE_SCAN_DPI
    width, height, pitch = BLOCKS[0]
    reference = block_data(
        width=width * ratio,
        height=height * ratio,
        line_height=pitch * ratio,
        dpi=REFERENCE_PRINT_DPI,
        book=BookOfType(MEDIAN_LINE_HEIGHT_PX, REFERENCE_SCAN_DPI),
    )
    ordinary = block_data(*LARGE_TEXT_BLOCK, dpi=REFERENCE_SCAN_DPI)

    for key, data in (('a0', ordinary), ('a1', reference), ('a2', ordinary)):
        await placed_page(fx_cv_kit, book_id, recipe, key, data)

    await set_normalize_params(fx_cv_kit, actor, book_id, {NormalizeParam.REFERENCE_PAGE: REFERENCE_POSITION})
    assert (await measure(fx_cv_kit, actor, book_id)).state is JobState.SUCCEEDED

    settings = await normalize_params(fx_cv_kit, actor, book_id)
    types = await normalize_params(fx_cv_kit, actor, book_id, key=TEXT_SIZE_KEY)
    assert types[TypeParam.BOOK_DPI] == REFERENCE_SCAN_DPI
    assert types[TypeParam.LINE_HEIGHT] == MEDIAN_LINE_HEIGHT_PX

    for axis in (NormalizeParam.PAGE_WIDTH, NormalizeParam.PAGE_HEIGHT):
        assert settings[axis] == pytest.approx(EXPECTED_PAGE[axis], abs=SIZE_TOLERANCE_PX)


async def test_conflicting_templates_are_rejected_before_write(fx_cv_kit: ProcessingKit) -> None:
    """Two recipes cannot select different templates for one physical book.

    :param fx_cv_kit: Isolated processing kit.
    :type fx_cv_kit: ProcessingKit
    """
    actor, book_id = await fx_cv_kit.seed_book()
    recipe = await fx_cv_kit.recipe_of(actor, book_id, Stage.GEOMETRY)

    for index, box in enumerate(BLOCKS):
        await placed_page(fx_cv_kit, book_id, recipe, f'a{index}', block_data(*box))

    for position, kind in enumerate((RecipeKind.TEXT, RecipeKind.COLOR_PICTURE), start=1):
        await set_normalize_params(fx_cv_kit, actor, book_id, {NormalizeParam.REFERENCE_PAGE: position}, StepAt(kind))

    before = [await normalize_params(fx_cv_kit, actor, book_id, kind) for kind in RecipeKind]

    job = await measure(fx_cv_kit, actor, book_id)
    assert job.state is JobState.FAILED
    assert 'Conflicting reference page' in job.error
    assert [await normalize_params(fx_cv_kit, actor, book_id, kind) for kind in RecipeKind] == before
