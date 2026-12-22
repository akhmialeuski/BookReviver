"""Tests for the size of the page of the book, which holds every box as the normalize step will place it.

The step scales a box to the target line height, except where the line height of its page is farther from the target
than ``max_scale_change``: that page is left at its own size. The size of the page of the book is worked out from the
boxes as they will stand, so a box the step leaves alone is counted as it is. The page holds the text block of the book,
the largest box of the pages of text within Tukey's fence, and a page whose type the step does not scale is fitted into
it rather than making it larger.
"""

import math
from typing import TYPE_CHECKING, NamedTuple

import pytest
from attrs import evolve

from bookreviver.domain.errors import ConflictError
from bookreviver.domain.margins import MM_PER_INCH, NOMINAL_BLOCK_MM, MarginScale, NormalizeParam
from bookreviver.plugins.geometry.block_fit import smallest_block
from bookreviver.plugins.geometry.normalize_book import (
    BlockMeasure,
    BookSize,
    NormalizeBook,
    PageSetting,
    wants_the_book,
)
from tests.harness.builders.domain import make_page, make_page_version

if TYPE_CHECKING:
    from bookreviver.domain.metadata import MetadataMap

KNOWN_DPI = 300
FIXED_WIDTH_PX = 500
FIXED_HEIGHT_PX = 700
BLOCK_PX: tuple[float, float] = (300.0, 600.0)
# The line height of the book, which the median of the pages is
TARGET_LINE_PX: float = 30.0
# The height of a small letter of the book, which the measure records beside the line height
LETTER_PX: float = 14.0
# The share of the box that the margins the measure writes add, which are 8, 10, 10 and 8 percent of the box
MEASURED_SHARE: float = 1.18
# The margins of a step that was not measured, which are 25 mm across the page and 25 mm down it
DEFAULT_SIDE_MM: float = 25.0
SIZE_TOLERANCE_PX: float = 3.0
# A box half again as high as the block of the book, past Tukey's fence of the pages around it
OUTLIER_HEIGHT_PX: float = 900.0
# A wide scan whose height is within the height fence until it is fitted to the common width.
WIDE_SCAN_PX = (918.0, 1520.0)
TEXT_WIDTH_PX = 892.0
FULL_HEIGHTS_PX = (1350, 1380, 1400, 1420, 1440, 1460)
COMPACT_COVERAGE = 80.0
ALTERNATE_COVERAGE = 90.0
CHAPTER_END_HEIGHT = 180.0
CASE_ARG: str = 'case'
NORMALIZE_KEY: str = 'geometry.normalize'
# The resolution, the height of the body letter and the sheet of a book whose pages were scanned at two resolutions
BOOK_DPI: int = 300
BODY_LETTER_PX: int = 20
SHEET_PX: tuple[int, int] = (600, 800)
# A resolution two recipes cannot share with BOOK_DPI
CONFLICTING_DPI: int = 600
# Blocks of every shape, from short and wide to tall and narrow, and the sizing that asks for the smallest block
SHORT_BLOCK_PX: tuple[int, int] = (400, 200)
PORTRAIT_BLOCK_PX: tuple[int, int] = (400, 800)
SQUARE_BLOCK_PX: tuple[int, int] = (600, 600)
LANDSCAPE_BLOCK_PX: tuple[int, int] = (800, 400)
WIDE_BLOCK_PX: tuple[int, int] = (900, 600)
BLOCK_SHAPES: tuple[tuple[int, int], ...] = (
    SHORT_BLOCK_PX,
    PORTRAIT_BLOCK_PX,
    SQUARE_BLOCK_PX,
    LANDSCAPE_BLOCK_PX,
    WIDE_BLOCK_PX,
)
SHAPE_LINE_PX: int = 30
SHAPE_DPI: int = 254
PLATE_SIDE_MM: float = 20.0
PLATE_TOP_MM: float = 30.0
# Line pitches of the ordinary pages of the sheet a book keeps and of a chapter set in another type
RETAINED_PITCH_PX: float = 24.0
CHAPTER_PITCH_PX: float = 32.0
BODY_SHEET_PX: tuple[int, int] = (FIXED_WIDTH_PX, FIXED_HEIGHT_PX)
TURNED_SHEET_PX: tuple[int, int] = (FIXED_HEIGHT_PX, FIXED_WIDTH_PX)
# A page of the book whose selection holds the running text and a band of notes under it, and pages without notes
NOTES_PAGE_WIDTH_PX: int = 600
NOTES_FRAME_HEIGHT_PX: int = 900
NOTES_BODY_HEIGHT_PX: int = 600
NOTES_LINE_PX: int = 20
NOTES_BOOK_LENGTH: int = 24
ANNOTATED_COUNT: int = 7
NOTES_NARROW_WIDTH_PX: int = 400
NOTES_SHORT_HEIGHT_PX: int = 500
# The share of the complete height a page with notes keeps when its reduction is limited to 8 percent
NOTE_RETAINED_SHARE: float = 0.92
# An annotated page wider than the block the other pages give, so the sheet reduces it to the width of the block
WIDE_NOTES_WIDTH_PX: int = 700
NOTES_COVERAGE: float = 95.0
# A selection with a running head over the running text, and a chapter opening that has none
HEADED_FRAME_HEIGHT_PX: int = 700
OPENING_HEIGHT_PX: int = 650
ORDINARY_BLOCK: BlockMeasure = BlockMeasure(
    width=NOTES_PAGE_WIDTH_PX, height=NOTES_BODY_HEIGHT_PX, line_height=NOTES_LINE_PX
)
ANNOTATED_BLOCK: BlockMeasure = BlockMeasure(
    width=NOTES_PAGE_WIDTH_PX,
    height=NOTES_FRAME_HEIGHT_PX,
    line_height=NOTES_LINE_PX,
    body_height=NOTES_BODY_HEIGHT_PX,
)
COMPLETE_BLOCK: BlockMeasure = evolve(ANNOTATED_BLOCK, body_height=None)
NO_MARGINS: dict[str, object] = dict.fromkeys(
    (
        NormalizeParam.MARGIN_TOP,
        NormalizeParam.MARGIN_BOTTOM,
        NormalizeParam.MARGIN_INNER,
        NormalizeParam.MARGIN_OUTER,
    ),
    0,
)
SMALLEST_AREA: dict[str, object] = {
    NormalizeParam.HEIGHT_COVERAGE.value: COMPACT_COVERAGE,
    NormalizeParam.MINIMUM_AREA.value: True,
}


