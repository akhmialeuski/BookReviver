"""Tests for the settling of the book in a run, which gives mixed recipes with a partly set sheet one format."""

from typing import TYPE_CHECKING

import pytest
from PIL import Image

from bookreviver.domain.changes import PageChanges
from bookreviver.domain.geometry import Rect
from bookreviver.domain.jobs import JobState, StageRun
from bookreviver.domain.margins import NormalizeParam
from bookreviver.domain.pages import ContentType, PageKind, RecipeKind
from bookreviver.domain.stages import Stage
from bookreviver.domain.versions import VersionData
from tests.harness.builders.domain import open_for
from tests.harness.builders.geometry_books import SHEET_SIZE_PX, seed_kinds_book, sheet
from tests.harness.builders.page_services import make_page_service
from tests.harness.builders.processing import stored_job
from tests.harness.builders.spreads import head_of, run_stage
from tests.harness.images.samples import PAPER

if TYPE_CHECKING:
    from bookreviver.domain.metadata import MetadataMap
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
MIXED_ROLES = (PageKind.TEXT, PageKind.PLATE, PageKind.PLATE, PageKind.BLANK)
MARGINS = (
    NormalizeParam.MARGIN_TOP,
    NormalizeParam.MARGIN_BOTTOM,
    NormalizeParam.MARGIN_INNER,
    NormalizeParam.MARGIN_OUTER,
)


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
        params = {
            RecipeKind.TEXT: margins,
            RecipeKind.COLOR_PICTURE: margins,
            owner: {**margins, fixed: requested, NormalizeParam.BOOK_DPI: dpi},
        }
        actor, book_id, pages = await seed_kinds_book(kit, pages=text_and_plate(), params=params)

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
            RecipeKind.COLOR_PICTURE: {
                **dict.fromkeys(MARGINS, MARGIN_MM),
                NormalizeParam.PAGE_WIDTH: NARROW_WIDTH,
                NormalizeParam.BOOK_DPI: PRINT_DPI,
            },
            RecipeKind.TEXT: dict.fromkeys((NormalizeParam.MARGIN_INNER, NormalizeParam.MARGIN_OUTER), WIDE_MARGIN_MM),
        }
        actor, book_id, _ = await seed_kinds_book(kit, pages=text_and_plate(), params=params)

        job = await kit.service().start_run(open_for(actor, book_id), Stage.GEOMETRY, StageRun(stage=Stage.GEOMETRY))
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
            NormalizeParam.KEEP_TYPE: True,
            NormalizeParam.LINE_HEIGHT: PLATE_PITCH,
            NormalizeParam.LETTER_HEIGHT: PLATE_GLYPH,
        }

        if fixed_plate:
            width, height = COMMON_SHEET
            plate = {
                **plate,
                NormalizeParam.PAGE_WIDTH: width,
                NormalizeParam.PAGE_HEIGHT: height,
                NormalizeParam.BOOK_DPI: PRINT_DPI,
            }

        actor, book_id, (text, picture) = await seed_kinds_book(
            kit, pages=text_and_plate(LAST), params={RecipeKind.COLOR_PICTURE: plate}
        )

        fields = (NormalizeParam.LINE_HEIGHT, NormalizeParam.LETTER_HEIGHT, NormalizeParam.BOOK_DPI)
        targets = []
        for selection in (None, None, (text.id, picture.id), (text.id,), (picture.id,), None):
            await run_stage(kit, actor, book_id, StageRun(stage=Stage.GEOMETRY, page_ids=selection))

            version = await head_of(kit, book_id, text, Stage.GEOMETRY)
            other = await head_of(kit, book_id, picture, Stage.GEOMETRY)
            assert other.params[NormalizeParam.LINE_HEIGHT] == PLATE_PITCH

            frame = Rect.from_data(version.data[VersionData.CONTENT_FRAME])
            opposite = Rect.from_data(other.data[VersionData.CONTENT_FRAME])
            assert (frame.width, frame.height) == (opposite.width, opposite.height)
            assert frame.left + frame.width + opposite.left == pytest.approx(version.data[VersionData.WIDTH_PX])

            targets.append(tuple(version.params[field] for field in fields))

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
            RecipeKind.COLOR_PICTURE: {
                NormalizeParam.PAGE_WIDTH: width,
                NormalizeParam.BOOK_DPI: PRINT_DPI,
                NormalizeParam.KEEP_TYPE: True,
            },
            RecipeKind.BW_PICTURE: {NormalizeParam.PAGE_HEIGHT: height, NormalizeParam.KEEP_TYPE: True},
        }

        actor, book_id, pages = await seed_kinds_book(kit, pages=scans, params=params)
        text, _, mono, blank = pages

        await make_page_service((kit.events, kit.board)).update(
            open_for(actor, book_id), mono.id, PageChanges(content_type=ContentType.BW_PICTURE)
        )

        for selection in (None, (text.id, blank.id), (blank.id,), (mono.id,), None):
            await run_stage(kit, actor, book_id, StageRun(stage=Stage.GEOMETRY, page_ids=selection))

            for page in pages:
                version = await head_of(kit, book_id, page, Stage.GEOMETRY)
                assert (version.data[VersionData.WIDTH_PX], version.data[VersionData.HEIGHT_PX]) == COMMON_SHEET