class CompleteFrameCase(NamedTuple):
    """A book whose annotated pages must be sized by their complete selection.

    :ivar pages: The pages of the book.
    :ivar reference: The page whose format the book takes, or None.
    :ivar params: The parameters of the step.
    """

    pages: list[BlockMeasure]
    reference: BlockMeasure | None
    params: MetadataMap


COMPLETE_FRAME_CASES: dict[str, CompleteFrameCase] = {
    'no-ordinary-peer': CompleteFrameCase(pages=[ANNOTATED_BLOCK], reference=None, params={}),
    'peer-keeps-its-type': CompleteFrameCase(
        pages=[ANNOTATED_BLOCK, evolve(ORDINARY_BLOCK, keep_type=True)], reference=None, params={}
    ),
    'annotated-template': CompleteFrameCase(
        pages=[ORDINARY_BLOCK, ANNOTATED_BLOCK], reference=ANNOTATED_BLOCK, params={}
    ),
    'fixed-height': CompleteFrameCase(
        pages=[ORDINARY_BLOCK, ANNOTATED_BLOCK],
        reference=None,
        params={NormalizeParam.PAGE_HEIGHT: NOTES_SHORT_HEIGHT_PX},
    ),
}


class CapCase(NamedTuple):
    """A page whose line height is far from the target, the limit the step has, and the largest box that results.

    :ivar current: The parameters of the step.
    :ivar far_line_height: The line height of the page whose box is the one to watch, in pixels.
    :ivar width: Width of the largest box of the book as the step places the boxes, in pixels.
    :ivar height: Height of the largest box of the book, in pixels.
    """

    current: MetadataMap
    far_line_height: float
    width: float
    height: float


CAP_CASES: tuple[CapCase, ...] = (
    # 20 is a third below the target, past the default limit of 25 percent, so the page stays 300 by 600 and is no
    # page of text, and the block is the two pages on the target
    CapCase(current={}, far_line_height=20.0, width=300.0, height=600.0),
    # With the limit at 50 percent the same page is scaled by half again, to 450 by 900, inside Tukey's fence
    CapCase(current={NormalizeParam.MAX_SCALE_CHANGE: 50.0}, far_line_height=20.0, width=450.0, height=900.0),
    # 22.5 is exactly a quarter below the target, which is still within the limit, so the box becomes 400 by 800
    CapCase(current={}, far_line_height=22.5, width=400.0, height=800.0),
    # 22.4 is just past the limit, so the box stays as it is and the block is the pages on the target
    CapCase(current={}, far_line_height=22.4, width=300.0, height=600.0),
    # A limit of 0 scales no page that is not on the target, so the block is the pages on the target
    CapCase(current={NormalizeParam.MAX_SCALE_CHANGE: 0.0}, far_line_height=20.0, width=300.0, height=600.0),
)
CAP_IDS: tuple[str, ...] = (
    'beyond-the-default-limit',
    'a-wider-limit-of-the-step',
    'exactly-at-the-limit',
    'just-past-the-limit',
    'no-change-allowed',
)


def book_with(far_line_height: float) -> list[BlockMeasure]:
    """Make the boxes of a book: two pages on the target and one far from it.

    Three pages are too few for Tukey's fence to mark one as an outlier, so the block is the largest page of text.

    :param far_line_height: The line height of the last page, in pixels.
    :type far_line_height: float
    :returns: The measures, whose median line height is the target.
    :rtype: list[BlockMeasure]
    """
    width, height = BLOCK_PX
    on_target = [BlockMeasure(width=width, height=height, line_height=TARGET_LINE_PX) for _ in range(2)]
    return [*on_target, BlockMeasure(width=width, height=height, line_height=far_line_height)]


class TestBookSizeCapsTheScale:
    """Tests for the boxes the page of the book holds: each is brought to the target as far as the step brings it."""

    @pytest.mark.parametrize(CASE_ARG, CAP_CASES, ids=CAP_IDS)
    def test_the_measured_page_holds_the_boxes_as_the_step_places_them(self, case: CapCase) -> None:
        """Verify the page is the largest box the step gives a page, with the margins the measure writes.

        :param case: The limit of the step, the far page and the largest box that results.
        :type case: CapCase
        """
        measured = BookSize(book_with(case.far_line_height)).measured(case.current)
        expected = (case.width * MEASURED_SHARE, case.height * MEASURED_SHARE)
        assert (measured[NormalizeParam.PAGE_WIDTH], measured[NormalizeParam.PAGE_HEIGHT]) == pytest.approx(
            expected, abs=SIZE_TOLERANCE_PX
        )

    @pytest.mark.parametrize(CASE_ARG, CAP_CASES, ids=CAP_IDS)
    def test_the_page_by_the_book_holds_the_boxes_as_the_step_places_them(self, case: CapCase) -> None:
        """Verify a run that takes the page by the book gives the same page, with the margins the step has.

        :param case: The limit of the step, the far page and the largest box that results.
        :type case: CapCase
        """
        page = BookSize(book_with(case.far_line_height)).by_the_book(case.current)
        # The margins of a step that was not measured are 25 mm across and 25 mm down, in millimetres of a box that is
        # taken for 100 mm wide, so each is a quarter of the width of the box
        margin_px = case.width * DEFAULT_SIDE_MM / NOMINAL_BLOCK_MM
        expected = (case.width + margin_px, case.height + margin_px)
        assert (page[NormalizeParam.PAGE_WIDTH], page[NormalizeParam.PAGE_HEIGHT]) == pytest.approx(
            expected, abs=SIZE_TOLERANCE_PX
        )

    def test_a_page_of_another_recipe_counts_by_the_limit_of_its_own_step(self) -> None:
        """Verify the limit of the step being measured does not enlarge a page that its own step leaves at its size.

        The far page is a third below the target and was placed by a step that allows no change, so it stays out of
        the text block even though the step being measured would scale it by half again, to 450 by 900.
        """
        *on_target, far = book_with(far_line_height=20.0)
        pinned = [*on_target, BlockMeasure(width=far.width, height=far.height, line_height=far.line_height, limit=0.0)]
        page = BookSize(pinned).by_the_book({NormalizeParam.MAX_SCALE_CHANGE: 50.0})
        width, height = BLOCK_PX
        margin_px = width * DEFAULT_SIDE_MM / NOMINAL_BLOCK_MM
        assert (page[NormalizeParam.PAGE_WIDTH], page[NormalizeParam.PAGE_HEIGHT]) == pytest.approx(
            (width + margin_px, height + margin_px), abs=SIZE_TOLERANCE_PX
        )

    def test_the_resolution_of_the_margins_follows_the_scale_the_step_applies(self) -> None:
        """Verify a page the step leaves at its size does not make the pixels of a millimetre larger than they are.

        The page is 20 pixels between lines against 30, which is past the limit, so it stays at 300 dpi; counted as
        scaled it would be at 450 dpi and the margins in millimetres would come out a third shorter.
        """
        width, height = BLOCK_PX
        on_target = [BlockMeasure(width=width, height=height, line_height=TARGET_LINE_PX, dpi=300.0) for _ in range(3)]
        far = BlockMeasure(width=100.0, height=200.0, line_height=20.0, dpi=300.0)
        measured = BookSize([*on_target, far]).measured({})
        # A tenth of a block of 300 pixels at 300 dpi is 2.54 mm
        assert measured[NormalizeParam.MARGIN_INNER] == pytest.approx(width / 10 / (300.0 / MM_PER_INCH), abs=0.05)


class TestBookSizeTakesTheTextBlock:
    """Tests for the block of the book: the pages of text make it, and every other page is fitted into it."""

    @staticmethod
    def page_of(measures: list[BlockMeasure]) -> tuple[float, float]:
        """Give the width and the height of the block of a book, the page without the margins of a step not measured.

        :param measures: The boxes of the pages of the book.
        :type measures: list[BlockMeasure]
        :returns: Width and height of the block in pixels.
        :rtype: tuple[float, float]
        """
        page = BookSize(measures).by_the_book({})
        page_width, page_height = float(page[NormalizeParam.PAGE_WIDTH]), float(page[NormalizeParam.PAGE_HEIGHT])
        width = page_width / (1 + DEFAULT_SIDE_MM / NOMINAL_BLOCK_MM)
        return width, page_height - (page_width - width)

    def test_coverage_uses_real_heights_and_excludes_short_endings(self) -> None:
        """The empirical quantile covers five of six regular pages after removing the short chapter ending."""
        pages = [
            BlockMeasure(width=TEXT_WIDTH_PX, height=height, line_height=TARGET_LINE_PX, dpi=KNOWN_DPI)
            for height in (*FULL_HEIGHTS_PX, CHAPTER_END_HEIGHT)
        ]
        book = BookSize(measures=pages)
        compact = book.by_the_book(current={NormalizeParam.HEIGHT_COVERAGE: COMPACT_COVERAGE})
        height = FULL_HEIGHTS_PX[-2]
        assert compact[NormalizeParam.PAGE_HEIGHT] == math.ceil(height + DEFAULT_SIDE_MM * KNOWN_DPI / MM_PER_INCH)
        assert compact[NormalizeParam.PAGE_WIDTH] == book.by_the_book(current={})[NormalizeParam.PAGE_WIDTH]

    def test_fixed_width_controls_automatic_height_without_dpi(self) -> None:
        """Fit to the inner width derived from the user's sheet before determining its height."""
        width, height = WIDE_SCAN_PX
        book = BookSize(measures=[BlockMeasure(width=width, height=height, line_height=TARGET_LINE_PX)])
        page = book.by_the_book(current={NormalizeParam.PAGE_WIDTH: FIXED_WIDTH_PX})
        inner = FIXED_WIDTH_PX * NOMINAL_BLOCK_MM / (NOMINAL_BLOCK_MM + DEFAULT_SIDE_MM)
        assert page[NormalizeParam.PAGE_HEIGHT] == math.ceil(height * inner / width + FIXED_WIDTH_PX - inner)
        assert NormalizeParam.PAGE_WIDTH not in page

    def test_one_compact_setting_applies_to_all_recipes(self) -> None:
        """An illustration recipe at the default must not undo the text recipe's requested coverage."""
        plugin = NormalizeBook(key=NORMALIZE_KEY)
        field = NormalizeParam.HEIGHT_COVERAGE
        compact = {field.value: COMPACT_COVERAGE}
        assert plugin.common_inputs(steps=[{}, compact]) == compact
        assert plugin.common_inputs(steps=[compact, {}]) == compact
        with pytest.raises(ConflictError, match=field.value):
            plugin.common_inputs(steps=[compact, {field.value: ALTERNATE_COVERAGE}])

    def test_height_follows_the_uniform_width_fit(self) -> None:
        """A block outside only the width fence must contribute its fitted height to both measurements."""
        pages = [
            BlockMeasure(width=TEXT_WIDTH_PX, height=height, line_height=TARGET_LINE_PX, dpi=KNOWN_DPI)
            for height in FULL_HEIGHTS_PX
        ]

        width, height = WIDE_SCAN_PX
        pages.append(BlockMeasure(width=width, height=height, line_height=TARGET_LINE_PX, dpi=KNOWN_DPI))

        book = BookSize(measures=pages)
        expected = height * TEXT_WIDTH_PX / width

        for result in (book.by_the_book(current={}), book.measured(current={})):
            horizontal = result.get(NormalizeParam.MARGIN_INNER, 0) + result.get(NormalizeParam.MARGIN_OUTER, 0)
            vertical = result.get(NormalizeParam.MARGIN_TOP, 0) + result.get(NormalizeParam.MARGIN_BOTTOM, 0)
            assert result[NormalizeParam.PAGE_WIDTH] == math.ceil(
                TEXT_WIDTH_PX + (horizontal or DEFAULT_SIDE_MM) * KNOWN_DPI / MM_PER_INCH
            )
            assert result[NormalizeParam.PAGE_HEIGHT] == math.ceil(
                expected + (vertical or DEFAULT_SIDE_MM) * KNOWN_DPI / MM_PER_INCH
            )

    def test_a_page_of_text_past_the_fence_does_not_enlarge_the_block(self) -> None:
        """Verify a taller page of text, such as one whose box takes in a stain under the text, is left out of the block.

        Six pages are 300 by 600 and 610 high, and one is 900 high, far past the upper quartile, so the block is the
        tallest of the six.
        """
        width, height = BLOCK_PX
        pages = [BlockMeasure(width=width, height=height + index * 2, line_height=TARGET_LINE_PX) for index in range(6)]
        tall = BlockMeasure(width=width, height=OUTLIER_HEIGHT_PX, line_height=TARGET_LINE_PX)
        assert self.page_of([*pages, tall]) == pytest.approx((width, height + 10), abs=SIZE_TOLERANCE_PX)

    def test_a_page_whose_type_is_kept_is_fitted_into_the_block_of_the_text(self) -> None:
        """Verify a plate wider than the text, whose type the step keeps, does not make the page of the book wider."""
        width, height = BLOCK_PX
        text = [BlockMeasure(width=width, height=height, line_height=TARGET_LINE_PX) for _ in range(2)]
        plate = BlockMeasure(width=width * 2, height=height, line_height=None, keep_type=True)
        assert self.page_of([*text, plate]) == pytest.approx(BLOCK_PX, abs=SIZE_TOLERANCE_PX)

    def test_a_book_with_no_page_of_text_holds_every_box(self) -> None:
        """Verify the block of a book of pages whose type is kept is the largest box in each direction."""
        width, height = BLOCK_PX
        boxes = [
            BlockMeasure(width=width, height=height, line_height=None, keep_type=True),
            BlockMeasure(width=width / 2, height=OUTLIER_HEIGHT_PX, line_height=None, keep_type=True),
        ]
        assert self.page_of(boxes) == pytest.approx((width, OUTLIER_HEIGHT_PX), abs=SIZE_TOLERANCE_PX)

    def test_both_passes_apply_the_same_joint_constraint(self) -> None:
        """Verify shared recipe inputs, template priority and manual dimension precedence."""
        plugin = NormalizeBook(key=NORMALIZE_KEY)
        assert plugin.common_inputs([{}, SMALLEST_AREA]) == SMALLEST_AREA

        pages = [
            BlockMeasure(width=width, height=height, line_height=SHAPE_LINE_PX, dpi=SHAPE_DPI)
            for width, height in BLOCK_SHAPES
        ]
        book = BookSize(pages)
        ordinary = book.by_the_book(current=SMALLEST_AREA)

        template = BookSize(pages, reference=pages[-1])
        assert template.by_the_book(current=SMALLEST_AREA) == template.by_the_book(current={})

        fixed_width = {**SMALLEST_AREA, NormalizeParam.PAGE_WIDTH: WIDE_BLOCK_PX[0]}
        assert NormalizeParam.PAGE_WIDTH not in book.by_the_book(current=fixed_width)

        width, height = smallest_block(BLOCK_SHAPES, COMPACT_COVERAGE)
        matching = BookSize([BlockMeasure(width=width, height=height, line_height=SHAPE_LINE_PX, dpi=SHAPE_DPI)])
        assert ordinary == matching.by_the_book(current={})
        assert book.measured(current=SMALLEST_AREA) == matching.measured(current={})


class TestNormalizeBook:
    """Tests for the answers of the half of the normalize step that need no book."""

    @pytest.mark.parametrize(
        ('params', 'left'),
        [
            ({}, True),
            ({NormalizeParam.PAGE_WIDTH: FIXED_WIDTH_PX, NormalizeParam.PAGE_HEIGHT: FIXED_HEIGHT_PX}, True),
            (
                {
                    NormalizeParam.PAGE_WIDTH: FIXED_WIDTH_PX,
                    NormalizeParam.PAGE_HEIGHT: FIXED_HEIGHT_PX,
                    NormalizeParam.LINE_HEIGHT: TARGET_LINE_PX,
                },
                False,
            ),
            (
                {
                    NormalizeParam.PAGE_WIDTH: FIXED_WIDTH_PX,
                    NormalizeParam.PAGE_HEIGHT: FIXED_HEIGHT_PX,
                    NormalizeParam.LINE_HEIGHT: TARGET_LINE_PX,
                    NormalizeParam.BOOK_DPI: KNOWN_DPI,
                },
                False,
            ),
            (
                {
                    NormalizeParam.PAGE_WIDTH: 0,
                    NormalizeParam.PAGE_HEIGHT: FIXED_HEIGHT_PX,
                    NormalizeParam.LINE_HEIGHT: TARGET_LINE_PX,
                },
                True,
            ),
        ],
        ids=['nothing-given', 'no-line-height', 'no-resolution', 'everything-given', 'a-zero-width'],
    )
    def test_a_field_that_is_zero_or_missing_is_left_to_the_book(self, params: MetadataMap, *, left: bool) -> None:
        """Verify the page size and the line height are left to the book until each has a value.

        :param params: Parameters of the step as a recipe stores them.
        :type params: MetadataMap
        :param left: Whether a field is left to the book.
        :type left: bool
        """
        assert NormalizeBook(NORMALIZE_KEY).leaves_to_book(params) is left

    def test_a_book_of_pages_without_a_resolution_is_settled_by_its_measure(self) -> None:
        """Verify the measure of a book whose pages carry no DPI, such as photographs, leaves nothing to the book."""
        measures = [
            BlockMeasure(width=BLOCK_PX[0], height=BLOCK_PX[1], line_height=TARGET_LINE_PX, letters=LETTER_PX)
            for _ in range(3)
        ]

        written = BookSize(measures).measured({})

        assert NormalizeParam.BOOK_DPI not in written
        assert not wants_the_book(written)

    @pytest.mark.parametrize(
        ('params', 'size'),
        [
            ({NormalizeParam.PAGE_WIDTH: FIXED_WIDTH_PX, NormalizeParam.PAGE_HEIGHT: FIXED_HEIGHT_PX}, (500, 700)),
            ({NormalizeParam.PAGE_WIDTH: FIXED_WIDTH_PX, NormalizeParam.PAGE_HEIGHT: 0}, None),
            ({NormalizeParam.PAGE_WIDTH: 500.5, NormalizeParam.PAGE_HEIGHT: FIXED_HEIGHT_PX}, None),
            ({}, None),
        ],
        ids=['both-sides', 'a-zero-height', 'a-width-that-is-no-whole-number', 'nothing-given'],
    )
    def test_the_page_size_is_told_once_both_sides_are_whole_pixels(
        self, params: MetadataMap, size: tuple[int, int] | None
    ) -> None:
        """Verify the step tells the size it brings every page to only when the parameters hold a whole one.

        :param params: Parameters of the step as a recipe stores them.
        :type params: MetadataMap
        :param size: The size told, or None.
        :type size: tuple[int, int] | None
        """
        assert NormalizeBook(NORMALIZE_KEY).page_size(params) == size


class TestBookSizeByTheType:
    """Tests for the resolution and the letter height the measure of the book settles on."""

    def test_measure_normalises_before_median_and_partial_run_holds_the_sheet(self) -> None:
        """Measure two resolutions, exclude special type, and keep the established sheet during a partial run."""
        measures = [
            BlockMeasure(width=300, height=500, line_height=36, dpi=300, letters=20),
            BlockMeasure(width=600, height=1000, line_height=96, dpi=600, letters=40),
            BlockMeasure(width=100, height=120, line_height=16, dpi=300, letters=9, keep_type=True),
        ]

        params = BookSize(measures=measures).by_the_book(current={})

        assert params[NormalizeParam.BOOK_DPI] == BOOK_DPI
        assert params[NormalizeParam.LETTER_HEIGHT] == BODY_LETTER_PX
        assert params[NormalizeParam.LINE_HEIGHT] == 42
        held = PageSetting(line_height=42, width=600, height=800, dpi=300, letters=20)
        single = BookSize(measures=[BlockMeasure(width=1500, height=2000, line_height=96, dpi=600, letters=40)])

        repeated = single.by_the_book(current={}, held=held)

        assert repeated[NormalizeParam.PAGE_WIDTH] == SHEET_PX[0]
        assert repeated[NormalizeParam.PAGE_HEIGHT] == SHEET_PX[1]
        assert repeated[NormalizeParam.BOOK_DPI] == BOOK_DPI

    def test_uncalibrated_scans_cannot_move_a_known_physical_reference(self) -> None:
        """Verify only calibrated pages establish the type and DPI when one is available."""
        known = BlockMeasure(width=300, height=400, letters=20, dpi=300, line_height=None)
        wrong = BlockMeasure(width=600, height=800, letters=40, dpi=72, match=True, line_height=None)
        unknown = BlockMeasure(width=600, height=800, letters=40, dpi=None, match=True, line_height=None)

        assert BookSize([known, wrong, unknown]).by_the_book({}) == BookSize([known]).by_the_book({})

    @pytest.mark.parametrize('tag', [None, 72, 600])
    def test_unreliable_resolution_cannot_change_the_book_pitch(self, tag: int | None) -> None:
        """Ignore raw line spacing when a trusted physical measurement is available.

        :param tag: Absent or superseded DPI.
        :type tag: int | None
        """
        reference = BlockMeasure(width=518, height=728, letters=9, dpi=300, line_height=20)
        other = BlockMeasure(width=1036, height=1456, letters=18, dpi=tag, match=True, line_height=40)
        original = BookSize([reference])
        mixed = BookSize([reference, other])

        assert mixed.by_the_book({}) == original.by_the_book({})
        assert mixed.measured({}) == original.measured({})

    def test_pitch_uses_the_glyph_ratio_when_only_the_short_page_has_dpi(self) -> None:
        """The measured reference letter remains usable when its page has a single line."""
        title = BlockMeasure(width=518, height=100, letters=9, dpi=300, line_height=None)
        other = BlockMeasure(width=1036, height=1456, letters=18, dpi=72, match=True, line_height=40)
        target = BookSize([title, other])

        assert target.by_the_book({})['line_height'] == 20
        assert target.measured({})['line_height'] == 20


class TestCommonInputs:
    """Tests for NormalizeBook.common_inputs."""

    def test_explicit_dpi_is_an_equality_constraint(self) -> None:
        """Reject contradictory book resolutions and ignore missing settings."""
        plugin = NormalizeBook(NORMALIZE_KEY)
        explicit = {NormalizeParam.BOOK_DPI.value: BOOK_DPI}
        other = {NormalizeParam.BOOK_DPI.value: CONFLICTING_DPI}

        assert plugin.common_inputs([{}, {}]) == {}
        assert plugin.common_inputs([{}, explicit, explicit]) == explicit
        assert plugin.common_inputs([explicit, {}]) == explicit
        with pytest.raises(ConflictError, match=NormalizeParam.BOOK_DPI.value):
            plugin.common_inputs([explicit, other, {}])


class TestBookSizeByTheBook:
    """Tests for BookSize.by_the_book."""

    def test_illustration_only_book_fits_the_projected_block(self) -> None:
        """Verify every box is kept when no page supplies a body font, fitting before adding margins."""
        plate = BlockMeasure(
            width=FIXED_WIDTH_PX, height=FIXED_HEIGHT_PX, line_height=None, keep_type=True, dpi=SHAPE_DPI
        )
        book = BookSize([plate])

        fitted = book.by_the_book(
            {
                NormalizeParam.PAGE_WIDTH: FIXED_WIDTH_PX,
                NormalizeParam.MARGIN_INNER: PLATE_SIDE_MM,
                NormalizeParam.MARGIN_OUTER: 0,
                NormalizeParam.MARGIN_TOP: PLATE_TOP_MM,
                NormalizeParam.MARGIN_BOTTOM: 0,
            }
        )

        scale = MarginScale.from_dpi(SHAPE_DPI)
        expected = FIXED_HEIGHT_PX * (FIXED_WIDTH_PX - scale.pixels(PLATE_SIDE_MM)) / FIXED_WIDTH_PX + scale.pixels(
            PLATE_TOP_MM
        )
        assert fitted[NormalizeParam.PAGE_HEIGHT] == expected


class TestPageSettingRetained:
    """Tests for PageSetting.retained."""

    def test_fonts_do_not_split_votes_for_the_existing_sheet(self) -> None:
        """Verify the majority sheet is chosen before the line pitches of its ordinary pages are compared."""
        version = make_page_version(page_id=make_page().id)

        placed = [
            evolve(
                version,
                params={
                    NormalizeParam.PAGE_WIDTH: width,
                    NormalizeParam.PAGE_HEIGHT: height,
                    NormalizeParam.LINE_HEIGHT: pitch,
                    NormalizeParam.KEEP_TYPE: keep,
                },
            )
            for (width, height), pitch, keep in (
                (TURNED_SHEET_PX, CHAPTER_PITCH_PX, False),
                (TURNED_SHEET_PX, CHAPTER_PITCH_PX, False),
                (BODY_SHEET_PX, RETAINED_PITCH_PX, False),
                (BODY_SHEET_PX, CHAPTER_PITCH_PX, True),
                (BODY_SHEET_PX, CHAPTER_PITCH_PX, True),
            )
        ]

        assert PageSetting.retained([version, *placed]) == PageSetting(
            width=FIXED_WIDTH_PX, height=FIXED_HEIGHT_PX, line_height=RETAINED_PITCH_PX
        )
        assert PageSetting.retained([version]) is None


class TestBookSizeSetsNotesAside:
    """Tests for BookSize.by_the_book on pages whose selection holds detached notes."""

    @pytest.mark.parametrize('minimum_area', [True, False])
    @pytest.mark.parametrize('width', [0, NOTES_NARROW_WIDTH_PX])
    def test_repeated_footnotes_leave_book_height_alone(self, width: int, *, minimum_area: bool) -> None:
        """Verify a mixed book with identical body print sizes the same before and after classification.

        :param width: Optional fixed sheet width.
        :type width: int
        :param minimum_area: Request joint coverage.
        :type minimum_area: bool
        """
        params: MetadataMap = {NormalizeParam.PAGE_WIDTH: width, NormalizeParam.MINIMUM_AREA: minimum_area}
        regular = [ORDINARY_BLOCK] * (NOTES_BOOK_LENGTH - ANNOTATED_COUNT)

        expected = BookSize(regular).by_the_book(params)
        before = BookSize(regular + [COMPLETE_BLOCK] * ANNOTATED_COUNT).by_the_book(params)
        after = BookSize(regular + [ANNOTATED_BLOCK] * ANNOTATED_COUNT)

        assert before[NormalizeParam.PAGE_HEIGHT] > expected[NormalizeParam.PAGE_HEIGHT]
        assert after.by_the_book(params) == expected
        assert after.measured(params) == BookSize(regular).measured(params)

    @pytest.mark.parametrize('case', COMPLETE_FRAME_CASES.values(), ids=COMPLETE_FRAME_CASES.keys())
    def test_complete_frame_sizes_the_book_when_a_body_estimate_is_unsuitable(self, case: CompleteFrameCase) -> None:
        """Verify the book is sized as if every annotated page had no body estimate.

        :param case: The pages, the template and the parameters of the book.
        :type case: CompleteFrameCase
        """
        complete = [COMPLETE_BLOCK if page is ANNOTATED_BLOCK else page for page in case.pages]
        reference = COMPLETE_BLOCK if case.reference is ANNOTATED_BLOCK else case.reference

        sized = BookSize(case.pages, reference=case.reference).by_the_book(case.params)

        assert sized == BookSize(complete, reference=reference).by_the_book(case.params)

    @pytest.mark.parametrize(
        ('openings', 'annotated', 'height'),
        [(0, ANNOTATED_COUNT, NOTES_FRAME_HEIGHT_PX * NOTE_RETAINED_SHARE), (1, 0, HEADED_FRAME_HEIGHT_PX)],
    )
    def test_running_head_on_every_page_belongs_to_the_ordinary_page(
        self, openings: int, annotated: int, height: float
    ) -> None:
        """Verify a band every page sets aside neither disables the reserve nor reduces every page.

        :param openings: Pages without a running head.
        :type openings: int
        :param annotated: Pages that also set aside notes.
        :type annotated: int
        :param height: Expected sheet height.
        :type height: float
        """
        headed = evolve(ANNOTATED_BLOCK, height=HEADED_FRAME_HEIGHT_PX, note_min_scale=NOTE_RETAINED_SHARE)
        noted = evolve(ANNOTATED_BLOCK, note_min_scale=NOTE_RETAINED_SHARE)
        opening = evolve(ORDINARY_BLOCK, height=OPENING_HEIGHT_PX)
        pages = [headed] * (NOTES_BOOK_LENGTH - annotated - openings) + [noted] * annotated + [opening] * openings

        assert BookSize(pages).by_the_book(NO_MARGINS)[NormalizeParam.PAGE_HEIGHT] == height

    @pytest.mark.parametrize('count', [1, ANNOTATED_COUNT, NOTES_BOOK_LENGTH // 2])
    @pytest.mark.parametrize('minimum_area', [False, True])
    def test_rare_notes_keep_their_reserve_after_statistical_selection(self, count: int, *, minimum_area: bool) -> None:
        """Verify an excluded outlier still sets a lower bound when the reader limits reduction.

        :param count: Number of tall pages, exactly half of the book among them, which still keeps the reserve.
        :type count: int
        :param minimum_area: Whether joint area optimisation runs.
        :type minimum_area: bool
        """
        protected = evolve(ANNOTATED_BLOCK, note_min_scale=NOTE_RETAINED_SHARE)
        ordinary = [ORDINARY_BLOCK] * (NOTES_BOOK_LENGTH - count)
        book = BookSize(ordinary + [protected] * count)
        params: MetadataMap = {
            NormalizeParam.MINIMUM_AREA: minimum_area,
            NormalizeParam.MARGIN_TOP: 0,
            NormalizeParam.MARGIN_BOTTOM: 0,
        }

        assert book.by_the_book(params)[NormalizeParam.PAGE_HEIGHT] == NOTES_FRAME_HEIGHT_PX * NOTE_RETAINED_SHARE

    @pytest.mark.parametrize('minimum_area', [False, True])
    def test_ordinary_template_sets_no_note_reserve(self, *, minimum_area: bool) -> None:
        """Verify an ordinary template sizes the book by itself even when annotated pages ask for a reserve.

        :param minimum_area: Whether joint area optimisation runs.
        :type minimum_area: bool
        """
        protected = evolve(ANNOTATED_BLOCK, note_min_scale=NOTE_RETAINED_SHARE)
        book = BookSize([*[ORDINARY_BLOCK] * (NOTES_BOOK_LENGTH - 1), protected], reference=ORDINARY_BLOCK)
        params: MetadataMap = {
            NormalizeParam.MINIMUM_AREA: minimum_area,
            NormalizeParam.MARGIN_TOP: 0,
            NormalizeParam.MARGIN_BOTTOM: 0,
        }

        assert book.by_the_book(params)[NormalizeParam.PAGE_HEIGHT] == NOTES_BODY_HEIGHT_PX

    @pytest.mark.parametrize('minimum_area', [False, True])
    def test_note_reserve_follows_the_width_fit(self, *, minimum_area: bool) -> None:
        """Verify a wide annotated page reserves its share of the height it keeps after the width fit.

        :param minimum_area: Whether the width and the height are chosen jointly.
        :type minimum_area: bool
        """
        wide = evolve(ANNOTATED_BLOCK, width=WIDE_NOTES_WIDTH_PX, note_min_scale=NOTE_RETAINED_SHARE)
        book = BookSize([ORDINARY_BLOCK] * (NOTES_BOOK_LENGTH - 1) + [wide])
        params: MetadataMap = {
            **NO_MARGINS,
            NormalizeParam.HEIGHT_COVERAGE: NOTES_COVERAGE,
            NormalizeParam.MINIMUM_AREA: minimum_area,
        }

        automatic = book.by_the_book(params)
        fixed = book.by_the_book({**params, NormalizeParam.PAGE_WIDTH: automatic[NormalizeParam.PAGE_WIDTH]})

        assert automatic[NormalizeParam.PAGE_HEIGHT] == fixed[NormalizeParam.PAGE_HEIGHT]


class TestRepresentativeSheet:
    """Exercise automatic, measured and explicitly constrained book formats."""

    @pytest.mark.parametrize('width', [0, NOTES_NARROW_WIDTH_PX])
    def test_exceptions_do_not_move_the_common_frame(self, width: int) -> None:
        """Check short text, footnotes and a detached number with a majority of regular pages.

        :param width: Automatic or fixed width.
        :type width: int
        """
        settings = {**NO_MARGINS, NormalizeParam.REPRESENTATIVE_BLOCK: True, NormalizeParam.PAGE_WIDTH: width}
        ending = evolve(ORDINARY_BLOCK, height=CHAPTER_END_HEIGHT)
        number = evolve(ORDINARY_BLOCK, height=HEADED_FRAME_HEIGHT_PX)
        exceptions = [ending, COMPLETE_BLOCK, number]
        regular = [ORDINARY_BLOCK] * (len(exceptions) + 1)

        mixed = BookSize(measures=regular + exceptions)
        template = BookSize(measures=regular)

        assert mixed.by_the_book(current=settings) == template.by_the_book(current=settings)
        assert mixed.measured(current=settings) == template.measured(current=settings)

        holding = mixed.by_the_book(current={**settings, NormalizeParam.REPRESENTATIVE_BLOCK: False})
        assert mixed.by_the_book(current=settings)[NormalizeParam.PAGE_HEIGHT] < holding[NormalizeParam.PAGE_HEIGHT]

    def test_reference_and_note_limit_have_priority(self) -> None:
        """A chosen page overrides the vote and a protected note sets a lower bound."""
        settings = {**NO_MARGINS, NormalizeParam.REPRESENTATIVE_BLOCK: True}
        note = evolve(ANNOTATED_BLOCK, note_min_scale=NOTE_RETAINED_SHARE)
        pages = [ORDINARY_BLOCK, ORDINARY_BLOCK, note]

        automatic = BookSize(measures=pages).by_the_book(current=settings)
        explicit = BookSize(measures=pages, reference=ORDINARY_BLOCK).by_the_book(current=settings)

        assert automatic[NormalizeParam.PAGE_HEIGHT] == math.ceil(NOTES_FRAME_HEIGHT_PX * NOTE_RETAINED_SHARE)
        assert explicit[NormalizeParam.PAGE_HEIGHT] == NOTES_BODY_HEIGHT_PX

    @pytest.mark.parametrize(
        'short',
        [(), (CHAPTER_END_HEIGHT, OPENING_HEIGHT_PX), (CHAPTER_END_HEIGHT,) * (len(FULL_HEIGHTS_PX) - 1)],
    )
    def test_scattered_full_pages_keep_their_size(self, short: tuple[float, ...]) -> None:
        """Hold the tallest full page of a book whose frames differ by a few pixels, with short pages or without.

        :param short: Heights of the chapter endings and openings beside the full pages, fewer than those.
        :type short: tuple[float, ...]
        """
        settings = {**NO_MARGINS, NormalizeParam.REPRESENTATIVE_BLOCK: True}
        pages = [
            BlockMeasure(width=TEXT_WIDTH_PX, height=height, line_height=TARGET_LINE_PX, dpi=KNOWN_DPI)
            for height in (*FULL_HEIGHTS_PX, *short)
        ]

        sheet = BookSize(measures=pages).by_the_book(current=settings)

        assert (sheet[NormalizeParam.PAGE_WIDTH], sheet[NormalizeParam.PAGE_HEIGHT]) == (
            TEXT_WIDTH_PX,
            max(FULL_HEIGHTS_PX),
        )

    def test_representative_setting_is_shared_by_all_kinds(self) -> None:
        """Ignore inactive coverage settings even if the recipes previously disagreed."""
        choice: MetadataMap = {NormalizeParam.REPRESENTATIVE_BLOCK: True}
        steps: list[MetadataMap] = [
            {NormalizeParam.HEIGHT_COVERAGE: ALTERNATE_COVERAGE},
            {**choice, NormalizeParam.HEIGHT_COVERAGE: COMPACT_COVERAGE, NormalizeParam.MINIMUM_AREA: True},
        ]
        assert NormalizeBook(key=NORMALIZE_KEY).common_inputs(steps=steps) == choice
